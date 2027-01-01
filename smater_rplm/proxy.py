"""PLE model transport. One declared model and one authenticated origin per task."""
import base64
from http.client import IncompleteRead
import json
import os
import re
import time
from urllib import error, parse, request

from .db import canonical
from .hosted import HostedModel, NoRedirect
from .runtime import Reply


class CompetitionModel(HostedModel):
    strict_recursive = deep_review = quality_review = True
    require_plan_review = require_assurance41 = require_research = True
    verified_uploads = bind_correction = True
    readbacks = 0

    def record(self, event, **fields):
        # The application adapter records responses in its task-scoped database.
        # Keep only a count here. Raw service data may contain private details.
        if event == "readback":
            self.readbacks += 1

    @classmethod
    def from_env(cls, report, *, env=None, timeout=1740, rates=(0,0,0)):
        env = os.environ if env is None else env
        def consistent(primary, alias, suffix=""):
            values = {env[k].rstrip(suffix) if suffix else env[k]
                      for k in (primary,alias) if env.get(k)}
            if len(values)>1:
                raise ValueError("inconsistent proxy configuration")
            return next(iter(values), "")
        base = consistent("MODEL_BASE_URL", "OPENAI_BASE_URL", "/")
        key = consistent("MODEL_API_KEY", "OPENAI_API_KEY")
        model = env.get("MODEL_NAME","")
        declared = env.get("MODEL_API","")
        if not key or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*",model) or any(x in (".","..") for x in model.split("/")):
            raise ValueError("missing local model credentials or invalid model name")
        provider, _, name = declared.partition("/")
        if name != model or (provider == "google-cloud" and model != "gemini-4-neon"):
            raise ValueError("model does not match the submission or local dev declaration")
        if model=="gemini-4-neon" and env.get("REASONING_EFFORT","xhigh").lower()!="xhigh":
            raise ValueError("the Neon release requires xhigh reasoning")
        mode = env.get("SMATER_ROUTE","auto")
        if mode not in ("auto","gemini","chat"):raise ValueError("invalid proxy route")
        obj = cls(base,model,key,report,rates=rates,timeout=timeout)
        obj.native = mode=="gemini" or (mode=="auto" and model=="gemini-4-neon")
        if obj.native:
            if model!="gemini-4-neon":raise ValueError("native route requires the declared Neon model")
            origin = base.removesuffix("/v1")
            google = (env.get("GOOGLE_GEMINI_BASE_URL") or origin).rstrip("/")
            if google != origin or (env.get("GEMINI_API_KEY") or key)!=key:
                raise ValueError("refusing mismatched native proxy settings")
            obj.endpoint = origin+"/v1beta/models/"+parse.quote(model,safe="")+":generateContent"
        return obj

    def _send(self,payload):
        headers={"Content-Type":"application/json","Accept":"application/json"}
        if self.native:headers["x-goog-api-key"]=self.key
        else:headers["Authorization"]="Bearer "+self.key
        req=request.Request(self.endpoint,canonical(payload).encode(),headers)
        opener=request.build_opener(NoRedirect())
        for attempt in range(3):
            self._check_active()
            delay=2**attempt
            try:
                with opener.open(req,timeout=max(.1,min(self.timeout,self.deadline-time.monotonic()))) as reply:
                    blob=reply.read(4_194_305)
                    if len(blob)>4_194_304:raise ValueError("model reply limit exceeded")
                    return json.loads(blob)
            except error.HTTPError as exc:
                exc.close()
                if exc.code!=429 and not 500<=exc.code<=599:
                    raise RuntimeError(f"model endpoint returned HTTP {exc.code}") from None
                wait=(exc.headers or {}).get("Retry-After","")
                if wait.isdigit():delay=max(delay,min(60,int(wait)))
                message=f"HTTP {exc.code}"
            except (error.URLError,TimeoutError,ConnectionError,IncompleteRead,json.JSONDecodeError,UnicodeDecodeError):
                message="connection interrupted"
            if attempt==2 or time.monotonic()+delay>=self.deadline:
                raise RuntimeError("model unavailable: "+message)
            if self.stopped is None:time.sleep(delay)
            elif self.stopped.wait(delay):raise TimeoutError("session stopped")

    def _native_request(self,text,images,maximum):
        parts=[{"text":text}]+[{"inlineData":{"mimeType":"image/png","data":im}} for im in images]
        return dict(systemInstruction={"parts":[{"text":self.prompt}]},
                    contents=[dict(role="user",parts=parts)],
                    generationConfig=dict(maxOutputTokens=maximum,responseMimeType="application/json",
                                          thinkingConfig={"thinkingLevel":"XHIGH"}))

    def _chat_request(self,text,images,maximum):
        parts=[dict(type="text",text=text)]+[dict(type="image_url",image_url=dict(url="data:image/png;base64,"+im)) for im in images]
        payload=dict(model=self.model,messages=[dict(role="system",content=self.prompt),
                        dict(role="user",content=parts if images else text)],max_tokens=maximum)
        if self.model=="gemini-4-neon":payload["reasoning_effort"]="xhigh"
        return payload

    def __call__(self,text,maximum):
        self._check_active()
        images=[base64.b64encode(b).decode("ascii") for b in self.images(text)]
        raw=self._send((self._native_request if self.native else self._chat_request)(text,images,maximum))
        if self.native:
            usage=raw.get("usageMetadata") or {}
            n=usage.get("promptTokenCount")
            cached=usage.get("cachedContentTokenCount",0)
            out=usage.get("candidatesTokenCount",0)+usage.get("thoughtsTokenCount",0)
            if isinstance(n,int):
                out=max(out,usage.get("totalTokenCount",n)-n)
        else:
            usage=raw.get("usage") or {}
            n=usage.get("prompt_tokens")
            out=usage.get("completion_tokens")
            cached=(usage.get("prompt_tokens_details") or {}).get("cached_tokens",0)
        if any(type(v)!=int or not 0<=v<2**53 for v in (n,out,cached)) or cached>n:
            raise ValueError("invalid or missing proxy usage")
        cost=(n-cached)*self.rates[0]+out*self.rates[1]+cached*self.rates[2]
        for field,delta in zip(("input_tokens","output_tokens","cache_read_tokens"),(n,out,cached)):
            self.usage[field]+=delta
        if self.usage["cost_micros"] is not None:self.usage["cost_micros"]+=cost
        self.report(self.model,n,out,cached)
        try:
            if self.native:
                answer=raw["candidates"][0]
                if answer.get("finishReason")!="STOP":raise ValueError()
                content="".join(p["text"] for p in answer["content"]["parts"] if not p.get("thought"))
            else:
                answer=raw["choices"][0]
                if answer.get("finish_reason")!="stop":raise ValueError()
                content=answer["message"]["content"]
            content=content.strip()
            if content.startswith("```") and content.endswith("```"):
                content=content.split("\n",1)[1][:-3]
            data=json.loads(content)
            if not isinstance(data,dict):raise ValueError()
            canonical(data)
        except (KeyError,IndexError,TypeError,ValueError,AttributeError,RecursionError):
            data={"action":"invalid"}
        return Reply(data,n+out,cost)
