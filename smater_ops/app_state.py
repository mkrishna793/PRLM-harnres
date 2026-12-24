"""Read the stored work package through a fixed read-only tool before delivery."""
import json
from .controller import EngineeringSession, _WRITE
from .openproject import _payload


def verify_packages(events,call):
    targets={}
    for spec,response in events:
        tool=spec.get("tool","")
        if not _WRITE.search(tool):
            continue
        if tool not in ("openproject_mcp_create_work_package","openproject_mcp_update_work_package"):
            return False
        if response.get("status")=="FAIL" and not response.get("uncertain_execution"):
            continue
        data=_payload(response)
        wp=data["work_package"]
        ident=wp["id"]
        if type(ident)!=int or ident<=0 or not wp["subject"] or not wp["project_id"] or data.get("warning"):
            return False
        request=spec["arguments"]["request"]
        if request.get("work_package_id",ident)!=ident:
            return False
        for field in ("subject","project_id","description","start_date","due_date","done_ratio"):
            if field in request and request[field] is not None and request[field]!=wp.get(field):
                return False
        targets[spec["server"],ident]=wp
    for (server,ident),expected in targets.items():
        current=_payload(call(dict(server=server,tool="openproject_mcp_get_work_package",
                     arguments={"request":{"work_package_id":ident}})))["work_package"]
        if any(current.get(k)!=expected.get(k) for k in ("id","project_id","subject","description",
                "status","priority","type","assignee","start_date","due_date","done_ratio")):
            return False
    return bool(targets)


class DevinEngineeringSession(EngineeringSession):
    def _writes(self):
        with self.rt.db.tx() as db:
            return [(json.loads(spec),json.loads(result)) for spec,result in db.execute("""
              SELECT json_extract(task,'$.inputs.spec'),result FROM jobs
              WHERE status='DONE' AND json_extract(task,'$.inputs.op')='mcp' ORDER BY rowid""")]

    def _probe_packages(self):
        def query(spec):
            response=self.mcp(spec)
            self.gateway.record("readback",tool=spec["tool"],request=spec,result=response)
            return response
        return verify_packages(self._writes(),query)

    def _gate(self,frame):
        if self.mcp and (self.external or any(_WRITE.search(s.get("tool","")) for s,_ in self._writes())):
            self.readbacks["openproject"]=self._probe_packages
        return super()._gate(frame)
