"""PLE v1 harness-side protocol. An evaluator owns the WebSocket and the files.

One in-flight RPC per connection, including all chunks of a write. Never retry
an unacknowledged request here. The caller must reconcile any partial writes.
"""
import asyncio
import base64
import binascii
import json
from urllib.parse import unquote, urlsplit

MAX_FRAME = 16 * 1024**2
MAX_BODY = 10_000_000


class ProtocolError(RuntimeError):
    pass


class Truncated(ProtocolError):
    pass


class Cancelled(TimeoutError, ProtocolError):
    pass


def _field(value):
    if not isinstance(value, str) or not value or '\0' in value:
        raise ProtocolError('Expected nonempty text without NUL')
    return value


def _decode(reply, key):
    if reply.get('truncated') is True:
        raise Truncated('Incomplete ' + key)
    if reply.get('truncated') is not False or not isinstance(reply.get(key), str):
        raise ProtocolError('Missing payload or truncation flag')
    try:
        payload = base64.b64decode(reply[key], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ProtocolError('Invalid Base64') from exc
    if len(payload) > MAX_BODY:
        raise ProtocolError('Payload exceeds 10 MB')
    return payload


def _endpoint(url):
    uri = urlsplit(_field(url))
    path = unquote(uri.path)
    if (uri.fragment or uri.username is not None or uri.scheme not in ('http', 'https')
            or not uri.hostname or any(s in uri.path.lower() for s in ('%2f','%5c'))
            or '\\' in path or ';' in path or '\0' in path
            or set(path.split('/')).intersection({'.','..'})):
        raise ProtocolError('Invalid task MCP URL')
    return (uri.scheme, uri.netloc), path.rstrip('/') + '/'


class PLEClient:
    def __init__(self, ws):
        self.ws, self.task, self.limits = ws, None, {}
        self._lock = asyncio.Lock()
        self._seq = 0
        self.cancelled = self.finished = False
        self._incoming = None

    async def _receive(self):
        if self._incoming is None:
            return await self._wire()
        item = await self._incoming.get()
        if isinstance(item,Exception):
            raise item
        return item

    async def monitor(self, stopped):
        """After start, one reader receives cancellation even during an inference call."""
        if self._incoming is not None or self.task is None:
            raise ProtocolError('monitor requires a started session')
        self._incoming = asyncio.Queue(maxsize=1)
        try:
            while not self.finished:
                msg = await self._wire()
                if msg.get('type')!='result' or self._incoming.full():
                    raise ProtocolError('unsolicited server message')
                self._incoming.put_nowait(msg)
        except Exception as exc:
            stopped.set()
            self.cancelled=True
            if self._incoming.full():
                self._incoming.get_nowait()
            self._incoming.put_nowait(exc)
            if isinstance(exc,Cancelled) and not self.finished:
                await self.done('Cancelled before verified delivery.')

    async def _wire(self):
        raw = await self.ws.recv()
        if not isinstance(raw, str) or len(raw.encode()) > MAX_FRAME:
            raise ProtocolError('Expected PLE UTF-8 text frame up to 16 MiB')
        try:
            message = json.loads(raw)
        except ValueError as exc:
            raise ProtocolError('Invalid JSON frame') from exc
        if not isinstance(message, dict):
            raise ProtocolError('Expected JSON object')
        if message.get('type') == 'cancel':
            self.cancelled = True
            raise Cancelled(message.get('reason', 'task cancelled'))
        return message

    async def start(self):
        async with self._lock:
            if self.task is not None:
                raise ProtocolError('Session already started')
            task = await self._receive()
            limits = task.get('limits')
            if (task.get('type') != 'task' or task.get('protocol') != 1
                    or not isinstance(task.get('instruction'),str) or not isinstance(limits,dict)):
                raise ProtocolError('Expected PLE protocol 1 task')
            for name in ('exec_timeout_sec','max_output_bytes','max_write_bytes'):
                if type(limits.get(name)) is not int or limits[name] < 1:
                    raise ProtocolError('Invalid ' + name)
            self.task, self.limits = task, limits
            return task

    async def _send(self, kind, **fields):
        if self.task is None or self.finished:
            raise ProtocolError('No active task')
        try:
            raw = json.dumps(dict(type=kind, **fields), ensure_ascii=False,
                             allow_nan=False, separators=(',',':'))
            if len(raw.encode()) > MAX_FRAME:
                raise ProtocolError('Frame exceeds 16 MiB')
        except (TypeError, ValueError) as exc:
            raise ProtocolError('Invalid request encoding') from exc
        await self.ws.send(raw)

    async def _rpc(self, kind, **fields):
        if self.cancelled:
            raise Cancelled('Task ended')
        self._seq += 1
        expected = str(self._seq)
        await self._send(kind, id=expected, **fields)
        reply = await self._receive()
        if reply.get('type') != 'result' or reply.get('id') != expected:
            raise ProtocolError('Mismatched evaluator reply')
        if reply.get('ok') is False or (kind != 'exec' and reply.get('ok') is not True):
            raise ProtocolError(reply.get('error','Missing acknowledgement'))
        return reply

    async def exec(self, command, timeout_sec=120):
        """Raw evaluator command result. Check exit_code, timed_out and truncated."""
        async with self._lock:
            response = await self._rpc('exec',command=_field(command),
                                       timeout_sec=max(1,min(timeout_sec,self.limits.get('exec_timeout_sec',600))))
            if (type(response.get('exit_code')) is not int or not isinstance(response.get('output'),str)
                    or any(type(response.get(k)) is not bool for k in ('timed_out','truncated'))):
                raise ProtocolError('Incomplete command response')
            return response

    async def read_file(self, path):
        async with self._lock:
            reply = await self._rpc('read_file',path=_field(path))
            data = _decode(reply, 'content_b64')
            if reply.get('size') != len(data):
                raise ProtocolError('Read length mismatch')
            return data

    async def write_file(self, path, data):
        async with self._lock:
            step = min(MAX_BODY, self.limits.get('max_write_bytes', MAX_BODY))
            for offset in range(0, max(len(data),1), step):
                chunk = data[offset:offset+step]
                reply = await self._rpc('write_file',path=_field(path),append=offset>0,
                                        content_b64=base64.b64encode(chunk).decode())
                if reply.get('size') not in (len(chunk),offset+len(chunk)):
                    raise ProtocolError('Unexpected write acknowledgement size')
            return len(data)

    async def http(self, method, url, headers=None, body=b'', timeout_sec=120):
        async with self._lock:
            origin, path = _endpoint(url)
            allowed = (_endpoint(item['url']) for item in (self.task or {}).get('mcp_servers',[]))
            if not any(host==origin and path.startswith(base) for host,base in allowed):
                raise ProtocolError('URL outside task MCP servers')
            if len(body) > MAX_BODY:
                raise ProtocolError('Request body exceeds 10 MB')
            reply = await self._rpc('http',method=_field(method),url=url,headers=headers or {},
                                    body_b64=base64.b64encode(body).decode(),
                                    timeout_sec=max(1,min(600,timeout_sec)))
            return dict(reply, body=_decode(reply,'body_b64'))

    async def log(self, message):
        async with self._lock:
            await self._send('log',text=message)

    async def usage(self, model, input_tokens, output_tokens, cache_read_tokens=0):
        if model is not None and not isinstance(model,str):
            raise ProtocolError('Invalid model')
        counts = dict(input_tokens=input_tokens,output_tokens=output_tokens,
                      cache_read_tokens=cache_read_tokens)
        if any(type(n) is not int or not 0 <= n < 2**53 for n in counts.values()):
            raise ProtocolError('Invalid token count')
        async with self._lock:
            await self._send('usage',model=model,**counts)

    async def done(self, final_message):
        async with self._lock:
            await self._send('done',final_message=final_message)
            self.finished = True

    async def error(self, message):
        async with self._lock:
            await self._send('error',message=message)
            self.finished = True
