#!/usr/bin/env python3
"""Audit Accounting Workbench: CLI del motor y servidor web local (solo 127.0.0.1, sin red externa).

  python3 workbench.py analyze --fixtures --json-out report.json --md-out report.md --html-out report.html
  python3 workbench.py serve --port 8765      # abrir http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import engine
import exports

HERE = Path(__file__).resolve().parent
UI_DIR = HERE / "ui"
FIXTURES_DIR = HERE.parent / "fixtures"
FIXTURE_JOURNAL = FIXTURES_DIR / "journal_sample.csv"
FIXTURE_BANK = FIXTURES_DIR / "bank_statement_sample.csv"
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}
MAX_BODY = 20 * 1024 * 1024
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
SEVERITIES = ("HIGH", "MEDIUM", "LOW")


def _fmt(path: Path, explicit: str | None) -> str:
    return explicit or ("json" if path.suffix.lower() == ".json" else "csv")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


# ---------------------------------------------------------------- CLI analyze


def cmd_analyze(args: argparse.Namespace) -> int:
    journal = FIXTURE_JOURNAL if args.fixtures else args.journal
    bank = FIXTURE_BANK if args.fixtures and not args.bank else args.bank
    if journal is None:
        print("error: indique --journal o --fixtures", file=sys.stderr)
        return 2
    overrides: dict[str, Any] = {}
    try:
        if args.config:
            cfg_data = json.loads(_read(args.config), parse_float=Decimal)
            if not isinstance(cfg_data, dict):
                raise engine.InputError("el archivo de configuración debe ser un objeto JSON")
            overrides.update(cfg_data)
        for key in ("currency", "decimal_separator", "thousands_separator", "csv_delimiter", "bank_account",
                    "match_window_days", "duplicate_window_days", "threshold", "date_format"):
            val = getattr(args, key)
            if val is not None:
                overrides[key] = val
        report = engine.analyze(_read(journal), _read(bank) if bank else None, overrides,
                                journal_format=_fmt(journal, args.journal_format),
                                bank_format=_fmt(bank, None) if bank else "csv")
        annotations = json.loads(_read(args.annotations)) if args.annotations else {}
    except (OSError, ValueError) as exc:  # InputError y JSONDecodeError son ValueError
        print(f"error: {exc}", file=sys.stderr)
        return 1

    outputs = [(args.json_out, exports.to_json), (args.md_out, exports.to_markdown), (args.html_out, exports.to_html)]
    wrote = False
    for path, fn in outputs:
        if path:
            path.write_text(fn(report, annotations), encoding="utf-8")
            wrote = True
    if not wrote:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(exports.to_json(report, annotations))
    sev = report["kpis"]["findings_by_severity"]
    print(f"Hallazgos: HIGH={sev['HIGH']} MEDIUM={sev['MEDIUM']} LOW={sev['LOW']}", file=sys.stderr)
    if args.fail_on:
        limit = SEVERITIES.index(args.fail_on)
        if any(SEVERITIES.index(f["severity"]) <= limit for f in report["findings"]):
            return 3
    return 0


# ---------------------------------------------------------------- servidor local


class Handler(BaseHTTPRequestHandler):
    server_version = "AuditWorkbench/1"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # sin datos del cliente en consola
        if self.server.verbose:  # type: ignore[attr-defined]
            sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    def _headers(self, status: int, ctype: str, length: int, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "img-src 'self' data:; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _send(self, status: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        self._headers(status, ctype, len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj: Any) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _host_ok(self) -> bool:
        # Defensa contra DNS rebinding: solo se aceptan nombres de loopback.
        host = (self.headers.get("Host") or "").strip().lower()
        name = host.rsplit(":", 1)[0] if not host.startswith("[") else host[1:].split("]")[0]
        return name in LOOPBACK

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "host no permitido"})
        path = self.path.split("?", 1)[0]
        if path in STATIC:
            name, ctype = STATIC[path]
            return self._send(HTTPStatus.OK, (UI_DIR / name).read_bytes(), ctype)
        if path == "/api/fixtures":
            return self._json(HTTPStatus.OK, {"journal": _read(FIXTURE_JOURNAL), "bank": _read(FIXTURE_BANK),
                                              "journal_name": FIXTURE_JOURNAL.name, "bank_name": FIXTURE_BANK.name})
        if path == "/api/config":
            return self._json(HTTPStatus.OK, engine.DEFAULT_CONFIG)
        self._json(HTTPStatus.NOT_FOUND, {"error": "no encontrado"})

    def _body(self) -> dict[str, Any] | None:
        # Solo JSON: un formulario de otra web no puede enviar application/json sin preflight CORS.
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "se requiere application/json"})
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 < length <= MAX_BODY:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "cuerpo vacío o demasiado grande"})
            return None
        try:
            # floats permitidos aquí (estadísticas de Benford); make_config rechaza importes/config en float.
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "JSON inválido"})
            return None
        if not isinstance(data, dict):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "se esperaba un objeto JSON"})
            return None
        return data

    def do_POST(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "host no permitido"})
        path = self.path.split("?", 1)[0]
        if path not in ("/api/analyze", "/api/export"):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "no encontrado"})
        data = self._body()
        if data is None:
            return
        try:
            if path == "/api/analyze":
                journal = data.get("journal")
                if not isinstance(journal, str) or not journal.strip():
                    raise engine.InputError("falta el libro diario")
                bank = data.get("bank") if isinstance(data.get("bank"), str) and data["bank"].strip() else None
                report = engine.analyze(journal, bank, data.get("config") or {},
                                        journal_format=data.get("journal_format") or "csv",
                                        bank_format=data.get("bank_format") or "csv")
                return self._json(HTTPStatus.OK, report)
            fmt = data.get("format")
            if fmt not in exports.EXPORTERS or not isinstance(data.get("report"), dict):
                raise engine.InputError("formato o reporte inválido")
            fn, ctype, filename = exports.EXPORTERS[fmt]
            body = fn(data["report"], data.get("annotations") or {}).encode("utf-8")
            self._send(HTTPStatus.OK, body, f"{ctype}; charset=utf-8",
                       {"Content-Disposition": f'attachment; filename="{filename}"'})
        except (ValueError, KeyError, TypeError) as exc:
            msg = str(exc) if isinstance(exc, engine.InputError) else f"datos inválidos: {exc.__class__.__name__}"
            self._json(HTTPStatus.BAD_REQUEST, {"error": msg})


def make_server(host: str = "127.0.0.1", port: int = 8765, verbose: bool = False) -> ThreadingHTTPServer:
    if host not in LOOPBACK:
        raise ValueError("por privacidad el servidor solo escucha en loopback (127.0.0.1 / ::1)")
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.verbose = verbose  # type: ignore[attr-defined]
    return srv


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        srv = make_server(args.host, args.port, args.verbose)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Audit Workbench en http://{args.host}:{srv.server_address[1]}/  (Ctrl+C para salir)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Audit Accounting Workbench (100% offline)")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="Analiza un libro diario (y opcionalmente un extracto bancario)")
    a.add_argument("--journal", type=Path)
    a.add_argument("--journal-format", choices=["csv", "json"])
    a.add_argument("--bank", type=Path)
    a.add_argument("--fixtures", action="store_true", help="Usa los CSV de ejemplo de ../fixtures/")
    a.add_argument("--config", type=Path, help="JSON con opciones (ver engine.DEFAULT_CONFIG)")
    a.add_argument("--annotations", type=Path, help='JSON {"<finding_id>": {"status": "explained", "note": "..."}}')
    a.add_argument("--currency")
    a.add_argument("--decimal-separator", dest="decimal_separator")
    a.add_argument("--thousands-separator", dest="thousands_separator")
    a.add_argument("--csv-delimiter", dest="csv_delimiter")
    a.add_argument("--date-format", dest="date_format")
    a.add_argument("--bank-account", dest="bank_account")
    a.add_argument("--window-days", dest="match_window_days", type=int)
    a.add_argument("--duplicate-window-days", dest="duplicate_window_days", type=int)
    a.add_argument("--threshold")
    a.add_argument("--json-out", type=Path)
    a.add_argument("--md-out", type=Path)
    a.add_argument("--html-out", type=Path)
    a.add_argument("--fail-on", choices=SEVERITIES, help="Código de salida 3 si hay hallazgos de esa severidad o mayor")
    s = sub.add_parser("serve", help="Interfaz web local")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)
    return cmd_analyze(args) if args.cmd == "analyze" else cmd_serve(args)


if __name__ == "__main__":
    raise SystemExit(main())
