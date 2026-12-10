import json
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

import build_dashboard

HERE = Path(__file__).parent
FIXTURE = HERE / "fixtures" / "status.json"
SCRIPT = HERE / "build_dashboard.py"


class TagCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.attrs = [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend(attrs)


def build(status=None) -> str:
    status = status if status is not None else json.loads(FIXTURE.read_text(encoding="utf-8"))
    return build_dashboard.render_html(status)


class TestDashboard(unittest.TestCase):
    def test_cli_generates_valid_html_from_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dashboard.html"
            proc = subprocess.run([sys.executable, str(SCRIPT), "--input", str(FIXTURE), "--output", str(out)],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            html = out.read_text(encoding="utf-8")
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        parser = TagCollector()
        parser.feed(html)
        self.assertEqual(parser.tags.count("tr"), 4)  # cabecera + 3 forks
        for label in ("Forks totales", "Forks con commits nuevos", "PRs abiertos", "Última actualización (UTC)"):
            self.assertIn(label, html)
        self.assertIn("2026-12-09T12:00:00+00:00", html)
        self.assertIn("task/01-bot-agent", html)
        self.assertIn("#7 Trabajo 01 | solución", html)

    def test_script_payload_is_escaped(self):
        html = build()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        # La única etiqueta <script> es la del propio dashboard.
        self.assertEqual(len(re.findall(r"<script\b", html, re.IGNORECASE)), 1)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&quot;&gt;&lt;script&gt;alert(&#x27;commit&#x27;)&lt;/script&gt; &amp; co", html)
        self.assertIn("evil&lt;b&gt;", html)

    def test_no_dangerous_urls_or_handlers(self):
        parser = TagCollector()
        parser.feed(build())
        for name, value in parser.attrs:
            self.assertFalse(name.startswith("on"), f"atributo de evento inyectado: {name}")
            if name in ("href", "src"):
                self.assertTrue(value.startswith("https://"), f"{name}={value}")
        self.assertNotIn("javascript:alert", build().split("<script>")[0])

    def test_self_contained_no_cdn(self):
        html = build()
        self.assertNotRegex(html, r"<link\b|<script[^>]+src=|@import|url\(")
        self.assertIn("prefers-color-scheme:dark", html)
        self.assertIn('id="theme"', html)
        self.assertIn('id="filter"', html)

    def test_pr_matching_and_sort_keys(self):
        rows = {r["owner"]: r for r in build_dashboard.build_rows(json.loads(FIXTURE.read_text(encoding="utf-8")))}
        self.assertEqual(rows["bot-agent"]["pr"]["number"], 7)
        self.assertEqual(rows["bot-agent"]["ahead_by"], 5)
        self.assertEqual(rows["evil<b>"]["pr"]["number"], 8)
        self.assertIsNone(rows["idle-user"]["pr"])

    def test_empty_and_partial_input(self):
        html = build({})
        self.assertIn("Todavía no hay forks registrados.", html)
        html = build({"forks": [{"full_name": "x/y", "branches": None, "touched_tasks": None}]})
        self.assertIn("x/y", html)
        html = build({
            "forks": [{
                "owner": None,
                "full_name": None,
                "pushed_at": None,
                "branches": [{"name": None, "ahead_by": None, "last_commit": {"message": None}}],
            }]
        })
        self.assertIn("<table id=\"forks\">", html)

    def test_invalid_json_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{no json", encoding="utf-8")
            proc = subprocess.run([sys.executable, str(SCRIPT), "--input", str(bad), "--output", str(Path(tmp) / "o.html")],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("error", proc.stderr)


if __name__ == "__main__":
    unittest.main()
