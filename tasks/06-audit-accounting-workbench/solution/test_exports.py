import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

import engine
import exports

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
XSS = '<script>alert(1)</script>'
HEADER = "entry_id,date,account_code,account_name,description,debit,credit,reference\n"


def evil_report():
    journal = HEADER + (
        f'"JE-0001",2026-11-07,1101,"{XSS}","<img src=x onerror=alert(2)> & ""q""",1000.00,0.00,"[x](javascript:alert(3))"\n'
        f'"JE-0001",2026-11-07,4101,Ventas,"| col | inyectada |",0.00,1000.00,R\n')
    bank = f'tx_id,date,description,amount,reference\n"<b>B-1</b>",2026-11-30,"{XSS}",-5.00,\n'
    return engine.analyze(journal, bank)


class Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.attrs = [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs += attrs


class TestHtmlExport(unittest.TestCase):
    def test_xss_payloads_escaped(self):
        report = evil_report()
        ann = {report["findings"][0]["id"]: {"status": "exception", "note": XSS}}
        html = exports.to_html(report, ann)
        self.assertNotIn(XSS, html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<img", html)
        p = Collector()
        p.feed(html)
        self.assertNotIn("script", p.tags)
        self.assertNotIn("img", p.tags)
        self.assertFalse([n for n, _ in p.attrs if n.startswith("on")])
        self.assertIn("default-src 'none'", html)  # CSP: sin scripts ni recursos externos

    def test_no_external_resources(self):
        html = exports.to_html(engine.analyze((FIXTURES / "journal_sample.csv").read_text(encoding="utf-8")))
        self.assertNotRegex(html, r"https?://(?!www\.w3\.org)")

    def test_html_escapes_table_cell_class(self):
        report = evil_report()
        report["findings"][0]["severity"] = '" onclick="alert(1)'
        html = exports.to_html(report)
        p = Collector()
        p.feed(html)
        self.assertFalse([n for n, _ in p.attrs if n.startswith("on")])


class TestMarkdownAndJson(unittest.TestCase):
    def test_markdown_neutralizes_html_and_links(self):
        md = exports.to_markdown(evil_report())
        self.assertNotIn(XSS, md)
        self.assertNotIn("<img", md)
        self.assertNotIn("](javascript:", md)
        self.assertEqual(exports.md_cell("| col | inyectada |"), "\\| col \\| inyectada \\|")
        self.assertEqual(exports.md_cell("a\nb **c** ![i](x)"), "a b \\*\\*c\\*\\* \\!\\[i\\](x)")

    def test_json_export_includes_annotations_and_is_stable(self):
        report = engine.analyze((FIXTURES / "journal_sample.csv").read_text(encoding="utf-8"))
        fid = report["findings"][0]["id"]
        ann = {fid: {"status": "explained", "note": "Revisado"}, "inexistente": {"status": "open"},
               report["findings"][1]["id"]: {"status": "hackeado"}}
        doc = json.loads(exports.to_json(report, ann))
        self.assertEqual(doc["findings"][0]["auditor_status"], "explained")
        self.assertEqual(doc["findings"][0]["auditor_note"], "Revisado")
        self.assertEqual(doc["findings"][1]["auditor_status"], "open")  # estado inválido -> open
        self.assertEqual(exports.to_json(report, ann), exports.to_json(report, ann))

    def test_money_format(self):
        cfg = {"decimal_separator": ",", "thousands_separator": "."}
        self.assertEqual(exports.fmt_money("-1234567.50", cfg), "-1.234.567,50")
        self.assertEqual(exports.fmt_money("999", cfg), "999")
        self.assertEqual(exports.fmt_money(None, cfg), "—")


if __name__ == "__main__":
    unittest.main()
