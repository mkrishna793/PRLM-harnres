"""Offline illustration. Synthetic DC resistive heater with two operating cases."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from smater_rplm import sdk


def study(folder):
    s=sdk.install()
    source=folder/'fixture.txt'
    source.write_text('1.1 Supply\nMaximum terminal voltage is 26 V.\n'
                      '1.2 Operating point\nMinimum terminal voltage is 22 V.\n'
                      '1.3 Heating\nMinimum useful heating power is 42 W.\n'
                      '1.4 Wiring\nMaximum continuous current is 3 A.\n'
                      '1.5 Options\nAvailable resistances are 8 ohm, 10 ohm and 12 ohm.\n'
                      '1.6 Model\nIdeal resistive heat equals squared terminal voltage divided by resistance.\n')
    root=s.studio.Language()
    child=root.child()
    child.object('Heater',dict(v='V',r='ohm'),dict(supply=['dc','ac']))
    child.operation('amps','Heater','A','v/r',[[dict(v=10,r=5),2],[dict(v=6,r=2),3]],
                    requires={'supply':'dc'},scope='ideal resistor')
    child.operation('heat','Heater','W','v*v/r',[[dict(v=10,r=5),20],[dict(v=6,r=2),18]],
                    requires={'supply':'dc'},scope='lossless transfer')
    child.generator('options','Heater',{'r':[[r,'ohm'] for r in (8,10,12)]},['amps','heat'])
    root.accept(child.offer('options'))
    cases={'minimum':dict(v=[22,'V']),'maximum':dict(v=[26,'V'])}
    context=dict(supply='dc')
    def reference(x,case):
        amperes=x['v'][0]/x['r'][0]
        return dict(amps=f"{amperes} A",heat=f"{amperes**2*x['r'][0]} W")
    results=root.explore('options',cases,context,dict(amps=['<=',3,'A'],heat=['>=',42,'W']),
                         dict(heat=['min','W']),reference=reference)
    if not results['verified'] or results['feasible']!=1:raise ValueError(results)
    design=results['frontier'][0]['design']
    g=s.closure.Graph(folder/'history.db','synthetic')
    try:
        digest=hashlib.sha256(source.read_bytes()).hexdigest()
        g.add('spec','source',dict(sha256=digest),[])
        records={}
        for case,values in cases.items():
            run=g.calculate(case,root,dict(name='options',inputs={**values,**design},context=context,
                                           case=case),parents=['spec'])
            if run['digest']!=g.replay(case)['digest']:raise ValueError('replay mismatch')
            records[case]=run['values']
        ledger=s.trace.Ledger()
        lines=source.read_text().splitlines()
        for i,(key,value) in enumerate([('high','26 V'),('low','22 V'),('minimum','42 W'),
                                        ('limit','3 A'),('selected',str(design['r'][0])+' ohm')]):
            ledger.add(key,source,'1.'+str(i+1),value,role=key,scope='heater',quote=lines[2*i+1])
        ref=reference({**cases['maximum'],**design},'maximum')
        ledger.derive('peak',str(records['maximum']['heat'][0])+' W',inputs=['high','selected'],
                      role='Peak',scope='heater',authority=source.name,clause='1.6',
                      method='Resistive heating',check=ref['heat'],formula='[high]*[high]/[selected]')
        proof={'peak':dict(path=str(source),digest=digest,quote=lines[11])}
        spec=dict(register='Register.xlsx',sheet='Limits',report='Basis.md',methods=proof,strict=True,
                  required=['high','low','minimum','limit','selected','peak'],
                  extra={'Cases.json':json.dumps(records,sort_keys=True).encode()})
        archive=folder/'submission.zip'
        s.closure.publish(ledger,archive,**spec)
        audit=s.closure.audit(ledger,archive,**spec)
        if not audit['ready']:raise ValueError(audit)
        g.add('archive','artifact',dict(digest=audit['sha256']),list(cases))
        return dict(design=design,cases=records,ready=audit['ready'],sha256=audit['sha256'],
                    graph_nodes=len(g.explain('archive')['path']))
    finally:
        g.close()


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(study(Path(tmp)),indent=2))
