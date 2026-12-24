"""Exercise both ends across a subprocess pipe with synthetic broker grants."""
import json
from pathlib import Path
import shlex
import subprocess
import tempfile
import threading
from unittest import TestCase, mock

from examples import devin_link as link
from smater_ops.bridge import Broker, serve_local
from smater_ops.solver import post


class SSHBridge(TestCase):
    def test_target_is_fixed_and_never_an_ssh_option(self):
        cmd=link.ssh_command("devin-ab12")
        self.assertEqual(cmd[-2],"devin-ab12@ssh.devin.ai")
        self.assertIn("ClearAllForwardings=yes",cmd)
        self.assertIn("-a",cmd)
        for name in ["-Fconfig","x@example.org","x; echo hello","", "a\nb"]:
            with self.assertRaises(ValueError):
                link.ssh_command(name)

    def test_peer_cannot_request_other_paths_or_inject_headers(self):
        data=[["/admin","A"*43,"{}"],["/next","B"*42+"\n","{}"],["/reply","x"*43,"*"*150001]]
        with mock.patch.object(link.http.client,"HTTPConnection") as conn:
            for item in data:
                self.assertEqual(link.exchange(json.dumps(item).encode(),8938)[0],400)
            conn.assert_not_called()

    def test_real_http_both_sides_offline_subprocess(self):
        broker=Broker()
        with tempfile.TemporaryDirectory() as folder,serve_local(broker) as port:
            key=broker.grant("synthetic",Path(folder))
            broker.end(key,"sealed")
            with subprocess.Popen(shlex.split(link.remote_command(0)),stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE) as ssh:
                try:
                    remote=link.read_ready(ssh.stdout)
                    t=threading.Thread(target=link.relay,args=(ssh.stdout,ssh.stdin,port),daemon=True)
                    t.start()
                    url=f"http://127.0.0.1:{remote}"
                    active=broker.grant("active",Path(folder))
                    packet=dict(id="1"*48,instructions="synthetic",context="ΔT\n①",images=[],max_reply_bytes=4096)
                    with mock.patch("smater_ops.bridge.pending",return_value=packet), mock.patch(
                            "smater_ops.bridge.respond") as respond:
                        self.assertEqual(post(url,"next",active,{},local=True)["context"],packet["context"])
                        data=dict(id=packet["id"],answer={"action":"plan","source":"ΔT"})
                        self.assertEqual(post(url,"reply",active,data,local=True),{"state":"accepted"})
                        respond.assert_called_once_with(Path(folder)/"mailbox",packet["id"],data["answer"])
                    self.assertEqual(post(url,"next",key,{},local=True),{"state":"sealed"})
                    with self.assertRaisesRegex(ValueError,"HTTP 403"):
                        post(url,"next","x"*43,{},local=True)
                    with self.assertRaisesRegex(ValueError,"HTTP 400"):
                        post(url,"admin",key,{},local=True)
                    ssh.stdin.close()
                    self.assertEqual(ssh.wait(timeout=5),0)
                    t.join(3)
                    self.assertFalse(t.is_alive())
                finally:
                    if ssh.poll() is None:
                        ssh.kill()
