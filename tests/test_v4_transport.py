"""Run the complete worked example through the actual isolated CPython request and reply."""
import asyncio
import inspect
import unittest
from examples.v4_review import study
from tests.test_delivery_transport import Client
from smater_rplm import isolation


class Transport(unittest.TestCase):
    def test_worker_delivery(self):
        code = """import hashlib,json,smater
from smater import studio,closure
from pathlib import Path
from tempfile import TemporaryDirectory
""" + inspect.getsource(study).replace("s=sdk.install()", "s=smater") + """
with TemporaryDirectory() as folder:
    result=study(Path(folder))
"""
        client=Client()
        try:
            tests="assert result['ready'] and result['design']['r']==[10,'ohm'] and result['graph_nodes']==4"
            response=asyncio.run(isolation.execute(client,dict(code=code,tests=tests)))
            self.assertEqual(response['status'],'PASS',str(response.get('output'))[-400:])
            self.assertEqual(client.executions,1)
            self.assertTrue(all(not p.exists() for p in client.writes))
        finally:
            for p in client.writes:
                p.unlink(missing_ok=True)
