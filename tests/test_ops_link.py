import copy
import unittest
from smater_ops.link import FrameLink, Resync


class FrameTests(unittest.TestCase):
    def frame(self):
        return dict(evidence=[dict(key="service",version="4",value={"voltage":400})],
                    frame=dict(op="reason",inputs={"question":"λ"*2400},
                               children=[{"id":"b","op":"tool","result":{"output":"a"*1000}}]))

    def test_ack_reuse_and_change(self):
        a,b = FrameLink("run"),FrameLink("run")
        orig = self.frame()
        p = a.encode(orig)
        self.assertEqual(p,a.encode(orig))
        decoded,ack=b.decode(p)
        self.assertEqual(decoded,orig)
        a.acknowledge(ack)
        q=copy.deepcopy(orig)
        q["frame"]["children"][0]["result"]={"status":"FAIL"}
        q["evidence"][0]["version"]="5"
        msg=a.encode(q)
        self.assertLess(len(str(msg)),len(str(q))/2)
        self.assertEqual(b.decode(msg)[0],q)
        self.assertEqual(orig["evidence"][0]["version"],"4")

    def test_missing_base_requires_resend_and_tamper_detected(self):
        a,b=FrameLink("run"),FrameLink("run")
        doc=self.frame()
        original=a.encode(doc)
        _,ack=b.decode(original)
        a.acknowledge(ack)
        b.reset()
        with self.assertRaises(Resync):
            b.decode(a.encode(doc))
        self.assertEqual(b.decode(a.encode(doc,full=True))[0],doc)
        original["digest"]="0"*64
        with self.assertRaises(Resync):
            b.decode(original)
        with self.assertRaises(Resync):
            a.acknowledge("0"*64)

    def test_scope_and_mutability(self):
        a=FrameLink("a")
        msg=a.encode(self.frame())
        with self.assertRaises(Resync):
            FrameLink("b").decode(msg)
        b=FrameLink("a")
        value,ack=b.decode(msg)
        a.acknowledge(ack)
        value["frame"]["inputs"]["question"]="corrupt"
        self.assertEqual(b.decode(a.encode(self.frame()))[0],self.frame())

    def test_unexpected_fields_cannot_disappear(self):
        with self.assertRaises(ValueError):
            FrameLink("run").encode(dict(self.frame(),extra="critical"))
