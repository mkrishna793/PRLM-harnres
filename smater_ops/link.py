"""Optional acknowledged context transport for local, stateful model adapters.

Each endpoint owns one instance per run and direction. Only the previous
acknowledged frame and one pending send are retained. The receiver must
reconstruct and verify the complete frame before passing it to any model.
"""
from hashlib import sha256
import json
from smater_rplm.db import canonical


class Resync(ValueError):
    """Discard the delta and ask for a full packet. Never replay a tool call."""


def _pieces(payload):
    if not isinstance(payload,dict) or set(payload)!={"evidence","frame"}:
        raise ValueError("Unexpected envelope")
    frame = payload["frame"]
    if (not isinstance(frame,dict) or set(frame)!={"inputs","op","children"}
            or not isinstance(frame["children"],list) or not isinstance(payload["evidence"],list)):
        raise ValueError("Unexpected frame")
    return tuple(canonical(x) for x in [frame["inputs"],payload["evidence"],*frame["children"]])


class FrameLink:
    def __init__(self, scope, *, max_bytes=1_048_576):
        if not isinstance(scope,str) or not scope or type(max_bytes)!=int or max_bytes<256:
            raise ValueError("Expected run identity and positive frame limit")
        self.scope=sha256(scope.encode()).hexdigest()
        self.limit=max_bytes
        self.reset()

    def reset(self):
        self.base=None
        self.pending=None
        self.parts=()

    def _digest(self, payload):
        raw=canonical(payload).encode()
        if len(raw)>self.limit:
            raise Resync("Oversize packet")
        return sha256(self.scope.encode()+b"\0"+raw).hexdigest()

    def encode(self, payload, *, full=False):
        parts=_pieces(payload)
        digest=self._digest(payload)
        index={} if full else {part:i for i,part in enumerate(self.parts)}
        delta=[index[x] if x in index else json.loads(x) for x in parts]
        self.pending=(digest,parts)
        return dict(v=1, op=payload["frame"]["op"], digest=digest,
                    base=None if full else self.base, pieces=delta)

    def acknowledge(self, digest):
        if self.pending is None or self.pending[0]!=digest:
            raise Resync("No matching pending frame")
        self.base,self.parts=self.pending
        self.pending=None

    def decode(self, message):
        if (not isinstance(message,dict) or message.get("v")!=1 or
                set(message)!={"v","op","digest","base","pieces"} or
                not isinstance(message["pieces"],list) or len(message["pieces"])<2 or
                (message["base"] is not None and message["base"]!=self.base)):
            raise Resync("Request a full frame")
        size=0
        parts=[]
        for item in message["pieces"]:
            if type(item) is int:
                if message["base"] is None or not 0<=item<len(self.parts):
                    raise Resync("Missing piece")
                part=self.parts[item]
            else:
                part=canonical(item)
            size+=len(part.encode())+1
            if size>self.limit:
                raise Resync("Oversize frame")
            parts.append(part)
        inputs,evidence,*children=map(json.loads,parts)
        payload=dict(evidence=evidence,frame=dict(op=message["op"],inputs=inputs,children=children))
        digest=self._digest(payload)
        if digest!=message["digest"]:
            raise Resync("Frame integrity mismatch")
        self.parts=_pieces(payload)
        self.base=digest
        return payload,digest
