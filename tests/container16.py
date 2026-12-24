"""Network-disabled Docker acceptance test. Scripted model, real web transports and task Python."""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys

if os.environ.get('SMATER_FIXTURE_CONTAINER')!='1' or not Path('/.dockerenv').exists():
    raise RuntimeError('Run only in a dedicated disposable test container')
sys.path.insert(0,os.environ['SMATER_FIXTURE_ENTRY'])
from serve import handle
from websockets.asyncio.server import serve
from websockets.asyncio.client import connect

INPUT=Path('/filesystem/demo/spec.txt')
OUTPUT=INPUT.parent/'output'/'report.json'

def plan(op,**kw):
    return {'action':'plan','jobs':[dict(op=op,**kw)]}

def python(code,tests,files=False):
    return plan('python',spec=dict(code=code,tests=tests,artifacts=[str(OUTPUT)] if files else []))

def step(frame):
    children=frame['children']
    inputs=frame['inputs']
    count=len(children)
    result=children[-1]['result'] if children else {}
    if inputs.get('role')=='delivery_review':
        if not count:return plan('search',query='required')
        if count==1:return python("import json\nr=json.loads(OUT[0].read_bytes())",
                                  "assert r['current_A']==12/6 and r['stations']==2")
        assert result['readback'] and result['tests']=='PASS',result
        return dict(action='finish',answer='Independent calculation agrees.',verdict='PASS',
                    refs=[children[0]['result']['hits'][0]['ref']])
    if inputs.get('subtask'):
        if inputs['question']=='Find the issued current limit':
            if count==0:return plan('candidates')
            ref=children[0]['result']['hits'][0]['ref']
            if count==1:return plan('bind',items=[dict(name='limit',ref=ref,quote='2 A',unit='A')])
            assert result['status']=='RECORDED',result
            return dict(action='finish',answer='2 A',refs=[ref])
        if count==0:return plan('reason',question='Find the issued current limit')
        return dict(action='finish',answer='2 A',refs=result['refs'])
    if count==0:return plan('reason',question='Identify circuit requirements')
    if count==1:return plan('independent',spec=dict(kind='dc_network',
        nodes=[['A','12 V','2 A'],['B','0 V','-2 A']],
        branches=[['A','B','6 ohm',{'$fact':'limit'},'30 W']]),save_as='dc_check')
    if count==2:
        assert result['status']=='PASS',result
        return plan('feasible',spec={'c':[1],'bounds':[[0,5]],'integrality':[1],
                    'constraints':[{'a':[1],'min':{'$fact':'limit','numeric':True}}]},save_as='stations')
    if count==3:
        assert result['status']=='FEASIBLE' and result['incumbent']==[2],result
        return python("raise ValueError('fixture failure')","assert False",True)
    if count==4:
        assert result['status']=='FAIL',result
        return python("import json\nOUT[0].parent.mkdir(exist_ok=True)\nOUT[0].write_text(json.dumps(dict(current_A=12/6,stations=2)))",
                      "assert OUT[0].stat().st_size>4",True)
    return dict(action='finish',refs=children[0]['result']['refs'],answer='Verified fixture.',outputs=[str(OUTPUT)])

async def model(reader,writer):
    try:
        head=await reader.readuntil(b'\r\n\r\n')
        size=int(next(x.split(b':',1)[1] for x in head.lower().splitlines() if x.startswith(b'content-length:')))
        body=json.loads(await reader.readexactly(size))
        frame=json.loads(body['messages'][1]['content'][0]['text'])['frame']
        data=json.dumps(dict(usage={'prompt_tokens':120,'completion_tokens':32},
            choices=[dict(message={'content':json.dumps(step(frame))})])).encode()
        writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: '+str(len(data)).encode()+b'\r\nConnection: close\r\n\r\n'+data)
        await writer.drain()
    finally:
        writer.close()

async def main():
    INPUT.parent.mkdir(parents=True,exist_ok=True)
    INPUT.write_text('The required load current must be 2 A.')
    async with await asyncio.start_server(model,'127.0.0.1',0) as provider, serve(handle,'127.0.0.1',0,ping_interval=None) as gateway:
        os.environ.update(MODEL_BASE_URL='http://127.0.0.1:%s/v1'%provider.sockets[0].getsockname()[1],MODEL_NAME='scripted-fixture')
        async with connect('ws://127.0.0.1:%s'%gateway.sockets[0].getsockname()[1],max_size=16<<20,ping_interval=None) as ws:
            await ws.send(json.dumps(dict(type='task',protocol=1,instruction='Write required engineering data to '+str(OUTPUT),
              limits=dict(exec_timeout_sec=40,agent_timeout_sec=210,max_write_bytes=10**7,max_output_bytes=100000))))
            counts=0
            trace=None
            async for raw in ws:
                msg=json.loads(raw)
                op=msg['type']
                if op=='usage':
                    counts+=1
                    continue
                if op=='log':
                    if msg['text'].startswith('SMATER_RUN '):
                        trace=json.loads(msg['text'][11:])
                    continue
                if op=='done':
                    assert msg['final_message']=='Verified fixture.' and trace and trace['reason_edges']>=3,trace
                    assert counts==trace['model_calls'] and trace['integrity_verified'] and trace['formats'],trace
                    print('PASS',counts,'scripted calls',trace['reason_edges'],'recursive edges',trace['tools'])
                    return
                reply=dict(type='result',id=msg.get('id'),ok=True)
                if op=='exec':
                    proc=await asyncio.create_subprocess_shell(msg['command'],stdout=-1,stderr=-2)
                    out,_=await proc.communicate()
                    reply.update(exit_code=proc.returncode,output=out.decode(),truncated=False,timed_out=False)
                    if proc.returncode: print('task stderr',out[-250:],file=sys.stderr)
                elif op=='read_file':
                    data=Path(msg['path']).read_bytes()
                    reply.update(content_b64=base64.b64encode(data).decode(),truncated=False,size=len(data))
                else:
                    raise AssertionError(msg)
                await ws.send(json.dumps(reply))
            raise AssertionError('no delivery')

asyncio.run(main())
