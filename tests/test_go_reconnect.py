"""Loss of transport must not destroy the solver entry point or start a task."""
import json
import io
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock,patch

from examples import devin_go as go, devin_link as link
from examples.smater_queue import TaskQueue
from smater_ops.bridge import serve_local


class Restore(unittest.TestCase):
    def test_ignore_nonprotocol_ssh_lines(self):
        reader=io.BytesIO(b"Remote status message\n\r\n")
        writer=io.BytesIO()
        link.relay(reader,writer,1)
        self.assertEqual(writer.getvalue(),b"")

    def test_remote_tolerates_unexpected_idle_input(self):
        with tempfile.TemporaryDirectory() as home:
            env=dict(os.environ,HOME=home)
            cmd=shlex.split(link.remote_command(0))
            with subprocess.Popen(cmd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as ssh:
                try:
                    link.read_ready(ssh.stdout)
                    ssh.stdin.write(b"\r\n")
                    ssh.stdin.flush()
                    time.sleep(.25)
                    self.assertIsNone(ssh.poll())
                    ssh.stdin.close()
                    self.assertEqual(ssh.wait(timeout=3),0)
                finally:
                    if ssh.poll() is None:
                        ssh.kill()
    def test_interactive_reconnect_rotates_only_session_token(self):
        launch=Mock()
        q=TaskQueue(Path("."),[{"id":"one"}],secrets.token_urlsafe(32),launch,busy=lambda:False)
        q.ticket=("previous","stale")
        keys=[]
        def connect(s,queue):
            keys.append(queue.secret)
            if len(keys)==1:
                raise ConnectionError("synthetic SSH loss")
        with patch.object(go,"connect",side_effect=connect),patch("builtins.input",return_value=""), \
                patch.object(sys.stdin,"isatty",return_value=True):
            go.supervise("test",q)
        self.assertEqual(len(set(keys)),2)
        self.assertIsNone(q.ticket)
        launch.assert_not_called()

    def test_authenticated_heartbeat_is_read_only(self):
        launch=Mock()
        key=secrets.token_urlsafe(32)
        queue=TaskQueue(Path("."),[{"id":"one"}],key,launch,busy=Mock(return_value=False))
        with self.assertRaises(PermissionError):
            queue.handle("wrong","next",{"connection_check":True})
        self.assertEqual(queue.handle(key,"next",{"connection_check":True}),{"state":"link_ok"})
        launch.assert_not_called()

    def test_idle_disconnect_then_reauthenticate_same_home(self):
        with tempfile.TemporaryDirectory() as home:
            entry=Path(home)/".smater-go/client"
            env=dict(os.environ,HOME=home)
            launch=Mock()
            for i in range(2):
                key=secrets.token_urlsafe(32)
                queue=TaskQueue(Path(home),[{"id":"one"}],key,launch,busy=lambda:False)
                checked=threading.Event()
                queue.handle=Mock(wraps=queue.handle)
                cmd=shlex.split(go.bootstrap_command(interval=0.2))
                with serve_local(queue) as port,subprocess.Popen(cmd,env=env,stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE) as ssh:
                    try:
                        ssh.stdin.write((key+"\n").encode());ssh.stdin.flush()
                        link.read_ready(ssh.stdout)
                        thread=threading.Thread(target=link.relay,args=(ssh.stdout,ssh.stdin,port),
                                                kwargs={"confirmed":checked.set},daemon=True)
                        thread.start()
                        self.assertTrue(checked.wait(3))
                        calls=queue.handle.call_count
                        self.assertGreaterEqual(calls,2,"verify both SSH and the remote CLI before readiness")
                        time.sleep(.55)
                        self.assertGreater(queue.handle.call_count,calls)
                        out=subprocess.run([sys.executable,entry,"check"],capture_output=True,
                                           timeout=4,env=env,text=True,check=True)
                        self.assertEqual(json.loads(out.stdout),{"state":"link_ok"})
                        self.assertNotIn(key,entry.read_text()+out.stdout+out.stderr)
                        self.assertEqual(entry.parent.stat().st_mode&0o777,0o700)
                        launch.assert_not_called()
                        ssh.stdin.close()
                        self.assertEqual(ssh.wait(timeout=4),0)
                        thread.join(3)
                        self.assertFalse(thread.is_alive())
                        self.assertTrue(entry.is_file())
                        self.assertFalse((entry.parent/"active").exists())
                        out=subprocess.run([sys.executable,entry,"reply","1"*48],env=env,text=True,
                                           input="{}",capture_output=True,timeout=3)
                        self.assertEqual(json.loads(out.stdout)["state"],"link_offline")
                        self.assertNotEqual(out.returncode,0)
                    finally:
                        if ssh.poll() is None:
                            ssh.kill()
