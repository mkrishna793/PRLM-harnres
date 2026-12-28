"""Read the stored work package through a fixed read-only tool before delivery."""
import json
from .controller import EngineeringSession, _WRITE
from .openproject import _payload


def verify_packages(events,call):
    try:
        return _verify(events,call)
    except (KeyError,TypeError,ValueError,IndexError,ConnectionError,AttributeError):
        return False


def _verify(events,call):
    targets={}
    comments=set()
    uploads={}
    for spec,response in events:
        tool=spec.get("tool","")
        if not _WRITE.search(tool):
            continue
        if response.get("status")=="FAIL" and not response.get("uncertain_execution"):
            continue
        data=_payload(response)
        if response.get("uncertain_execution") or data.get("warning"):return False
        request=spec["arguments"]["request"]
        if tool=="openproject_mcp_add_comment":
            ident=request["work_package_id"]
            if (type(ident)!=int or ident<=0 or type(data.get("activity_id"))!=int or
                    data["activity_id"]<=0 or data.get("success") is not True):return False
            comments.add((spec["server"],ident))
            continue
        if tool in ("nextcloud_mcp_upload_file","upload_file"):
            f=spec["_artifact"]
            path=request["path"].strip("/")
            if (not path or data["path"].strip("/")!=path or data["size"]!=f["size"]
                    or data.get("success") is not True):return False
            uploads[spec["server"],tool[:-11]+"get_file_info",path]=(request,f)
            continue
        if tool not in ("openproject_mcp_create_work_package","openproject_mcp_update_work_package"):
            return False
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
    for server,ident in comments-set(targets):
        current=_payload(call(dict(server=server,tool="openproject_mcp_get_work_package",
                     arguments={"request":{"work_package_id":ident}})))["work_package"]
        if current["id"]!=ident:return False
    for (server,tool,path),(request,f) in uploads.items():
        current=_payload(call(dict(server=server,tool=tool,arguments={"request":request})))["file"]
        if (current["path"].strip("/")!=path or current["size"]!=f["size"] or current["type"]!="file"
                or current.get("sha256",f["sha256"])!=f["sha256"]):return False
    return bool(targets or comments or uploads)


class DevinEngineeringSession(EngineeringSession):
    def _writes(self):
        with self.rt.db.tx() as db:
            def complete(raw):
                data=json.loads(raw)
                if data.get("blob"):
                    data=json.loads(self.rt.memory.read_blob(data["blob"]))
                return data
            return [(json.loads(spec),complete(result)) for spec,result in db.execute("""
              SELECT json_extract(task,'$.inputs.spec'),result FROM jobs
              WHERE status='DONE' AND json_extract(task,'$.inputs.op')='mcp' ORDER BY rowid""")]

    def _probe_packages(self):
        def query(spec):
            response=self.mcp(spec)
            self.gateway.record("readback",tool=spec["tool"],request=spec,result=response)
            return response
        return verify_packages(self._writes(),query)

    def _gate(self,frame):
        if self.mcp and self.deep_review:
            from .app_contract import source_gaps,missing_effects
            events=self._writes()
            missing=source_gaps(events,self.app_sources)
            if missing:
                return None,"Read the named services via mcp(spec={}) then server and tool. Missing "+str(missing)
            missing=missing_effects(events,self.app_effects)
            if missing:
                return None,"Reconcile required actions "+str(missing)+". Inspect state first. Never repeat an uncertain action."
            if "store" in self.app_effects:
                from .controller import _outputs
                files=(_outputs(frame) or {}).get("artifacts",[])
                if not any(s.get("_artifact") and s["_artifact"]["sha256"]==f["sha256"] and
                           s["_artifact"]["path"]==f["path"] for s,r in events if r.get("status")=="PASS" for f in files):
                    return None,"Uploaded version differs from final manifest. Reconcile before delivery."
        if self.mcp and (self.external or any(_WRITE.search(s.get("tool","")) for s,_ in self._writes())):
            self.readbacks["openproject"]=self._probe_packages
        return super()._gate(frame)
