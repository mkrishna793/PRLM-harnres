"""Bound repeated goal text in disposable packets only. Keep controller inputs immutable."""
import re

from smater_rplm.context import ContextBuilder
from smater_rplm.graph import _SIGNAL


def outline(question):
    # Whole clauses only. Never represent a prefix of a value as a complete limit.
    clauses = re.split(r"(?<=[.!?])\s+|\n+",question)
    keep={}
    size=0
    for priority in (0,1,2):
        for i,text in enumerate(clauses):
            rank=0 if _SIGNAL.search(text) or i in (0,len(clauses)-1) else (1 if re.search(r"\d",text) else 2)
            if rank!=priority or not text or text in keep or len(text.encode())+1+size>1000:
                continue
            keep[text]=i
            size+=len(text.encode())+1
    return "\n".join(sorted(keep,key=keep.get))


class GoalView(ContextBuilder):
    def build(self,*,frame,**kwargs):
        inputs=frame["inputs"]
        question=inputs.get("question","")
        if (not inputs.get("subtask") and not inputs.get("role") and frame["op"]=="reason"
                and len(frame["children"])>1 and len(question.encode())>1800):
            inputs=dict(inputs,question=outline(question),abridged=True,goal_characters=len(question),
                        retrieve="notebook(section=goal,offset=0) for exact pages")
            frame=dict(frame,inputs=inputs)
        return super().build(frame=frame,**kwargs)
