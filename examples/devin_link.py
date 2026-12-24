"""Operator-only link. Fixed Smater endpoints over a single outbound SSH session."""
import argparse
import http.client
import inspect
import json
import re
import shlex
import subprocess


def remote(port,on_ready=None,interval=15):
    """Run on an isolated solver VM. Never listen on a network interface."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import json
    import select
    import sys

    incoming=sys.stdin.buffer
    outgoing=sys.stdout.buffer

    def call(packet):
        outgoing.write(b"SMATER-REQUEST "+packet+b"\n")
        outgoing.flush()
        for _ in range(16):
            line=incoming.readline(32000032)
            if not line or not line.endswith(b"\n"):
                raise SystemExit(1)
            if line.startswith(b"SMATER-RESPONSE "):
                return line[16:-1].split(b" ",1)
        raise RuntimeError("Unrecognized transport responses")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            try:
                size=int(self.headers.get("Content-Length","-1"))
                auth=self.headers.get("Authorization","")
                if (self.path not in ("/next","/reply") or not 0<=size<=150000
                        or self.headers.get("Transfer-Encoding") or not auth.startswith("Bearer ")):
                    return self.send_error(400)
                body=self.rfile.read(size).decode("utf-8")
                packet=json.dumps([self.path,auth[7:],body]).encode()
                if len(packet)>1000000:
                    return self.send_error(400)
                code,data=call(packet)
                self.send_response(int(code))
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(data)))
                self.send_header("Cache-Control","no-store")
                self.end_headers()
                self.wfile.write(data)
            except (ValueError,UnicodeError):
                self.send_error(400)

    class Server(HTTPServer):
        def get_request(self):
            sock,addr=super().get_request()
            sock.settimeout(10)
            return sock,addr

    with Server(("127.0.0.1",port),Handler) as server:
        token=on_ready(server.server_port) if on_ready else None
        print("SMATER-LINK",server.server_port,flush=True)
        def pulse():
            packet=json.dumps(["/next",token,json.dumps({"connection_check":True})]).encode()
            status,body=call(packet)
            if status!=b"200" or json.loads(body)!={"state":"link_ok"}:
                raise RuntimeError("Smater private broker check failed")
            return True
        if token:
            if not pulse():
                return
            # Confirm the actual VM launcher and HTTP path, not just the SSH pipe.
            from pathlib import Path
            import subprocess
            import time
            cmd=[sys.executable,"-I",str(Path.home()/".smater-go/client"),"check"]
            with subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE) as child:
                end=time.monotonic()+12
                while child.poll() is None and time.monotonic()<end:
                    if select.select([server],[],[],.05)[0]:
                        server.handle_request()
                if child.poll() is None:
                    child.kill()
                if child.wait() or json.loads(child.stdout.read(512))!={"state":"link_ok"}:
                    raise RuntimeError("Devin launcher health check did not complete")
            print("SMATER-CHECKED",flush=True)
        while True:
            ready=select.select([server,incoming],[],[],interval if token else None)[0]
            if incoming in ready:
                # No request is outstanding. Ignore stray input; only EOF closes us.
                if not incoming.read1(4096):
                    return
                continue
            if not ready:
                if not pulse():
                    return
                continue
            server.handle_request()


def remote_command(port):
    code=inspect.getsource(remote)+f"\nremote({int(port)})"
    return shlex.join(["python3","-I","-u","-c",code])


def ssh_command(session):
    name=session.removeprefix("devin-")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}",name):
        raise ValueError("use a Devin session ID only")
    return ["ssh","-T","-a","-x","-o","ClearAllForwardings=yes","-o","ServerAliveInterval=30",
            "-o","ServerAliveCountMax=3","-o","ControlMaster=no","-o","ControlPath=none",
            "devin-"+name+"@ssh.devin.ai",remote_command(8938)]


def exchange(line,port):
    """Treat everything from the VM as untrusted, including the HTTP route."""
    try:
        route,token,body=json.loads(line)
        if (route not in ("/next","/reply") or not re.fullmatch(r"[a-zA-Z0-9_-]{43}",token)
                or not isinstance(body,str) or len(body.encode())>150000):
            return 400,b"{}"
        if not isinstance(json.loads(body),dict):
            return 400,b"{}"
    except (TypeError,ValueError,RecursionError):
        return 400,b"{}"
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=30)
    try:
        conn.request("POST",route,body.encode(),{"Authorization":"Bearer "+token,
                                                 "Content-Type":"application/json"})
        reply=conn.getresponse()
        if reply.status!=200:
            return (reply.status if reply.status in (400,403) else 503),b"{}"
        payload=reply.read(32000001)
        if len(payload)>32000000 or b"\n" in payload:
            return 503,b"{}"
        return 200,payload
    except (OSError,http.client.HTTPException):
        return 503,b"{}"
    finally:
        conn.close()


def read_ready(stream):
    for _ in range(16):
        line=stream.readline(4096)
        if not line:
            break
        match=re.fullmatch(rb"SMATER-LINK ([0-9]{1,5})\r?\n",line)
        if match:
            return int(match[1])
    raise RuntimeError("SSH did not start the isolated Python client. Leave the task stopped.")


def relay(reader,writer,port,confirmed=None):
    while line:=reader.readline(1000032):
        if line==b"SMATER-CHECKED\n":
            if confirmed:
                confirmed()
                confirmed=None
            continue
        if not line.startswith(b"SMATER-REQUEST "):
            continue
        if len(line)>1000016 or not line.endswith(b"\n"):
            raise ValueError("invalid SSH frame")
        code,data=exchange(line[15:],port)
        writer.write(b"SMATER-RESPONSE "+str(code).encode()+b" "+data+b"\n")
        writer.flush()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session",help="fresh isolated Devin session ID (no URL or token)")
    args=parser.parse_args()
    with subprocess.Popen(ssh_command(args.session),stdin=subprocess.PIPE,stdout=subprocess.PIPE) as ssh:
        try:
            if read_ready(ssh.stdout)!=8938:
                raise RuntimeError("unexpected remote port")
            print("Private link ready. Keep open for this one session. Set SMATER_URL to http://127.0.0.1:8938 on the solver.",flush=True)
            relay(ssh.stdout,ssh.stdin,8938)
            raise SystemExit("SSH link closed.")
        except KeyboardInterrupt:
            pass
        finally:
            if ssh.poll() is None:
                ssh.terminate()


if __name__=="__main__":
    main()
