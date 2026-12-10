import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import research

SCRIPT = Path(__file__).with_name("research.py")


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeServers(BaseHTTPRequestHandler):
    """Simula SearXNG (/search) y un LLM OpenAI-compatible (/v1/chat/completions) en localhost."""

    def log_message(self, *_):
        pass

    def _send(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/search") and "format=json" in self.path:
            self._send({"results": [
                {"title": "Uno", "url": "https://a.example/1", "content": "alpha"},
                {"title": "Dos", "url": "gopher://b.example/", "content": "bad"},
                {"title": "Tres", "url": "https://c.example/3", "content": "gamma"},
            ]})
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(length))
        assert req["messages"][0]["role"] == "system"
        content = json.dumps({"summary": "Resumen real.",
                              "findings": [{"text": "Hallazgo", "citations": [2]}]})
        self._send({"choices": [{"message": {"content": content}}]})


class TestHelpers(unittest.TestCase):
    def test_url_validation(self):
        self.assertTrue(research.is_valid_url("https://example.com/x"))
        self.assertTrue(research.is_valid_url("http://127.0.0.1:8888"))
        for bad in ["file:///etc/passwd", "gopher://x", "ftp://x", "https://", "not a url", "", None, 5]:
            self.assertFalse(research.is_valid_url(bad), bad)

    def test_select_sources_filters_dedupes_and_limits(self):
        picked = research.select_sources(research.MOCK_RESULTS, 10)
        urls = [p["url"] for p in picked]
        self.assertEqual(len(urls), 3)
        self.assertTrue(all(u.startswith("https://") for u in urls))
        self.assertEqual(len(research.select_sources(research.MOCK_RESULTS, 2)), 2)

    def test_parse_synthesis_drops_out_of_range_citations(self):
        raw = json.dumps({"summary": "s", "findings": [{"text": "t", "citations": [1, 7, "x", True]}]})
        self.assertEqual(research.parse_synthesis(raw, 2)["findings"][0]["citations"], [1])
        free = research.parse_synthesis("Texto [1] y [9]", 2)
        self.assertIn("[1]", free["findings"][0]["text"])
        self.assertNotIn("[9]", free["findings"][0]["text"])

    def test_loopback_ignores_http_proxy(self):
        server = HTTPServer(("127.0.0.1", 0), FakeServers)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with mock.patch.dict(os.environ, {"HTTP_PROXY": f"http://127.0.0.1:{_free_port()}", "NO_PROXY": ""}):
                results = research.search_searxng(f"http://127.0.0.1:{port}", "test", 5.0)
            self.assertEqual(len(results), 3)
        finally:
            server.shutdown()
            server.server_close()

    def test_prompt_marks_sources_as_untrusted(self):
        msgs = research.build_messages("q", [{"title": "t", "url": "https://x.y", "content": "c"}])
        self.assertIn("no confiables", msgs[0]["content"])
        self.assertIn('<fuente n="1">', msgs[1]["content"])


class TestCli(unittest.TestCase):
    def test_mock_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.md"
            proc = _run("--mock", "--query", "NixOS flakes", "--output", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = out.read_text(encoding="utf-8")
            self.assertIn("## Fuentes", text)
            self.assertIn("[1]", text)
            self.assertIn("## Resumen ejecutivo", text)
            self.assertNotIn("[99]", text)
            self.assertNotIn("file://", text)

    def test_unreachable_searxng_fails_cleanly(self):
        port = _free_port()
        with tempfile.TemporaryDirectory() as tmp:
            proc = _run("--query", "x", "--searxng-url", f"http://127.0.0.1:{port}",
                        "--timeout", "2", "--output", str(Path(tmp) / "r.md"))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("SearXNG no responde", proc.stderr)

    def test_rejects_disallowed_scheme(self):
        proc = _run("--query", "x", "--searxng-url", "file:///etc", "--output", "unused.md")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("solo http/https", proc.stderr)

    def test_live_flow_against_local_fake_servers(self):
        server = HTTPServer(("127.0.0.1", 0), FakeServers)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "r.md"
                proc = _run("--query", "prueba", "--searxng-url", f"http://127.0.0.1:{port}",
                            "--llm-url", f"http://127.0.0.1:{port}/v1", "--output", str(out))
                self.assertEqual(proc.returncode, 0, proc.stderr)
                text = out.read_text(encoding="utf-8")
                self.assertIn("Hallazgo [2]", text)
                self.assertIn("[2] Tres — <https://c.example/3>", text)
                self.assertNotIn("gopher://", text)
        finally:
            server.shutdown()
            server.server_close()

    def test_unreachable_llm_fails_cleanly(self):
        server = HTTPServer(("127.0.0.1", 0), FakeServers)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            proc = _run("--query", "x", "--searxng-url", f"http://127.0.0.1:{port}",
                        "--llm-url", f"http://127.0.0.1:{_free_port()}/v1", "--timeout", "2",
                        "--output", "unused.md")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("LLM no responde", proc.stderr)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
