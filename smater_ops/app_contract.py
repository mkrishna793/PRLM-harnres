"""Derive explicit external obligations without treating project prose as permission."""
import re
from pathlib import PurePosixPath

_NEG = re.compile(r"\b(?:never|do not|don't|must not|cannot|without|avoid|no need to|not to)\b[^.!?;,\n]{0,55}$",re.I)
_EFFECTS = {
    "schedule": r"(?:log|schedule|open|create|raise|add|post)\s+(?:(?:an?|the|each|new|one|separate|per-site)\s+){0,4}(?:scheduling (?:items?|requests?)|(?:child )?work packages?|tickets?|subtasks?)\b",
    "journal": r"(?:record|log|post|add|enter)\b.{0,76}?\b(?:on|to|in)\s+(?:the |this |its )?(?:case|case tracker|ticket|issue|journal|work package)\b(?! study)|(?:add|post|leave)\s+(?:an? |the )?(?:case |ticket )?(?:comment|journal entry)\b",
    "close": r"(?:close|resolve|mark)\s+(?:the |this |each )?(?:case(?! stud)|ticket|issue|work package)\b(?! (?:log|register|report|list))",
    "store": r"(?:filed?|upload(?:ed)?|publish(?:ed)?|save[ds]?|deposit(?:ed)?|place[ds]?|submit)\b.{0,140}?\b(?:document (?:store|repository|library)|nextcloud|shared drive)\b",
}
_SOURCE = {
    'case':r"\b(?:case track(?:ing|er)|openproject|ticketing system|issue tracker|case management)\b",
    'wiki':r"\b(?:wiki|wiki[.]js|knowledge base)\b",
    'store':r"\b(?:document (?:store|repository|library)|nextcloud|shared drive)\b",
}
def requirements(text):
    text=' '.join(text.split())
    effects=set()
    for kind,pattern in _EFFECTS.items():
        for match in re.finditer(r"\b(?:"+pattern+r")",text,re.I):
            if not _NEG.search(text[:match.start()]) and not re.search(r"[;!?]",match.group()):
                effects.add(kind)
    sources={k for k,p in _SOURCE.items() if re.search(p,text,re.I)}
    if effects & {'close','journal'}:sources.add('case')
    if 'store' in effects:sources.add('store')
    return sources,effects

def family(server):
    s=str(server).lower()
    for k,names in [('wiki',('wiki','knowledge')),('case',('openproject','jira','ticket','case_tracker')),('store',('nextcloud','document_store','drive'))]:
        if any(n in s for n in names):return k
    return ''

def source_gaps(events,sources):
    seen=set()
    for spec,result in events:
        if result.get('status')!='PASS':continue
        tool=spec.get('tool','').lower()
        if not re.search(r'(?:^|_)(?:get|read|list|search|find|fetch|download|query)(?:_|$)',tool):continue
        if not (result.get('result') or result.get('result_id')):continue
        seen.add(family(spec.get('server')) or family(tool))
    return sorted(set(sources)-seen)

def attach_artifact(spec,files):
    """Bind a task-side upload to a checked manifest. No arbitrary file reads."""
    if not isinstance(spec,dict) or '_artifact' in spec:
        raise ValueError("Invalid task MCP specification")
    if 'artifact' not in spec:return spec
    s=dict(spec)
    path=s.pop("artifact")
    args=s.get('arguments')
    req=args.get('request') if isinstance(args,dict) else None
    if (s.get('tool') not in ('nextcloud_mcp_upload_file','upload_file') or (family(s.get('server'))!='store'
            and not (s.get('server')=='apps' and s.get('tool')=='nextcloud_mcp_upload_file'))
            or not isinstance(req,dict) or set(req)!={'path'} or not isinstance(req['path'],str)
            or '..' in PurePosixPath(req['path']).parts or not isinstance(path,str)
            or PurePosixPath(req['path']).name!=PurePosixPath(path).name):
        raise ValueError('Use nextcloud_mcp_upload_file with arguments.request.path and spec.artifact matching the checked filename')
    f=next((f for f in files if f.get('path')==path),None)
    if not f or not 0<f.get('size',0)<=8*1024**2:
        raise ValueError("Upload requires a checked output, up to 8 MiB")
    return dict(s,_artifact={k:f[k] for k in ('path','sha256','size')})

def missing_effects(events,expected):
    done=set()
    for spec,response in events:
        if response.get('status')!='PASS':continue
        tool=spec.get("tool","")
        if tool.endswith('_create_work_package'):done.add('schedule')
        if tool.endswith('_add_comment'):done.add('journal')
        if tool in ('upload_file','nextcloud_mcp_upload_file') and spec.get('_artifact'):done.add('store')
        if tool.endswith('_update_work_package'):
            from .openproject import _payload
            try:
                status=_payload(response)['work_package']['status']
            except (ValueError,ConnectionError,KeyError,TypeError):continue
            if isinstance(status,dict):status=status.get("name")
            if str(status).casefold() in ('closed','resolved','done','complete','completed'):done.add('close')
    return sorted(set(expected)-done)
