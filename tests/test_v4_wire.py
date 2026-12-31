import unittest
from examples.antigravity_mcp import _bounded_decision, _encode


class CompactHandoff(unittest.TestCase):
    def test_keep_child_offers_and_receipts(self):
        offer='c'*64
        note=dict(studio=dict(offers=[offer],revision='b'*64),latest_batch=['n'])
        result=dict(tool='compute',status='CALCULATED',handle='a'*64,revision='b'*64,
                    values={'one':'x'*30000})
        request=dict(state='ready',id='next',context=dict(frame=dict(children=[
            dict(id='notebook',op='index',result=note),
            dict(id='n',op='compute',result=result)])))
        reply=_bounded_decision(request,4000)
        index,calc=reply['context']['frame']['children']
        self.assertEqual(index['result']['studio']['offers'],[offer])
        self.assertEqual(calc['result']['handle'],result['handle'])
        self.assertEqual(calc['result']['revision'],result['revision'])
        self.assertLessEqual(len(_encode(reply).encode()),4000)
