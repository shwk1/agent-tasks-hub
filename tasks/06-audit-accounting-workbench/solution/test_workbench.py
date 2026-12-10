import http.client
import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import workbench

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "workbench.py"


def _cli(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                          encoding="utf-8", timeout=120)


class TestCli(unittest.TestCase):
    def test_full_analysis_on_fixtures_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            outs = []
            for i in (1, 2):
                j = Path(tmp) / f"r{i}.json"
                proc = _cli("analyze", "--fixtures", "--json-out", str(j), "--md-out", str(Path(tmp) / "r.md"),
                            "--html-out", str(Path(tmp) / "r.html"))
                self.assertEqual(proc.returncode, 0, proc.stderr)
                outs.append(j.read_bytes())
            self.assertEqual(outs[0], outs[1])
            report = json.loads(outs[0])
            found = {f["id"] for f in report["findings"]}
            for fid in ("unbalanced:JE-0005", "gap:JE-0006", "weekend:JE-0008", "duplicate:JE-0007:JE-0009",
                        "threshold:JE-0010", "bank_pending:BNK-006", "book_pending:JE-0011"):
                self.assertIn(fid, found)
            self.assertTrue((Path(tmp) / "r.md").read_text(encoding="utf-8").startswith("# Papel de trabajo"))
            self.assertTrue((Path(tmp) / "r.html").read_text(encoding="utf-8").startswith("<!DOCTYPE html>"))

    def test_fail_on_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "awb.json"
            self.assertEqual(_cli("analyze", "--fixtures", "--json-out", str(out), "--fail-on", "HIGH").returncode, 3)
            bad_cfg = Path(tmp) / "cfg.json"
            bad_cfg.write_text("[1, 2]", encoding="utf-8")
            bad_cfg_res = _cli("analyze", "--fixtures", "--config", str(bad_cfg), "--json-out", str(out))
            self.assertEqual(bad_cfg_res.returncode, 1)
            self.assertIn("objeto JSON", bad_cfg_res.stderr)
        bad = _cli("analyze", "--journal", str(HERE / "no-existe.csv"))
        self.assertEqual(bad.returncode, 1)
        self.assertIn("error", bad.stderr)


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = workbench.make_server("127.0.0.1", 0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json"} if body is not None else {}
        h.update(headers or {})
        conn.request(method, path, body=json.dumps(body) if isinstance(body, dict) else body, headers=h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r, data

    def test_ui_served_with_csp_and_no_external_urls(self):
        r, html = self.req("GET", "/")
        self.assertEqual(r.status, 200)
        self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
        for name in ("index.html", "app.js", "style.css"):
            text = (HERE / "ui" / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"https?://(?!www\.w3\.org/2000/svg)", text), name)
        self.assertNotIn("innerHTML", (HERE / "ui" / "app.js").read_text(encoding="utf-8"))

    def test_analyze_and_export_roundtrip(self):
        r, data = self.req("GET", "/api/fixtures")
        fx = json.loads(data)
        r, data = self.req("POST", "/api/analyze", {"journal": fx["journal"], "bank": fx["bank"], "config": {}})
        self.assertEqual(r.status, 200)
        report = json.loads(data)
        self.assertEqual(report["reconciliation"]["matched_count"], 5)
        fid = report["findings"][0]["id"]
        r, data = self.req("POST", "/api/export", {"format": "html", "report": report,
                                                   "annotations": {fid: {"status": "exception", "note": "<script>x</script>"}}})
        self.assertEqual(r.status, 200)
        self.assertIn("attachment", r.getheader("Content-Disposition"))
        self.assertIn(b"&lt;script&gt;x&lt;/script&gt;", data)
        self.assertNotIn(b"<script>x", data)

    def test_rejects_foreign_host_non_json_and_bad_input(self):
        r, _ = self.req("GET", "/api/fixtures", headers={"Host": "evil.example:8765"})
        self.assertEqual(r.status, 403)
        r, _ = self.req("POST", "/api/analyze", body="journal=x", headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status, 415)
        r, data = self.req("POST", "/api/analyze", {"journal": "a,b\n1,2\n"})
        self.assertEqual(r.status, 400)
        self.assertIn("faltan columnas", json.loads(data)["error"])
        r, _ = self.req("GET", "/../engine.py")
        self.assertEqual(r.status, 404)

    def test_refuses_non_loopback_bind(self):
        with self.assertRaises(ValueError):
            workbench.make_server("0.0.0.0", 0)


if __name__ == "__main__":
    unittest.main()
