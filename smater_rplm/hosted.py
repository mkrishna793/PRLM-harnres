"""One explicitly configured PLE endpoint. Never search for keys or log requests."""
import base64
import json
import time
from urllib import request, error, parse
from .runtime import Reply
from .db import canonical

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kw):
        return None

class HostedModel:
    """Use proxy settings from the official runtime. Missing prices mean token-only limits."""
    def __init__(self,base,model,key,report,*,rates=(0,0,0),timeout=150):
        self.url=parse.urlsplit(base)
        if (not self.url.hostname or self.url.username is not None or self.url.password is not None or
            self.url.fragment or self.url.query or self.url.scheme not in ('https','http') or
            not model.strip() or not callable(report)):
            raise ValueError('invalid hosted model configuration')
        if (len(rates)!=3 or any(type(r)!=int or r<0 for r in rates)
                or max(rates)>0 and (not rates[0] or not rates[1] or rates[2]>rates[0])):
            raise ValueError('supply token rates in micros or use token-only metering')
        self.endpoint=base.rstrip('/')+'/chat/completions'
        self.model,self.key,self.report,self.rates=model,key,report,rates
        self.prompt=''
        self.images=lambda text:[]
        self.timeout=timeout
        self.usage=dict(input_tokens=0,output_tokens=0,cache_read_tokens=0,
                        cost_micros=0 if max(rates) else None)
        self.limit_key='max_completion_tokens'
        self.stopped=None
        self.deadline=float('inf')

    def _check_active(self):
        if (self.stopped and self.stopped.is_set()) or time.monotonic()>=self.deadline:
            raise TimeoutError('model session ended')

    def overhead(self,text):
        return 1024+len(self.prompt.encode())+8192*len(self.images(text))

    def _send(self,payload):
        opener=request.build_opener(NoRedirect())
        headers={'Content-Type':'application/json'}
        if self.key:
            headers['Authorization']='Bearer '+self.key
        for attempt in range(2):
            self._check_active()
            req=request.Request(self.endpoint,canonical(payload).encode(),headers)
            try:
                with opener.open(req,timeout=max(.1,min(self.timeout,self.deadline-time.monotonic()))) as resp:
                    blob=resp.read(2_097_153)
                    if len(blob)>2_097_152:
                        raise ValueError('model response too large')
                    return json.loads(blob)
            except error.HTTPError as exc:
                # Retry only a pre-inference API parameter rejection, never an uncertain bill.
                if (attempt==0 and exc.code==400 and 'max_completion_tokens' in payload and
                        b'max_completion_tokens' in exc.read(32768)):
                    self.limit_key='max_tokens'
                    payload['max_tokens']=payload.pop('max_completion_tokens')
                    continue
                raise RuntimeError(f'model endpoint returned HTTP {exc.code}') from None

    def __call__(self,text,maximum):
        self._check_active()
        content=[dict(type='text',text=text)]
        for image in self.images(text):
            image_url='data:image/png;base64,'+base64.b64encode(image).decode()
            content.append(dict(type='image_url',image_url={'url':image_url}))
        result=self._send({'model':self.model,self.limit_key:maximum,
             'messages':[dict(role='system',content=self.prompt),dict(role='user',content=content)]})
        u=result.get('usage') or {}
        n=u.get('prompt_tokens')
        m=u.get('completion_tokens')
        cached=(u.get('prompt_tokens_details') or {}).get('cached_tokens',u.get('cache_read_input_tokens',0))
        if any(type(v)!=int or not 0<=v<2**53 for v in (n,m,cached)) or cached>n:
            raise ValueError('model did not return valid usage')
        cost=(n-cached)*self.rates[0]+m*self.rates[1]+cached*self.rates[2]
        self.usage['input_tokens']+=n
        self.usage['output_tokens']+=m
        self.usage['cache_read_tokens']+=cached
        if self.usage['cost_micros'] is not None:
            self.usage['cost_micros']+=cost
        self.report(self.model,n,m,cached)
        try:
            raw=result['choices'][0]['message']['content'].strip()
            if raw.startswith('```') and raw.endswith('```'):
                raw=raw.split('\n',1)[1][:-3]
            data=json.loads(raw)
            if not isinstance(data,dict):
                raise ValueError()
            canonical(data)
        except (AttributeError,TypeError,ValueError,KeyError,IndexError,RecursionError):
            data={'action':'invalid'}
        return Reply(data,n+m,cost)
