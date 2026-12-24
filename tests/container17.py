"""Offline-only Docker → loopback → synthetic upstream acceptance test."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from smater_rplm.kaggle_account import Credentials
from smater_rplm.kaggle_bridge import Bridge, Policy, tariff, proxy
from smater_rplm.kaggle_meter import Meter


def main(image):
    account=Mock()
    model="gemini-3.8-flash"
    account.quota.return_value={'daily_total':10000000,'daily_remaining':10000000,
                  'monthly_total':100000000,'monthly_remaining':100000000}
    account.models.return_value={model:'Gemini'}
    account.credentials.return_value=Credentials('https://mp.kaggle.net/models','synthetic-key',time.time()+3600)
    def stub(url,key,payload):
        assert key=='synthetic-key' and payload['model']=='google/'+model
        return dict(choices=[{'message':{'content':'{"action":"finish","answer":"fixture passed"}'}}],
                    usage=dict(prompt_tokens=30,completion_tokens=10))
    with tempfile.TemporaryDirectory() as base:
        meter=Meter(Path(base)/'ledger')
        bridge=Bridge(model,meter,'offline',Policy(tariff('.25'),tariff('1.5')),
                      account=account,post=stub)
        with proxy(bridge) as (url,secret):
            code="""import sys,os
sys.path.insert(0,'/opt/harness/src')
from smater_rplm.hosted import HostedModel
g=HostedModel(os.environ['MODEL_BASE_URL'],os.environ['MODEL_NAME'],os.environ['MODEL_API_KEY'],lambda *a:None,timeout=8)
assert g('{}',512).data['answer']=='fixture passed'
print('OK: isolated harness to host adapter')
"""
            env=dict(os.environ,MODEL_BASE_URL=url.replace('127.0.0.1','host.docker.internal')+'/v1',
                     MODEL_NAME=model,MODEL_API_KEY=secret)
            subprocess.run(['docker','run','--rm','--pull','never','--platform','linux/amd64',
                '--read-only','--user','1000:1000','--memory','4g','--cpus','2',
                '--tmpfs','/tmp:rw,size=64m,mode=1777','-e','HOME=/tmp',
                '-e','MODEL_BASE_URL','-e','MODEL_NAME','-e','MODEL_API_KEY',
                '--entrypoint','/opt/harness/venv/bin/python',image,'-B','-c',code],
                env=env,check=True,timeout=60)
        record=meter.summary('offline')
        assert record['spent_micros']==23 and record['calls']==1 and record['pending']==0
        print('OK: simulated usage settled. No Kaggle calls.')
if __name__=='__main__':
    main(sys.argv[1])
