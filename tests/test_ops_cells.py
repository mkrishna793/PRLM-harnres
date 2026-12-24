import copy
import hashlib
import unittest

from smater_ops.cells import expand_cell, prefix_offer


class CellReuse(unittest.TestCase):
    job = "job_a-1"
    header = "import io\r\n\r\ndef π(x):\r\n    return x\r\n"
    src = header + "assert π(2)==2"

    def ref(self, text, lines):
        return dict(job=self.job, lines=lines, sha256=hashlib.sha256(text.encode()).hexdigest())

    def test_exact_roundtrip_no_state_or_artifact_carryover(self):
        offer = prefix_offer(self.job, self.src)
        self.assertEqual(offer, self.ref(self.header, 4))
        spec = dict(prefix=offer, code="x = π(3)", tests="assert x == 3",
                    artifacts=["/filesystem/output/a"], timeout=5)
        original = copy.deepcopy(spec)
        sources = {self.job: self.src}
        expanded = expand_cell(spec, sources)
        self.assertEqual(expanded["code"], self.header + spec["code"])
        self.assertNotIn("prefix", expanded)
        self.assertEqual(expanded["tests"], spec["tests"])
        expanded["artifacts"].append("new")
        self.assertEqual(spec, original)
        self.assertEqual(sources, {self.job: self.src})

    def test_explicit_subset_and_plain_cell(self):
        spec = {"code": "print(io)"}
        self.assertEqual(expand_cell(spec, {}), spec)
        spec["prefix"] = self.ref("import io\r\n", 1)
        self.assertEqual(expand_cell(spec, {self.job:self.src}),
                         {"code": "import io\r\nprint(io)"})

    def test_scope_source_mutation_and_path_traversal(self):
        offer = prefix_offer(self.job, self.src)
        for sources in [{}, {self.job:self.src.replace("π", "f")}, {self.job:{"code":self.src}}]:
            with self.assertRaises(ValueError):
                expand_cell({"prefix":offer,"code":"pass"}, sources)
        for job in ("../job", "x\\y", "", "/tmp/elsewhere", "x:y", "a"*129):
            with self.assertRaises(ValueError):
                expand_cell({"prefix":dict(offer,job=job),"code":"pass"}, {job:self.src})

    def test_invalid_specs(self):
        offer = prefix_offer(self.job, self.src)
        for ref in [None, {}, dict(offer, sha256="x"), dict(offer, extra=True),
                    dict(offer, lines=True), dict(offer,lines=0), dict(offer, lines=99999),
                    self.ref(self.header.split("    ")[0], 3)]:
            with self.assertRaises(ValueError):
                expand_cell({"prefix":ref, "code":"pass"}, {self.job:self.src})
        for suffix in [None, " ", "大"*32000]:
            with self.assertRaises(ValueError):
                expand_cell({"prefix":offer, "code":suffix}, {self.job:self.src})

    def test_refuse_active_header_even_with_correct_digest(self):
        for code in ["import os; os.abort()\n", "print('side effect')\n",
                     "x=read_file()\n", "def f(x=get()): pass\n", "class C: pass\n",
                     "def f(x: run()): pass\n", "@decorate\ndef f(): pass\n"]:
            self.assertIsNone(prefix_offer(self.job, code))
            with self.assertRaises(ValueError):
                expand_cell({"prefix":self.ref(code,code.count("\n")), "code":"pass"},
                            {self.job:code})

    def test_multiline_bodies_and_no_final_newline(self):
        source = "import os\nA = 2\ndef scale(x: int, n=2):\n    return x*n"
        offer = prefix_offer(self.job,source)
        self.assertEqual(offer,self.ref(source,4))
        self.assertEqual(expand_cell({"prefix":offer, "code":"a=scale(3)"}, {self.job:source})["code"],
                         source+"\na=scale(3)")

    def test_offer_stops_before_mixed_statement(self):
        self.assertIsNone(prefix_offer(self.job, "import os;" + chr(92) + "\nprint(1)"))
        self.assertEqual(prefix_offer(self.job, "import csv\nimport re; print(1)\n"),
                         self.ref("import csv\n",1))
        self.assertIsNone(prefix_offer(self.job, "x=\n"))
        self.assertIsNone(prefix_offer(self.job, "import a\n"+"#x"*45000))
