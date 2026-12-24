import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
import time
from urllib import request, error

from smater_rplm.kaggle_account import Credentials
from smater_rplm.kaggle_bridge import (Bridge, Policy, Paused, endpoint, proxy, tariff)
from smater_rplm.kaggle_meter import Meter

SLUG='gemini-3.8-flash'
RESULT={'model':'google/'+SLUG,'choices':[{'message':{'content':'{"action":"finish"}'}}],
        'usage':{'prompt_tokens':1000,'completion_tokens':50,
                 'prompt_tokens_details':{'cached_tokens':150}}}
QUOTA={'daily_remaining':10000000,'daily_total':10000000,
       'monthly_remaining':99920000,'monthly_total':100000000}


class BridgeTests(unittest.TestCase):
    def setUp(self):
        d=TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.meter=Meter(Path(d.name)/'ledger')
        self.account=Mock()
        self.account.credentials.return_value=Credentials('https://mp.kaggle.net/models','hidden-fixture',time.time()+3600)
        self.account.quota.return_value=dict(QUOTA)
        self.account.models.return_value={SLUG:'display'}
        self.policy=Policy(tariff('0.25'),tariff('1.50'),max_output=1024)
        self.transport=Mock(return_value=RESULT)
        self.bridge=Bridge(SLUG,self.meter,'pilot',self.policy,account=self.account,post=self.transport)
        self.req=dict(model=SLUG,max_completion_tokens=12288,messages=[dict(role='user',content='check')])

    def test_url_and_routing(self):
        for suffix in ('','/','/openapi','/openapi/v1/'):
            self.assertEqual(endpoint('https://mp.kaggle.net/models'+suffix),
                             'https://mp.kaggle.net/models/openapi/v1/chat/completions')
        with self.assertRaises(Exception):endpoint('https://api.example.org')
        got=self.bridge.call(self.req)
        self.assertEqual(got['usage'],RESULT['usage'])
        dest,key,body=self.transport.call_args.args
        self.assertTrue(dest.startswith('https://mp.kaggle.net/'))
        self.assertEqual(key,'hidden-fixture')
        self.assertEqual(body['model'],'google/'+SLUG)
        self.assertEqual(body['max_completion_tokens'],1024)
        self.assertEqual(self.meter.summary('pilot')['spent_micros'],325)
        self.assertEqual(self.meter.summary('pilot')['cached_tokens'],150)

    def test_invalid_request_never_fetches_credentials(self):
        for change in [dict(model=SLUG+'-judge'),dict(model='another'),dict(n=2),
                       dict(stream=True),dict(max_completion_tokens=-1),
                       dict(messages=[{'role':'user','content':[{'type':'image_url','image_url':{'url':'https://other.com'}}]}])]:
            with self.assertRaises(ValueError):self.bridge.call(dict(self.req,**change))
        self.account.credentials.assert_not_called()
        self.transport.assert_not_called()

    def test_quota_pause_before_inference(self):
        self.account.quota.return_value['daily_remaining']=5000
        with self.assertRaises(Paused):self.bridge.call(self.req)
        self.transport.assert_not_called()
        self.assertEqual(self.meter.summary('pilot')['calls'],0)

    def test_no_retry_and_no_fallback_on_timeout(self):
        self.transport.side_effect=TimeoutError('hidden-fixture')
        with self.assertRaises(Paused) as failed:self.bridge.call(self.req)
        self.assertNotIn('hidden-fixture',str(failed.exception))
        with self.assertRaises(Paused):self.bridge.call(self.req)
        self.assertEqual(self.transport.call_count,1)
        self.assertEqual(self.meter.summary('pilot')['pending'],1)

    def test_missing_usage_blocks_subsequent_calls(self):
        self.transport.return_value={}
        for _ in range(2):
            with self.assertRaises(Paused):self.bridge.call(self.req)
        self.assertEqual(self.transport.call_count,1)

    def test_rate_guards(self):
        for x in ('nan','inf','0','-1','-0.0','100000000000','0.00000001'):
            with self.assertRaises(ValueError):tariff(x)
        with self.assertRaises(ValueError):Policy(tariff('1'),tariff('1'),floor=0)

    def test_loopback_authentication(self):
        with proxy(self.bridge) as (base,secret):
            opener=request.build_opener(request.ProxyHandler({}))
            def call(path,key):
                r=request.Request(base+path,json.dumps(self.req).encode(),
                        {'Content-Type':'application/json','Authorization':'Bearer '+key})
                with opener.open(r,timeout=3) as res:return json.load(res)
            for path,key in [('/v1/chat/completions','bad'),('/other',secret)]:
                with self.assertRaises(error.HTTPError):call(path,key)
            self.transport.assert_not_called()
            self.assertEqual(call('/v1/chat/completions',secret)['usage'],RESULT['usage'])
    def test_unexplained_quota_drop_pauses(self):
        self.account.quota.side_effect=[dict(QUOTA),dict(QUOTA,daily_remaining=9900000)]
        with self.assertRaises(Paused):self.bridge.call(self.req)
        self.assertEqual(self.meter.summary('pilot')['spent_micros'],100000)
        self.assertEqual(self.bridge.receipts[0]['observed_delta_micros'],100000)
        with self.assertRaises(Paused):self.bridge.call(self.req)
        self.assertEqual(self.transport.call_count,1)

    def test_rounding_billed_conservatively(self):
        self.account.quota.side_effect=[dict(QUOTA),dict(QUOTA,daily_remaining=9990000)]
        self.bridge.call(self.req)
        self.assertEqual(self.meter.summary('pilot')['spent_micros'],10000)
        self.assertEqual(self.bridge.receipts[0]['token_estimate_micros'],325)

    def test_deadline_before_inference(self):
        from unittest.mock import patch
        with patch('smater_rplm.kaggle_bridge.time.monotonic',side_effect=[100,211,212,213,214,215]):
            with self.assertRaises(Paused):self.bridge.call(self.req)
        self.transport.assert_not_called()
