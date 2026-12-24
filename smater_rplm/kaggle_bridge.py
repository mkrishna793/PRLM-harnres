"""Host-only PLE to Kaggle Benchmarks adapter. One slug, one trial, no other provider."""
import hmac
import json
import secrets
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib import request

from . import kaggle_account as account_api
from .hosted import NoRedirect
from .kaggle_meter import Paused

# These are exact provider routes, not a mapping to a different or cheaper model.
ROUTES = {s:'google/'+s for s in ('gemini-3.8-flash','gemini-3.1-pro-preview',
                                   'gemini-4-argon','gemini-4-neon','gemini-4-hydrogen')}
ROUTES['gpt-oss-120b']='openai/gpt-oss-120b'
_MAX_BODY=24*1024*1024


def tariff(value):
    """USD per million tokens, or equivalently microUSD per token."""
    try:
        d=Decimal(str(value))
        if d.is_finite() and 0<d<=10000 and d.as_tuple().exponent>=-6:
            return d
    except (InvalidOperation,ValueError):
        pass
    raise ValueError('use a positive upper rate with up to 6 decimal places')


@dataclass(frozen=True)
class Policy:
    input_rate:Decimal
    output_rate:Decimal
    daily:int=2_000_000
    monthly:int=10_000_000
    run_limit:int=1_000_000
    floor:int=250_000
    max_output:int=4096
    max_calls:int=24

    def __post_init__(self):
        for d in (self.input_rate,self.output_rate):
            if not isinstance(d,Decimal) or tariff(d)!=d:
                raise ValueError('expected exact rates')
        if (any(type(n)!=int for n in (self.floor,self.daily,self.monthly,self.run_limit,
                                         self.max_output,self.max_calls))
                or not 10000<=self.floor<=100_000_000
                or not 0<self.run_limit<=self.daily<=self.monthly<=100_000_000
                or not 1<=self.max_output<=12288 or not 1<=self.max_calls<=100):
            raise ValueError('invalid spend policy or token cap')

    def charge(self,n,m):
        # Count cached input at full price. Do not assume any discount.
        return max(1,int((n*self.input_rate+m*self.output_rate).to_integral_value(rounding=ROUND_CEILING)))


def endpoint(url):
    root=account_api.validate_url(url)
    if root.endswith('/v1'):
        root=root[:-3]
    if not root.endswith('/openapi'):
        root+='/openapi'
    return root+'/v1/chat/completions'


def _post(dest,key,body,*,timeout):
    # Never forward a Kaggle key via a redirect, ambient proxy or evaluator env.
    opener=request.build_opener(request.ProxyHandler({}),NoRedirect())
    req=request.Request(dest,json.dumps(body,allow_nan=False).encode(),headers={
        'Content-Type':'application/json','Authorization':'Bearer '+key})
    with opener.open(req,timeout=timeout) as response:
        raw=response.read(2_097_153)
        if len(raw)>2_097_152:
            raise ValueError('response size')
        return json.loads(raw)


def _payload(slug,data,policy,*,judge=False):
    temperature = None
    if judge and isinstance(data, dict) and "temperature" in data:
        data = data.copy()
        temperature = data.pop("temperature")
        if type(temperature) not in (int, float) or not 0 <= temperature <= 2:
            raise ValueError("invalid temperature")
    if (type(data)!=dict or data.get('model')!=slug or
        set(data)-{'model','messages','max_tokens','max_completion_tokens'} or
        len(data)!=3 or not data.get('messages') or not isinstance(data['messages'],list)):
        raise ValueError('unsupported request')
    key='max_completion_tokens' if 'max_completion_tokens' in data else 'max_tokens'
    if type(data.get(key))!=int or data[key]<=0:
        raise ValueError('one output token limit required')
    for message in data['messages']:
        if (not isinstance(message,dict) or set(message)!={'role','content'}
            or message['role'] not in ('user','system')):
            raise ValueError('unexpected message')
        content=message['content']
        if isinstance(content,str):
            continue
        if not isinstance(content,list) or not content:
            raise ValueError('missing message text')
        for item in content:
            if not isinstance(item,dict):
                raise ValueError('invalid content')
            if item.get('type')=='text' and set(item)=={'type','text'} and isinstance(item['text'],str):
                continue
            image=item.get('image_url')
            if (slug.startswith('gemini-') and item.get('type')=='image_url' and set(item)=={'type','image_url'}
                    and isinstance(image,dict) and set(image)=={'url'} and
                    isinstance(image['url'],str) and image['url'].startswith(
                        ('data:image/png;base64,','data:image/jpeg;base64,') if judge else 'data:image/png;base64,')):
                continue
            raise ValueError('only inline PNG images on visual routes')
    if judge and data[key] > 32000:
        raise ValueError("judge request exceeds 32,000 tokens")
    cap=data[key] if judge else min(data[key],policy.max_output)
    payload={**data,'model':ROUTES[slug],key:cap}
    if temperature is not None:
        payload['temperature']=temperature
    # Reserve by encoded bytes including image data, plus a framing margin.
    size=len(json.dumps(payload,allow_nan=False).encode())
    if size>_MAX_BODY:
        raise ValueError('oversize model request')
    return payload,policy.charge(size+2048,cap)


class Bridge:
    def __init__(self,slug,meter,run,policy,*,account=account_api,post=_post,verify_model=False):
        if slug not in ROUTES:
            raise ValueError('unmapped Kaggle model')
        self.slug,self.meter,self.run,self.policy=slug,meter,run,policy
        self.account,self.post=account,post
        self.verify_model=verify_model
        self._credentials=None
        self.paused=None
        self.receipts=[]
        self._origin=None

    def call(self,data,*,judge=False):
        if self.paused:
            raise Paused(self.paused)
        body,maximum=_payload(self.slug,data,self.policy,judge=judge)
        try:
            return self._once(body,maximum)
        except Paused as exc:
            self.paused=str(exc)
            raise
        except Exception:
            self.paused='Kaggle unavailable or metering uncertain. Check ledger before any further call.'
            raise Paused(self.paused) from None

    def _once(self,body,maximum):
        deadline=time.monotonic()+120
        policy=self.policy
        usage=self.meter.summary(self.run)
        if usage['calls']>=policy.max_calls:
            raise Paused('Trial call cap reached')
        q=self.account.quota()
        periods=('daily_remaining','monthly_remaining')
        if self._origin is None:
            self._origin=q.copy()
        if max(self._origin[p]-q[p] for p in periods)>usage['spent_micros']+10000:
            raise Paused('Unexplained balance decrease before request')
        maximum+=10000  # Kaggle CLI balances are rounded to cents.
        if min(q['daily_remaining'],q['monthly_remaining']) < maximum+policy.floor:
            raise Paused('Insufficient Kaggle quota after reserve')
        if not self._credentials or self._credentials.expires_at<=time.time()+180:
            if self.slug not in self.account.models():
                raise Paused('Selected model unavailable')
            self._credentials=self.account.credentials()
        cred=self._credentials
        if cred.expires_at<=time.time()+135:
            raise Paused('Credential expires too soon')
        dest=endpoint(cred.url)
        if deadline-time.monotonic()<20:
            raise Paused('Kaggle preflight took too long')
        ticket=self.meter.reserve(self.run,maximum=maximum,quota=q,daily=policy.daily,
                    monthly=policy.monthly,run_limit=policy.run_limit,floor=policy.floor)
        remaining=deadline-time.monotonic()
        if remaining<5:
            self.meter.reconcile(ticket,0,note='deadline passed before HTTP dispatch')
            raise Paused('Deadline before dispatch')
        response=(self.post(dest,cred.key,body,timeout=remaining) if self.post is _post
                  else self.post(dest,cred.key,body))
        u=response['usage']
        n,m=u['prompt_tokens'],u['completion_tokens']
        cached=(u.get('prompt_tokens_details') or {}).get('cached_tokens',u.get('cache_read_input_tokens',0))
        if (any(type(x)!=int or not 0<=x<=100_000_000 for x in (n,m,cached))
                or not n or cached>n):
            raise ValueError('invalid metering')
        amount=policy.charge(n,m)
        after=self.account.quota()
        delta=max(0,*(q[p]-after[p] for p in periods))
        self.receipts.append(dict(token_estimate_micros=amount,observed_delta_micros=delta,
                                  daily_after=after['daily_remaining'],monthly_after=after['monthly_remaining']))
        self.meter.settle(ticket,max(amount,delta),input_tokens=n,output_tokens=m,cached_tokens=cached)
        if self.verify_model and response.get("model") not in (self.slug, ROUTES[self.slug]):
            raise Paused("Kaggle reply did not confirm the selected model")
        if delta>amount+10000:
            raise Paused('Kaggle balance fell faster than the configured token estimate')
        # Only the assistant response and normalized counters enter the evaluator.
        content=response['choices'][0]['message']['content']
        if not isinstance(content,str) or cred.key in content:
            raise ValueError('invalid response')
        return {'model':self.slug,'choices':[{'message':{'role':'assistant','content':content}}],
                'usage':dict(prompt_tokens=n,completion_tokens=m,
                             prompt_tokens_details={'cached_tokens':cached})}


@contextmanager
def proxy(bridge, *, docker_judge=False):
    """Use loopback except for a Linux verifier on Docker's private bridge."""
    host = "127.0.0.1"
    if docker_judge:
        from .kaggle_roles import docker_gateway
        host = docker_gateway()
    token=secrets.token_urlsafe(36)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def setup(self):
            super().setup()
            self.connection.settimeout(15)
        def do_POST(self):
            if self.path!='/v1/chat/completions':
                return self.send_error(404)
            if not hmac.compare_digest(self.headers.get('Authorization','').encode(),('Bearer '+token).encode()):
                return self.send_error(403)
            try:
                length=int(self.headers.get('Content-Length','0'))
                if ('Transfer-Encoding' in self.headers or len(self.headers.get_all('Content-Length'))!=1
                    or self.headers.get_content_type()!='application/json' or not 0<length<=_MAX_BODY):
                    raise ValueError()
                result=bridge.call(json.loads(self.rfile.read(length)))
                body=json.dumps(result,allow_nan=False).encode()
            except (ValueError,TypeError,RecursionError):
                return self.send_error(400,'Rejected request')
            except Exception:
                return self.send_error(503,'Kaggle call stopped')
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    with HTTPServer((host,0),Handler) as server:
        thread=threading.Thread(target=server.serve_forever,args=(.05,),daemon=True)
        thread.start()
        try:
            yield f'http://{host}:{server.server_port}',token
        finally:
            server.shutdown()
            thread.join()
            bridge._credentials=None
