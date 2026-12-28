"""Loopback-only capability broker. The solver receives no path or host shell."""
import base64
import json
import secrets
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from smater_rplm.decision_channel import pending, respond


class Broker:
    def __init__(self):
        self.grants={}
        self.lock=threading.Lock()

    def grant(self,name,folder):
        key=secrets.token_urlsafe(32)
        with self.lock:
            self.grants[key]=(name,folder,None)
        return key

    def end(self,key,state):
        with self.lock:
            name,folder,_=self.grants[key]
            self.grants[key]=(name,folder,state)

    def handle(self,key,op,args):
        with self.lock:
            if key not in self.grants:
                raise PermissionError()
            name,folder,done=self.grants[key]
            if done:
                if op!="next":
                    raise PermissionError()
                return {"state":done}
            mailbox=folder/"mailbox"
            if not isinstance(args,dict):
                raise ValueError()
            if op=="reply" and set(args)=={"id","answer"}:
                if not isinstance(args["answer"],dict) or args["answer"].get("action") not in ("plan","finish","hold"):
                    raise ValueError("invalid action")
                respond(mailbox,args["id"],args["answer"])
                return dict(state="accepted")
            if op!="next" or args:
                raise ValueError("only next or reply")
            p=pending(mailbox)
            if p is None:
                return dict(state="waiting")
            return dict(state="decision",id=p["id"],instructions=p["instructions"],
                        context=p["context"],max_reply_bytes=p["max_reply_bytes"],
                        images=[base64.b64encode(Path(f).read_bytes()).decode() for f in p["images"]])


@contextmanager
def serve_local(broker,port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a):
            pass

        def do_POST(self):
            self.connection.settimeout(10)
            try:
                token=self.headers.get("Authorization","")
                if not token.startswith("Bearer "):
                    raise PermissionError()
                size=int(self.headers.get("Content-Length","-1"))
                if self.path not in ("/next","/reply") or not 0<=size<=150000 or self.headers.get("Transfer-Encoding"):
                    raise ValueError()
                reply=broker.handle(token[7:],self.path[1:],json.loads(self.rfile.read(size)))
                body=json.dumps(reply,separators=(",",":")).encode()
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.send_header("Cache-Control","no-store")
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except PermissionError:
                self.send_error(403)
            except (ValueError,TypeError,KeyError,RecursionError):
                self.send_error(400)
            except Exception:
                self.send_error(503)

    class _Server(ThreadingHTTPServer):
        daemon_threads=True
        allow_reuse_address=True

    with _Server(("127.0.0.1",port),Handler) as server:
        t=threading.Thread(target=server.serve_forever,daemon=True)
        t.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            t.join()
