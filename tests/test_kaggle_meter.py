from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from smater_rplm.kaggle_meter import Meter, Paused


class MeterTests(TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)/'meter.sqlite'
        self.m = Meter(self.path)
        self.quota = dict(daily_total=1000,daily_remaining=950,
                          monthly_total=5000,monthly_remaining=4500)
        self.defaults = dict(maximum=100,daily=900,monthly=4000,
                             quota=self.quota,run_limit=700,floor=40)

    def hold(self,run='a',**changes):
        return self.m.reserve(run,**{**self.defaults,**changes})

    def pay(self,ticket,actual=90):
        self.m.settle(ticket,actual,input_tokens=50,output_tokens=9,cached_tokens=7)

    def test_interrupted_and_manual_recovery(self):
        t = self.hold()
        self.m = Meter(self.path)
        self.assertEqual(self.m.summary('a')['reserved_micros'],100)
        with self.assertRaises(Paused):self.hold('b')
        with self.assertRaises(ValueError):self.m.reconcile(t,90,note=' ')
        self.m.reconcile(t,90,note='confirmed by account statement')
        self.assertEqual(self.m.summary('a')['spent_micros'],90)
        with self.assertRaises(ValueError):self.pay(t)
        self.hold('b')

    def test_single_global_pending(self):
        def try_hold(i):
            try:return Meter(self.path).reserve(str(i),**self.defaults)
            except Paused:return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            held = list(pool.map(try_hold,range(12)))
        self.assertEqual(sum(bool(x) for x in held),1)

    def test_actual_charge_and_persistent_run_limit(self):
        t = self.hold(maximum=700)
        self.pay(t,600)
        self.m = Meter(self.path)
        with self.assertRaises(Paused):self.hold(maximum=101)
        self.pay(self.hold(),100)
        out=self.m.summary('a')
        self.assertEqual([out[k] for k in ('spent_micros','pending','calls','input_tokens',
                          'output_tokens','cached_tokens')],[700,0,2,100,18,14])
        self.hold('other')

    def test_lagging_daily_and_monthly_remote_quota(self):
        for unit in ('daily','monthly'):
            with self.subTest(unit):
                self.m=Meter(self.path.with_suffix('.'+unit))
                original=self.quota.copy()
                self.quota[unit+'_remaining']=240
                self.pay(self.hold(),80)
                self.pay(self.hold(),80)
                with self.assertRaises(Paused):self.hold('b',maximum=41)
                self.quota.update(original)
                with self.assertRaises(Paused):self.hold('b',maximum=41)
                self.hold('b',maximum=40)

    @patch('smater_rplm.kaggle_meter.time.time_ns')
    def test_rollover_and_clock_reversal(self,clock):
        day=86400*10**9
        clock.return_value=40*day
        self.pay(self.hold(),100)
        clock.return_value=39*day
        with self.assertRaises(Paused):self.hold('b')
        clock.return_value=40*day+1
        with self.assertRaises(Paused):self.hold('b',daily=199)
        clock.return_value=41*day+1
        with self.assertRaises(Paused):self.hold('b',monthly=199)
        self.pay(self.hold('b',daily=100),100)
        clock.return_value=73*day
        self.hold('c',monthly=100)

    def test_uncertain_overrun_stops_future_inference(self):
        t=self.hold()
        with self.assertRaises(Paused):self.pay(t,101)
        self.assertEqual(self.m.summary('a')['spent_micros'],101)
        with self.assertRaises(Paused):self.hold('other')
        with self.assertRaises(ValueError):self.m.reconcile(t,99,note='undercount')
        self.m.reconcile(t,101,note='confirmed')
        self.hold()

    def test_bad_parameters_fail_closed(self):
        for bad in [dict(daily=0),dict(maximum=True),dict(floor=-1),dict(quota={}),
                    dict(quota={**self.quota,'daily_remaining':1100}),dict(run_limit=1.5)]:
            with self.assertRaises(ValueError):self.hold(**bad)
        with self.assertRaises(Paused):self.hold(floor=851)
        with self.assertRaises(Paused):self.hold(maximum=701)
        t=self.hold()
        with self.assertRaises(ValueError):
            self.m.settle(t,90,input_tokens=5,output_tokens=2,cached_tokens=6)
        with self.assertRaises(Paused):self.hold()
