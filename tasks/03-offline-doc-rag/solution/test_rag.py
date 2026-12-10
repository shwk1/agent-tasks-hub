import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import rag

SCRIPT = Path(__file__).with_name("rag.py")


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)


def make_corpus(root: Path) -> None:
    (root / "nixos").mkdir(parents=True)
    filler = [f"línea de relleno número {i}" for i in range(1, 61)]
    fw = filler[:45] + [
        "## Firewall",
        "Para configurar el firewall usa networking.firewall.enable = true;",
        "y abre puertos con networking.firewall.allowedTCPPorts = [ 22 ];",
    ] + filler[45:]
    (root / "nixos" / "firewall.md").write_text("\n".join(fw) + "\n", encoding="utf-8")
    (root / "notes.txt").write_bytes(b"Linea uno\r\nEl servidor ssh escucha en el puerto 22\r\nfin\r\n")
    (root / "main.rs").write_text('fn main() {\n    println!("hola tokio");\n}\n', encoding="utf-8")
    (root / "ignored.json").write_text('{"firewall": "no indexar extensiones ajenas"}', encoding="utf-8")
    (root / "binary.txt").write_bytes(b"firewall\x00\x01\x02")
    for excluded in (".git", "node_modules", "__pycache__", "target"):
        (root / excluded).mkdir()
        (root / excluded / "leak.md").write_text("firewall secreto excluido\n", encoding="utf-8")


class TestChunking(unittest.TestCase):
    def test_overlap_and_coverage(self):
        lines = [f"l{i}" for i in range(1, 101)]
        chunks = rag.chunk_lines(lines, 40, 10)
        self.assertEqual([(s, e) for s, e, _ in chunks], [(1, 40), (31, 70), (61, 100)])
        for s, e, text in chunks:
            self.assertEqual(text, "\n".join(lines[s - 1:e]))

    def test_fts_query_is_sanitized(self):
        q = rag.to_fts_query('¿Cómo se configura el "firewall" OR NEAR(x)?')
        self.assertIn('"firewall"*', q)
        self.assertNotIn("cómo", q)
        with self.assertRaises(rag.RagError):
            rag.to_fts_query("¿?")


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.docs = base / "docs"
        make_corpus(cls.docs)
        cls.db = base / "index.sqlite"
        proc = _run("index", "--source", str(cls.docs), "--db", str(cls.db))
        assert proc.returncode == 0, proc.stderr

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def query(self, question, fmt="json", *extra):
        proc = _run("query", "--db", str(self.db), "--question", question, "--top-k", "5", "--format", fmt, *extra)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def test_citations_match_original_lines(self):
        data = json.loads(self.query("¿Cómo se configura el firewall?").stdout)
        self.assertTrue(data["results"])
        top = data["results"][0]
        self.assertEqual(top["file_path"], "nixos/firewall.md")
        original = (Path(data["source_root"]) / top["file_path"]).read_text(encoding="utf-8").split("\n")
        self.assertEqual(top["snippet"], "\n".join(original[top["start_line"] - 1:top["end_line"]]))
        self.assertIn("networking.firewall.enable", top["snippet"])
        for r in data["results"]:
            for key in ("file_path", "start_line", "end_line", "score", "snippet"):
                self.assertIn(key, r)

    def test_crlf_file_line_numbers(self):
        data = json.loads(self.query("servidor ssh puerto").stdout)
        r = next(r for r in data["results"] if r["file_path"] == "notes.txt")
        self.assertEqual((r["start_line"], r["end_line"]), (1, 3))
        self.assertEqual(r["snippet"].split("\n")[1], "El servidor ssh escucha en el puerto 22")

    def test_excluded_dirs_binary_and_other_extensions_ignored(self):
        data = json.loads(self.query("firewall secreto excluido indexar").stdout)
        paths = {r["file_path"] for r in data["results"]}
        for bad in (".git", "node_modules", "__pycache__", "target", "binary.txt", "ignored.json"):
            self.assertFalse(any(p.startswith(bad) for p in paths), (bad, paths))

    def test_overlapping_chunks_not_repeated(self):
        data = json.loads(self.query("relleno número firewall").stdout)
        fw = [r for r in data["results"] if r["file_path"] == "nixos/firewall.md"]
        for a in fw:
            for b in fw:
                if a is not b:
                    self.assertTrue(a["end_line"] < b["start_line"] or b["end_line"] < a["start_line"])

    def test_markdown_format(self):
        out = self.query("tokio", "markdown").stdout
        self.assertIn("[main.rs:L1-L3]", out)
        self.assertIn("```", out)

    def test_missing_db_fails(self):
        proc = _run("query", "--db", str(Path(self.tmp.name) / "nope.sqlite"), "--question", "x y")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("ejecuta primero", proc.stderr)

    def test_llm_synthesis_with_local_fake_server(self):
        seen = {}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen["prompt"] = body["messages"][1]["content"]
                out = json.dumps({"choices": [{"message": {"content": "Usa networking.firewall [nixos/firewall.md:L31-L60]"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            data = json.loads(self.query("firewall", "json", "--llm-url",
                                         f"http://127.0.0.1:{srv.server_address[1]}/v1").stdout)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertIn("[nixos/firewall.md:L", seen["prompt"])
        self.assertIn("networking.firewall", data["answer"])

    def test_llm_unreachable_degrades_to_retrieval(self):
        proc = self.query("firewall", "json", "--llm-url", "http://127.0.0.1:9/v1", "--timeout", "2")
        data = json.loads(proc.stdout)
        self.assertIsNone(data["answer"])
        self.assertTrue(data["results"])
        self.assertIn("aviso", proc.stderr)

    def test_incomplete_db_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_db = Path(tmp) / "empty.sqlite"
            conn = sqlite3.connect(str(bad_db))
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.commit()
            conn.close()
            proc = _run("query", "--db", str(bad_db), "--question", "firewall")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("source_root", proc.stderr)

    def test_loopback_llm_ignores_http_proxy(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                out = json.dumps({"choices": [{"message": {"content": "ok [main.rs:L1-L3]"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            bad_proxy_port = s.getsockname()[1]
        try:
            with mock.patch.dict(os.environ, {"HTTP_PROXY": f"http://127.0.0.1:{bad_proxy_port}", "NO_PROXY": ""}):
                ans = rag.ask_llm(
                    f"http://127.0.0.1:{srv.server_address[1]}/v1",
                    "m",
                    "tokio",
                    [{"file_path": "main.rs", "start_line": 1, "end_line": 3, "snippet": "fn main() {}"}],
                    5.0,
                )
            self.assertIn("main.rs:L1-L3", ans)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
