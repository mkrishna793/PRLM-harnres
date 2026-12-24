import asyncio
import json
import unittest
from threading import Event
from smater_rplm.ple_transport import PLEClient, Cancelled

class BlockingSocket:
    def __init__(self):
        self.replies=asyncio.Queue()
        self.sent=[]
    async def recv(self):return json.dumps(await self.replies.get())
    async def send(self,msg):self.sent.append(json.loads(msg))

class Cancellation(unittest.IsolatedAsyncioTestCase):
    async def test_during_inference_no_other_rpc_required(self):
        socket=BlockingSocket()
        client=PLEClient(socket)
        client.task={}
        stopped=Event()
        watcher=asyncio.create_task(client.monitor(stopped))
        try:
            await socket.replies.put({'type':'cancel'})
            await asyncio.wait_for(watcher,1)
            self.assertTrue(stopped.is_set())
            self.assertTrue(client.cancelled)
            with self.assertRaises(Cancelled):await client.exec('blocked')
            self.assertEqual([m['type'] for m in socket.sent],['done'])
        finally:
            watcher.cancel()
            await asyncio.gather(watcher,return_exceptions=True)

    async def test_receives_one_response_and_cancels_inflight_request(self):
        socket=BlockingSocket()
        client=PLEClient(socket)
        client.task={}
        stopped=Event()
        watcher=asyncio.create_task(client.monitor(stopped))
        await asyncio.sleep(0)
        try:
            await socket.replies.put(dict(type='result',id='1',ok=True,exit_code=0,output='x',
                                          truncated=False,timed_out=False))
            self.assertEqual((await client.exec('ok'))['output'],'x')
            call=asyncio.create_task(client.exec('long'))
            await asyncio.sleep(0)
            await socket.replies.put({'type':'cancel'})
            with self.assertRaises(Cancelled):await asyncio.wait_for(call,1)
            await asyncio.wait_for(watcher,1)
            self.assertTrue(client.finished)
        finally:
            watcher.cancel()
            await asyncio.gather(watcher,return_exceptions=True)
