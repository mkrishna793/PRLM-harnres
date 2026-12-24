"""Trusted Harbor bootstrap only. No model call, task answer or verifier."""
from pathlib import Path
from harbor.agents.base import BaseAgent


class HealthAgent(BaseAgent):
    @staticmethod
    def name():
        return "smater-health"

    def version(self):
        return "1"

    def __init__(self,*args,marker,**kwargs):
        self.marker=Path(marker)
        super().__init__(*args,**kwargs)

    async def setup(self,environment):
        pass

    async def run(self,instruction,environment,context):
        # Harbor starts services and runs the declared healthcheck before the agent.
        result=await environment.exec("true",timeout_sec=30)
        if result.return_code!=0:
            raise RuntimeError("task container is not usable")
        self.marker.write_text("ok")
