"""Wire-level tests with an in-memory evaluator. No network or evaluator fixtures."""
import asyncio
import base64
import json
import unittest
from unittest.mock import patch

from smater_rplm.ple_transport import PLEClient, Cancelled, ProtocolError, Truncated


URL = 'http://127.0.0.1:8000/mcp/'


class Socket:
    def __init__(self, *replies):
        self.received = []
        self.task = dict(type='task', protocol=1, session='s', instruction='Design',
                         workdir='/app', mcp_servers=[{'name': 'local', 'url': URL}],
                         limits=dict(max_write_bytes=3, max_output_bytes=9,
                                     exec_timeout_sec=12, agent_timeout_sec=150))
        self.replies = [self.task, *replies]

    async def send(self, frame):
        assert isinstance(frame, str)
        self.received.append(json.loads(frame))
        await asyncio.sleep(0)

    async def recv(self):
        reply = self.replies.pop(0)
        if self.received:
            reply = {'type': 'result', 'id': self.received[-1]['id'], **reply}
        return json.dumps(reply)


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def connect(self, *responses):
        self.socket = Socket(*responses)
        client = PLEClient(self.socket)
        self.assertEqual((await client.start())['workdir'], '/app')
        return client

    async def test_chunked_write_and_empty_file(self):
        client = await self.connect(*[{'ok': True, 'size': n} for n in (3, 3, 1, 0)])
        self.assertEqual(await client.write_file('out', b'ABCDEFG'), 7)
        self.assertEqual(await client.write_file('empty', b''), 0)
        sent = self.socket.received
        self.assertEqual([r['append'] for r in sent], [False, True, True, False])
        self.assertEqual([base64.b64decode(r['content_b64']) for r in sent],
                         [b'ABC', b'DEF', b'G', b''])
        self.assertEqual(len({r['id'] for r in sent}), 4)

    async def test_read_integrity(self):
        ok = dict(ok=True, size=2, content_b64='AP8=', truncated=False)
        client = await self.connect(ok, dict(ok,truncated=True), dict(ok,size=3), dict(ok,content_b64='?'))
        self.assertEqual(await client.read_file('mixed'), b'\x00\xff')
        with self.assertRaises(Truncated):
            await client.read_file('large')
        for _ in range(2):
            with self.assertRaises(ProtocolError):
                await client.read_file('corrupt')

    async def test_wrong_reply_is_not_acknowledged(self):
        client = await self.connect(dict(id='other',ok=True,size=1))
        with self.assertRaises(ProtocolError):
            await client.write_file('a', b'x')

    async def test_timeout_and_flags(self):
        client = await self.connect(dict(exit_code=124,output='abc',timed_out=True,truncated=True))
        result = await client.exec('simulate', timeout_sec=50)
        self.assertTrue(result['timed_out'] and result['truncated'])
        self.assertEqual(self.socket.received[0]['timeout_sec'], 12)

    async def test_cancel_allows_final_message(self):
        client = await self.connect(dict(type='cancel',reason='timeout'))
        with self.assertRaises(Cancelled):
            await client.exec('inspect')
        with self.assertRaises(TimeoutError):
            await client.exec('inspect')
        await client.usage('model',10,3,4)
        await client.done('Partial result')
        self.assertEqual(self.socket.received[-1],dict(type='done',final_message='Partial result'))
        with self.assertRaises(ProtocolError):
            await client.done('again')

    async def test_concurrent_writes_do_not_interleave(self):
        client = await self.connect(*[dict(ok=True,size=3)]*4)
        await asyncio.gather(*(client.write_file(name,b'000111') for name in ('a','b')))
        paths = [r['path'] for r in self.socket.received]
        self.assertEqual(paths, ['a','a','b','b'])

    async def test_no_blind_replay(self):
        client = await self.connect(dict(ok=True,size=3), dict(ok=False,error='no space'))
        with self.assertRaisesRegex(ProtocolError,'no space'):
            await client.write_file('target',b'0123456789')
        self.assertEqual(len(self.socket.received), 2)

    async def test_mcp_approved_only(self):
        client = await self.connect(dict(ok=True,status=200,headers={},body_b64='MQ==',truncated=False),
                                    dict(ok=True,status=200,headers={},body_b64='MQ==',truncated=True))
        for url in [URL+'../outside', URL+'%2e%2e', URL+'x%2F', URL+'p;v', URL+'a\\b',
                    URL.replace('127.0.0.1','example.org'), URL.replace('/mcp/', '/mcp-other')]:
            with self.assertRaises(ProtocolError):
                await client.http('GET',url)
        self.assertEqual((await client.http('POST',URL+'api?q=1',body=b'{}'))['body'], b'1')
        with self.assertRaises(Truncated):
            await client.http('GET',URL)

    async def test_validate_before_send(self):
        client = await self.connect()
        for invalid in (True, -1, 0.1, 2**53):
            with self.assertRaises(ProtocolError):
                await client.usage('m',invalid,0)
        with self.assertRaises(ProtocolError):
            await client.read_file('bad\x00file')
        with patch('smater_rplm.ple_transport.MAX_FRAME', 32):
            with self.assertRaises(ProtocolError):
                await client.log('⚡'*10)
        self.assertEqual(self.socket.received, [])

    async def test_protocol_mismatch(self):
        socket = Socket()
        socket.task['protocol'] = 2
        with self.assertRaises(ProtocolError):
            await PLEClient(socket).start()
