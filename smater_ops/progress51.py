"""Compact guidance from completed sibling batches, without re-running a tool."""
import json
import hashlib

def signals(db, job):
    groups=db.execute("""SELECT json_extract(payload,'$.children') FROM events
        WHERE kind='job.join' AND json_extract(payload,'$.parent')=? ORDER BY seq DESC LIMIT 3""",(job,)).fetchall()
    if len(groups)<2:return {}
    previous=None
    stalled=0
    causes=set()
    for row in reversed(groups):
        ids=json.loads(row[0])
        if not ids or len(ids)>32:return {}
        records=list(db.execute("""SELECT json_extract(task,'$.inputs.op'),result
          FROM jobs WHERE id IN (SELECT value FROM json_each(?)) AND status='DONE'""",(row[0],)))
        if len(records)!=len(ids):return {}
        stamps=set()
        fails=0
        changed=False
        for op,payload in records:
            data=json.loads(payload or '{}')
            if not isinstance(data,dict):return {}
            if data.get('artifacts') or op in ('work','bind','bounds','memo','compute','mcp'):
                changed=True
            if data.get("status") in ("FAIL","NEEDS_REPAIR","ERROR"):
                fails+=1
                if data.get('timed_out'):causes.add('timeout')
                elif 'allocat' in str(data.get('output','')).lower():causes.add('memory')
                else:causes.add('rejected')
            useful={k:v for k,v in data.items() if k not in
                    ('job','time','elapsed','elapsed_ms','duration','cell_digest','code_sha256','tests_sha256')}
            stamps.add(hashlib.sha256(json.dumps([op,useful],sort_keys=True).encode()).digest())
        stale=not changed and (fails==len(records) or stamps==previous)
        stalled=stalled+1 if stale else 0
        previous=stamps
    if stalled<2:return {}
    return dict(stalled_batches=stalled,signals=sorted(causes) or ['duplicate output'],
        next='Stop repeating the batch. Save a risk memo. Reduce data to one region or use a different source and test a competing explanation.')
