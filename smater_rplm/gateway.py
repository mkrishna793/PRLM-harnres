"""Local turn-by-turn model handoff and opt-in Chat Completions transport."""
import base64
import hashlib
import http.client
import json
from urllib.parse import urlsplit

from .db import canonical
from .runtime import Reply


class Pending(Exception):
    """A human or host model must supply this bounded observation's next decision."""

    def __init__(self, request):
        self.request = request
        super().__init__(request["id"])


class Handoff:
    def __init__(self, response=None, *, prompt="", images=None):
        self.response = response
        self.prompt = prompt
        self.images = images or (lambda text: [])

    def overhead(self, text):
        return len(self.prompt.encode()) + 4096 * len(self.images(text))

    def prepare(self, text, maximum):
        digest = hashlib.sha256(canonical([self.prompt, text, maximum]).encode()).hexdigest()
        if self.response is None or self.response.get("id") != digest:
            raise Pending({"id":digest, "context":json.loads(text), "images":self.images(text),
                           "max_reply_bytes":maximum})
        answer = self.response.get("answer")
        if not isinstance(answer, dict) or len(canonical(answer).encode()) > maximum:
            raise ValueError("Expected a bounded JSON decision object")

    def __call__(self, text, maximum):
        self.prepare(text, maximum)
        answer = self.response["answer"]
        self.response = None
        return Reply(answer, self.overhead(text)+len(text.encode())+len(canonical(answer).encode()),0)


class ChatGateway:
    """Explicit endpoint, one POST per decision. No redirects, ambient keys or retries."""
    def __init__(self, endpoint, model, *, key="", prompt="", input_micros=0,
                 output_micros=0, timeout=60, images=None):
        self.url = urlsplit(endpoint)
        if self.url.username or self.url.password or self.url.fragment or not self.url.hostname:
            raise ValueError("Expected a full chat endpoint without userinfo or fragment")
        if self.url.scheme != "https" and not (
            self.url.scheme == "http" and self.url.hostname in ("localhost","127.0.0.1","::1")
        ):
            raise ValueError("Use HTTPS or loopback HTTP")
        if min(input_micros, output_micros) < 0 or timeout <= 0:
            raise ValueError("Invalid pricing or timeout")
        self.model, self.key, self.prompt = model, key, prompt
        self.rates = (input_micros, output_micros)
        self.images = images or (lambda text: [])
        self.timeout = timeout

    def overhead(self, text):
        return len(self.prompt.encode()) + 256 + 4096 * len(self.images(text))

    def _send(self, payload):
        cls = http.client.HTTPSConnection if self.url.scheme=="https" else http.client.HTTPConnection
        conn = cls(self.url.hostname, self.url.port, timeout=self.timeout)
        headers = {"Content-Type":"application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        path = self.url.path or "/"
        try:
            conn.request("POST",path+("?" + self.url.query if self.url.query else ""),
                         canonical(payload).encode(), headers)
            resp = conn.getresponse()
            if resp.status != 200:
                raise RuntimeError(f"chat HTTP {resp.status}, review outstanding lease")
            raw = resp.read(1_000_001)
            if len(raw)>1_000_000:
                raise ValueError("oversized chat response")
            return json.loads(raw)
        finally:
            conn.close()

    def __call__(self, text, maximum):
        content = [{"type":"text", "text":text}]
        for img in self.images(text):
            data = base64.b64encode(img).decode()
            content.append({"type":"image_url","image_url":{"url":"data:image/png;base64,"+data}})
        result = self._send({
            "model":self.model, "max_completion_tokens":maximum,
            "messages":[{"role":"system","content":self.prompt},
                        {"role":"user","content":content}],
            "response_format":{"type":"json_object"},
        })
        usage = result["usage"]
        n,m = usage["prompt_tokens"],usage["completion_tokens"]
        if any(type(x) is not int or x < 0 for x in (n,m)):
            raise ValueError("Invalid metering")
        try:
            data = json.loads(result["choices"][0]["message"]["content"])
            if not isinstance(data, dict):
                raise ValueError("Object required")
            canonical(data)
        except (KeyError, IndexError, ValueError, TypeError):
            data = {"action":"hold","reason":"Invalid model response"}
        return Reply(data, n+m, n*self.rates[0]+m*self.rates[1])
