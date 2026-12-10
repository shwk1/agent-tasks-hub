#!/usr/bin/env python3
"""Benchmark de un servidor LLM OpenAI-compatible: TTFT, tok/s, latencia total y VRAM pico.

Solo librería estándar. `--mock` genera resultados deterministas sin red ni GPU.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import ipaddress
import json
import math
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_PROMPT = "Explica en un párrafo qué es la caché KV en un transformer."


class BenchError(Exception):
    pass


# ---------------------------------------------------------------- VRAM


def parse_nvidia_smi(output: str) -> int | None:
    """Suma la memoria usada (MiB) de todas las GPUs de una salida csv,noheader,nounits."""
    values = []
    for line in output.splitlines():
        line = line.strip()
        if line:
            try:
                values.append(int(float(line)))
            except ValueError:
                continue
    return sum(values) if values else None


class VramMonitor:
    """Muestrea nvidia-smi en segundo plano y guarda el pico; None si no hay GPU."""

    def __init__(self, binary: str = "nvidia-smi", interval: float = 0.2):
        self.path = shutil.which(binary)
        self.interval = interval
        self.peak: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def sample(self) -> int | None:
        if not self.path:
            return None
        try:
            proc = subprocess.run(
                [self.path, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return parse_nvidia_smi(proc.stdout) if proc.returncode == 0 else None

    def _loop(self) -> None:
        while not self._stop.is_set():
            v = self.sample()
            if v is not None:
                self.peak = v if self.peak is None else max(self.peak, v)
            self._stop.wait(self.interval)

    def __enter__(self) -> "VramMonitor":
        if self.path:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=6)


# ---------------------------------------------------------------- corrida real


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    h = host.strip().lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


class _LoopbackDirectProxyHandler(urllib.request.ProxyHandler):
    # Evita enviar llamadas a llama-server/Ollama local (127.0.0.1/localhost) a HTTP_PROXY.
    def proxy_open(self, req, proxy, type):
        if _is_loopback_host(urllib.parse.urlsplit(req.full_url).hostname):
            return None
        return super().proxy_open(req, proxy, type)


def stream_chat(llm_url: str, model: str, prompt: str, max_tokens: int, timeout: float) -> dict[str, Any]:
    url = llm_url.rstrip("/") + "/chat/completions"
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise BenchError(f"URL no permitida (solo http/https): {llm_url!r}")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
    opener = urllib.request.build_opener(_LoopbackDirectProxyHandler())
    t0 = time.perf_counter()
    t_first: float | None = None
    chunks = 0
    usage_tokens: int | None = None
    try:
        with opener.open(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                usage = obj.get("usage") or {}
                comp_tokens = usage.get("completion_tokens")
                if isinstance(comp_tokens, int) and not isinstance(comp_tokens, bool):
                    usage_tokens = comp_tokens
                for choice in obj.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content") or delta.get("reasoning_content"):
                        if t_first is None:
                            t_first = time.perf_counter()
                        chunks += 1
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        raise BenchError(f"El servidor LLM no responde en {llm_url}: {exc}") from exc
    t_end = time.perf_counter()
    if t_first is None:
        raise BenchError("El servidor no devolvió ningún token en streaming (¿soporta stream=true?)")
    tokens = usage_tokens if usage_tokens else chunks  # sin usage: 1 chunk ≈ 1 token
    gen_s = t_end - t_first
    return {
        "ttft_ms": round((t_first - t0) * 1000, 2),
        "tokens": tokens,
        "token_source": "usage" if usage_tokens else "chunks",
        "tokens_per_sec": round(tokens / gen_s, 2) if gen_s > 0 else None,
        "total_time_ms": round((t_end - t0) * 1000, 2),
    }


def mock_run(i: int) -> dict[str, Any]:
    ttft = 120.0 + 15 * i
    tokens = 128
    gen_ms = 2000.0 + 100 * i
    return {
        "ttft_ms": ttft,
        "tokens": tokens,
        "token_source": "mock",
        "tokens_per_sec": round(tokens / (gen_ms / 1000), 2),
        "total_time_ms": ttft + gen_ms,
    }


# ---------------------------------------------------------------- agregación


def p95(values: list[float]) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    return vals[max(0, math.ceil(0.95 * len(vals)) - 1)]  # nearest-rank


def avg(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    def col(k: str) -> list[Any]:
        return [r[k] for r in runs]
    vram = [v for v in col("vram_peak_mb") if v is not None]
    return {
        "avg_tps": avg(col("tokens_per_sec")),
        "p95_tps": p95(col("tokens_per_sec")),
        "avg_ttft_ms": avg(col("ttft_ms")),
        "p95_ttft_ms": p95(col("ttft_ms")),
        "avg_total_time_ms": avg(col("total_time_ms")),
        "p95_total_time_ms": p95(col("total_time_ms")),
        "vram_peak_mb": max(vram) if vram else None,
    }


def render_markdown(report: dict[str, Any]) -> str:
    def fmt(v: Any) -> str:
        return "n/d" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v))

    s = report["summary"]
    lines = [
        f"# Benchmark LLM — `{report['model']}`",
        "",
        f"- **Fecha (UTC):** `{report['timestamp']}`",
        f"- **Endpoint:** `{report['llm_url']}`" + (" _(mock)_" if report["mock"] else ""),
        "",
        "## Corridas",
        "",
        "| # | TTFT (ms) | Tokens | tok/s | Total (ms) | VRAM pico (MB) |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for r in report["runs"]:
        lines.append(f"| {r['run']} | {fmt(r['ttft_ms'])} | {fmt(r['tokens'])} | {fmt(r['tokens_per_sec'])} "
                     f"| {fmt(r['total_time_ms'])} | {fmt(r['vram_peak_mb'])} |")
    lines += [
        "",
        "## Resumen",
        "",
        "| Métrica | Promedio | p95 |",
        "|---|---:|---:|",
        f"| TTFT (ms) | {fmt(s['avg_ttft_ms'])} | {fmt(s['p95_ttft_ms'])} |",
        f"| tok/s | {fmt(s['avg_tps'])} | {fmt(s['p95_tps'])} |",
        f"| Total (ms) | {fmt(s['avg_total_time_ms'])} | {fmt(s['p95_total_time_ms'])} |",
        f"| VRAM pico (MB) | {fmt(s['vram_peak_mb'])} | — |",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------- CLI


def benchmark(args: argparse.Namespace) -> dict[str, Any]:
    runs = []
    for i in range(args.runs):
        if args.mock:
            r = mock_run(i)
            r["vram_peak_mb"] = 6144 + 64 * i
        else:
            with VramMonitor() as mon:
                r = stream_chat(args.llm_url, args.model, args.prompt, args.max_tokens, args.timeout)
                last = mon.sample()  # muestra final por si la corrida fue más corta que el intervalo
            peaks = [v for v in (mon.peak, last) if v is not None]
            r["vram_peak_mb"] = max(peaks) if peaks else None
        runs.append({"run": i + 1, **r})
    return {
        "timestamp": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "model": args.model,
        "llm_url": args.llm_url,
        "mock": bool(args.mock),
        "prompt": args.prompt,
        "max_tokens": args.max_tokens,
        "runs": runs,
        "summary": summarize(runs),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Benchmark de LLM local (TTFT, tok/s, VRAM).")
    p.add_argument("--llm-url", default="http://127.0.0.1:8080/v1")
    p.add_argument("--model", default="local-model")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--prompt", default=DEFAULT_PROMPT)
    p.add_argument("--max-tokens", type=int, default=128)
    p.add_argument("--timeout", type=float, default=120.0)
    p.add_argument("--json-out", type=Path, default=Path("bench.json"))
    p.add_argument("--md-out", type=Path, default=Path("bench.md"))
    p.add_argument("--mock", action="store_true", help="Resultados deterministas sin servidor ni GPU")
    args = p.parse_args(argv)
    if args.runs < 1:
        print("error: --runs debe ser >= 1", file=sys.stderr)
        return 2
    if args.max_tokens < 1 or args.timeout <= 0:
        print("error: --max-tokens debe ser >= 1 y --timeout > 0", file=sys.stderr)
        return 2
    try:
        report = benchmark(args)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        args.md_out.write_text(render_markdown(report), encoding="utf-8")
    except BenchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    s = report["summary"]
    print(f"avg_tps={s['avg_tps']} avg_ttft_ms={s['avg_ttft_ms']} vram_peak_mb={s['vram_peak_mb']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
