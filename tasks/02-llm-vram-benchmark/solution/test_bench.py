import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import bench

SCRIPT = Path(__file__).with_name("bench.py")


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60)


class FakeSSE(BaseHTTPRequestHandler):
    """Servidor OpenAI-compatible que emite 5 tokens por SSE con retardos conocidos."""
    with_usage = True

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["stream"] is True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        time.sleep(0.15)  # TTFT simulado
        for tok in ["Hola", " mundo", " de", " prueba", "."]:
            chunk = {"choices": [{"delta": {"content": tok}}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
            time.sleep(0.02)
        if self.with_usage:
            usage = {"choices": [], "usage": {"completion_tokens": 7}}
            self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


class TestMath(unittest.TestCase):
    def test_p95_and_avg(self):
        self.assertEqual(bench.p95([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]), 10)
        self.assertEqual(bench.p95([5]), 5)
        self.assertIsNone(bench.p95([]))
        self.assertEqual(bench.avg([1, 2, None, 3]), 2)

    def test_parse_nvidia_smi(self):
        self.assertEqual(bench.parse_nvidia_smi("1024\n2048\n"), 3072)
        self.assertIsNone(bench.parse_nvidia_smi("No devices were found\n"))

    def test_vram_monitor_without_gpu_is_null(self):
        with bench.VramMonitor(binary="definitely-not-nvidia-smi-xyz") as mon:
            pass
        self.assertIsNone(mon.peak)
        self.assertIsNone(mon.sample())


class TestCli(unittest.TestCase):
    def test_mock_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            j, m = Path(tmp) / "b.json", Path(tmp) / "b.md"
            proc = _run("--mock", "--runs", "3", "--model", "m", "--json-out", str(j), "--md-out", str(m))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(j.read_text(encoding="utf-8"))
            for key in ("timestamp", "model", "runs", "summary"):
                self.assertIn(key, data)
            self.assertEqual(len(data["runs"]), 3)
            for key in ("avg_tps", "avg_ttft_ms", "vram_peak_mb", "p95_tps", "p95_ttft_ms"):
                self.assertIn(key, data["summary"])
            for r in data["runs"]:
                for key in ("ttft_ms", "tokens_per_sec", "total_time_ms", "vram_peak_mb"):
                    self.assertIn(key, r)
            self.assertEqual(data["summary"]["avg_ttft_ms"], 135.0)
            md = m.read_text(encoding="utf-8")
            self.assertIn("| # | TTFT (ms) |", md)
            self.assertIn("## Resumen", md)

    def test_unreachable_server_fails_cleanly(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmp:
            proc = _run("--llm-url", f"http://127.0.0.1:{port}/v1", "--runs", "1", "--timeout", "2",
                        "--json-out", str(Path(tmp) / "b.json"), "--md-out", str(Path(tmp) / "b.md"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no responde", proc.stderr)

    def _live(self, with_usage: bool):
        FakeSSE.with_usage = with_usage
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSSE)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            return bench.stream_chat(f"http://127.0.0.1:{server.server_address[1]}/v1", "m", "hola", 16, 10)
        finally:
            server.shutdown()
            server.server_close()

    def test_streaming_metrics_against_local_sse_server(self):
        r = self._live(with_usage=True)
        self.assertGreaterEqual(r["ttft_ms"], 140)
        self.assertGreater(r["total_time_ms"], r["ttft_ms"])
        self.assertEqual(r["tokens"], 7)
        self.assertEqual(r["token_source"], "usage")
        self.assertGreater(r["tokens_per_sec"], 0)

    def test_streaming_without_usage_counts_chunks(self):
        r = self._live(with_usage=False)
        self.assertEqual(r["tokens"], 5)
        self.assertEqual(r["token_source"], "chunks")

    def test_loopback_ignores_http_proxy(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            bad_proxy_port = s.getsockname()[1]
        with mock.patch.dict(os.environ, {"HTTP_PROXY": f"http://127.0.0.1:{bad_proxy_port}", "NO_PROXY": ""}):
            r = self._live(with_usage=True)
        self.assertEqual(r["tokens"], 7)

    def test_invalid_cli_limits_fail_cleanly(self):
        self.assertEqual(_run("--mock", "--max-tokens", "0").returncode, 2)
        self.assertEqual(_run("--mock", "--timeout", "0").returncode, 2)


if __name__ == "__main__":
    unittest.main()
