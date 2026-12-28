"""Wave 3 coverage tests: artifact checks, corpus indexing, kernel management, targets."""
import asyncio
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from openpyxl import Workbook
from PIL import Image

from smater_rplm import artifact_checks as checks
from smater_rplm.documents import extract as doc_extract
from smater_rplm.isolation import RemoteKernel, _max_timeout, _prepare
from smater_rplm._isolate_worker import run as worker_run
from smater_rplm.kernel import Kernel
from smater_rplm.ple_transport import ProtocolError
from smater_rplm.targets import WorkProducts
from smater_rplm.workbench import extract as wb_extract


def _make_zip(items):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in items:
            z.writestr(name, data)
    return buf.getvalue()


def _make_png():
    buf = io.BytesIO()
    Image.new("RGB", (8, 6), (20, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _make_pptx(slide_text="Valve Sizing Summary"):
    content_types = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        b'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        b'<Default Extension="xml" ContentType="application/xml"/>'
        b'<Override PartName="/ppt/presentation.xml" '
        b'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        b'<Override PartName="/ppt/slides/slide1.xml" '
        b'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        b'</Types>'
    )
    rels = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b'<Relationship Id="rId1" '
        b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        b'Target="ppt/presentation.xml"/>'
        b'</Relationships>'
    )
    pres = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )
    slide = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        f'<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{slide_text}</a:t></a:r></a:p>'
        f'</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
    ).encode("utf-8")
    return _make_zip([
        ("[Content_Types].xml", content_types),
        ("_rels/.rels", rels),
        ("ppt/presentation.xml", pres),
        ("ppt/slides/slide1.xml", slide),
    ])


def _make_xlsm():
    wb = Workbook()
    wb.active["A1"] = "Pressure"
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _make_binary_stl(tri_count=1):
    header = b"binary stl test".ljust(80, b"\x00")
    count = struct.pack("<I", tri_count)
    tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
    return header + count + tri * tri_count


def _make_step():
    return (
        b"ISO-10303-21;\n"
        b"HEADER;\n"
        b"FILE_DESCRIPTION(('Pump Housing'),'2;1');\n"
        b"FILE_NAME('housing.step','2026-01-01',('eng'),('org'),'','','');\n"
        b"FILE_SCHEMA(('AP203'));\n"
        b"ENDSEC;\n"
        b"DATA;\n"
        b"#1 = CARTESIAN_POINT('origin',(0.0,0.0,0.0));\n"
        b"#2 = DIRECTION('z',(0.0,0.0,1.0));\n"
        b"ENDSEC;\n"
        b"END-ISO-10303-21;\n"
    )


class _LocalTask:
    async def exec(self, command, timeout_sec):
        if command.startswith("python3 "):
            command = sys.executable + " " + command[len("python3 "):]
        r = subprocess.run(["/bin/sh", "-c", command], text=True,
                           capture_output=True, timeout=timeout_sec)
        return dict(exit_code=r.returncode, truncated=False, timed_out=False,
                    output=r.stdout + r.stderr)


class Wave3ArtifactChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "filesystem").mkdir()
        stub = checks._REMOTE.replace("BASE = ''", f"BASE = {str(self.root)!r}")
        p = patch.object(checks, "_REMOTE", stub)
        p.start()
        self.addCleanup(p.stop)

    def record(self, name, data):
        path = "/filesystem/" + name
        (self.root / path[1:]).write_bytes(data)
        return dict(path=path, size=len(data), sha256=sha256(data).hexdigest())

    async def test_new_valid_formats(self):
        nb = json.dumps({"cells": [{"cell_type": "code", "source": ["x = 1"]}]}).encode()
        files = [
            ("plot.png", _make_png()),
            ("diag.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>'),
            ("cfg.xml", b"<config><item>1</item></config>"),
            ("params.yaml", b"pressure: 101.325\nunit: kPa\n"),
            ("part.step", _make_step()),
            ("mesh_ascii.stl", b"solid box\n  facet normal 0 0 1\n  endfacet\nendsolid box\n"),
            ("mesh_bin.stl", _make_binary_stl(2)),
            ("shape.obj", b"# cube\nv 0 0 0\nv 1 0 0\nf 1 2 1\n"),
            ("analysis.ipynb", nb),
            ("deck.pptx", _make_pptx()),
            ("calc.xlsm", _make_xlsm()),
            ("run.py", b"x = 2 + 2\n"),
            ("build.sh", b"#!/bin/sh\necho ok\n"),
            ("amp.sp", b"* SPICE deck\nR1 1 0 1k\n.end\n"),
            ("report.tex", b"\\section{Results}\nOK\n"),
        ]
        receipts = await checks.check_files(_LocalTask(), [self.record(n, d) for n, d in files])
        self.assertEqual(len(receipts), len(files))
        self.assertTrue(all(r["status"] == "PASS" for r in receipts))

    async def test_reject_corrupt_malicious_and_executables(self):
        bad_cases = [
            ("bad.png", b"not a png"),
            ("xxe.xml", b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><r>&xxe;</r>'),
            ("bad.svg", b"<not_svg/>"),
            ("bad.yaml", b"a: [unclosed"),
            ("bad.step", b"NOT STEP"),
            ("bad.stl", b"random junk"),
            ("bad.obj", b"no directives here"),
            ("bad.ipynb", b'{"not_cells": []}'),
            ("bad.pptx", _make_zip([("ppt/presentation.xml", b"<presentation/>")])),
            ("bad.sh", b"echo\x00evil"),
            ("bad.exe", b"MZ\x90\x00"),
            ("bad.bin", b"\x00\x01\x02"),
            ("bad.so", b"\x7fELF"),
        ]
        for name, data in bad_cases:
            with self.subTest(name=name), self.assertRaises(ProtocolError):
                await checks.check_files(_LocalTask(), [self.record(name, data)])


class Wave3DocumentsAndWorkbench(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_new_corpus_formats(self):
        files = {
            "script.py": "def gain():\n    return 42\n",
            "params.yaml": "temp: 300\n",
            "net.sp": "* amp\nR1 1 0 10k\n",
        }
        for name, text in files.items():
            p = self.root / name
            p.write_text(text)
            rows = doc_extract(p)
            self.assertTrue(rows)
            self.assertTrue(any(text.splitlines()[0] in r["text"] for r in rows))

        nb_path = self.root / "nb.ipynb"
        nb_path.write_text(json.dumps({
            "cells": [
                {"cell_type": "markdown", "source": ["# Heading\n", "Details"]},
                {"cell_type": "code", "source": "ans = 7"},
            ]
        }))
        nb_rows = doc_extract(nb_path)
        self.assertEqual(len(nb_rows), 2)
        self.assertIn("cell 1 (markdown)", nb_rows[0]["anchor"])
        self.assertIn("ans = 7", nb_rows[1]["text"])

        pptx_path = self.root / "deck.pptx"
        pptx_path.write_bytes(_make_pptx("Pump Curve Analysis"))
        pptx_rows = doc_extract(pptx_path)
        self.assertTrue(any("Pump Curve Analysis" in r["text"] for r in pptx_rows))

        step_path = self.root / "housing.step"
        step_path.write_bytes(_make_step())
        step_rows = wb_extract(step_path)
        self.assertEqual(step_rows[0]["anchor"], "step-header")
        self.assertEqual(step_rows[0]["entities"], 2)
        self.assertIn("Pump Housing", step_rows[0]["text"])

    def test_reject_unsupported_and_bad_ipynb(self):
        for bad in ("a.exe", "b.bin"):
            p = self.root / bad
            p.write_bytes(b"binary")
            with self.assertRaises(ValueError):
                doc_extract(p)
        bad_nb = self.root / "bad.ipynb"
        bad_nb.write_text("{not json")
        with self.assertRaises(ValueError):
            doc_extract(bad_nb)


class Wave3KernelManagement(unittest.TestCase):
    def test_local_kernel_health_and_dead_worker_recovery(self):
        with Kernel() as k:
            h0 = k.health()
            self.assertFalse(h0["alive"])
            self.assertFalse(h0["closed"])
            self.assertEqual(h0["cells"], 0)

            res = k.execute("2 + 3")
            self.assertEqual(res["status"], "ok")
            h1 = k.health()
            self.assertTrue(h1["alive"])
            self.assertIsInstance(h1["pid"], int)
            self.assertEqual((h1["cells"], h1["ok"]), (1, 1))

            # Simulate an unexpected dead worker before next _exchange call.
            k._process.kill()
            k._process.wait()
            recovered = k.execute("6 * 7")
            self.assertEqual(recovered["status"], "ok")
            self.assertEqual(recovered["result"], "42")
            h2 = k.health()
            self.assertGreaterEqual(h2["restarts"], 1)
            self.assertEqual(h2["ok"], 2)

    def test_remote_timeout_env_and_worker_prefixes(self):
        class Dummy:
            limits = {"exec_timeout_sec": 600}

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SMATER_MAX_CELL_TIMEOUT", None)
            self.assertEqual(_max_timeout(), 120)
            with self.assertRaises(ValueError):
                _prepare({"code": "pass", "timeout": 121}, (), Dummy())

        with patch.dict(os.environ, {"SMATER_MAX_CELL_TIMEOUT": "240"}):
            self.assertEqual(_max_timeout(), 240)
            req, _ = _prepare({"code": "pass", "timeout": 200}, (), Dummy())
            self.assertEqual(req["timeout"], 200)
            with self.assertRaises(ValueError):
                _prepare({"code": "pass", "timeout": 241}, (), Dummy())

        with tempfile.TemporaryDirectory() as scratch:
            fail_tests = worker_run(
                dict(code="x = 1", tests="assert x == 2", timeout=5, artifacts=[]),
                scratch,
            )
            self.assertEqual(fail_tests["tests"], "FAIL")
            self.assertTrue(fail_tests["output"].startswith("[TESTS FAILED]"))

            timed = worker_run(
                dict(code="import time; time.sleep(5)", tests="", timeout=1, artifacts=[]),
                scratch,
            )
            self.assertTrue(timed["timed_out"])
            self.assertIn("[TIMEOUT after 1s", timed["output"])

    def test_remote_kernel_stats(self):
        async def run():
            class MockClient:
                limits = {"exec_timeout_sec": 60}

                async def exec(self, command, timeout_sec):
                    env = {"PATH": os.environ["PATH"], "HOME": "/tmp"}
                    p = await asyncio.create_subprocess_exec(
                        "/bin/bash", "-c", command, env=env,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                    )
                    out, _ = await asyncio.wait_for(p.communicate(), timeout_sec)
                    return dict(output=out.decode(), timed_out=False,
                                exit_code=p.returncode, truncated=False)

            rk = RemoteKernel(MockClient(), asyncio.get_running_loop())
            self.assertEqual(rk.stats()["cells"], 0)
            r1 = await asyncio.to_thread(rk, {"code": "x = 1", "tests": "assert x == 1"})
            r2 = await asyncio.to_thread(rk, {"code": "x = 1", "tests": "assert x == 2"})
            self.assertEqual((r1["status"], r2["status"]), ("PASS", "FAIL"))
            self.assertEqual(
                rk.stats(),
                {"cells": 2, "passes": 1, "failures": 1, "timeouts": 0, "reviews": 0},
            )

        asyncio.run(run())


class Wave3Targets(unittest.TestCase):
    def test_app_starter_file_matching_and_negative_checks(self):
        starter = "/app/solution.py"
        wp = WorkProducts("Please edit /app/solution.py and submit it.", [starter], [])
        self.assertIn(starter, wp.writable)

        wp_rel = WorkProducts("Update `app/solve.py` before finishing.", ["/app/solve.py"], [])
        self.assertIn("/app/solve.py", wp_rel.writable)

        # Negative security checks still enforced.
        wp_neg = WorkProducts("Read /app/admin/secret.py", ["/app/admin/secret.py"], [])
        self.assertEqual(wp_neg.writable, set())
        with self.assertRaises(ValueError):
            wp_neg.allow(["/app/admin/secret.py"])
        with self.assertRaises(ValueError):
            wp_neg.allow(["/app/../etc/passwd"])
