import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import audit_nix

HERE = Path(__file__).parent
SCRIPT = HERE / "audit_nix.py"
FIXTURES = HERE / "fixtures"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)


def rules_at(report, rule):
    return [(f["severity"], f["line"]) for f in report["findings"] if f["rule"] == rule]


class TestFixtures(unittest.TestCase):
    def test_clean_fixture_has_zero_findings(self):
        report = audit_nix.audit_path(FIXTURES / "clean")
        self.assertEqual(report["files_scanned"], 1)
        self.assertEqual(report["findings"], [], report["findings"])

    def test_risky_fixture_detections(self):
        r = audit_nix.audit_path(FIXTURES / "risky")
        self.assertIn(("WARNING", 10), rules_at(r, "open-tcp-port"))
        self.assertIn(("CRITICAL", 10), rules_at(r, "open-tcp-port"))  # 5432 PostgreSQL
        self.assertEqual(rules_at(r, "open-udp-port"), [("WARNING", 11)])
        self.assertEqual(rules_at(r, "open-tcp-range"), [("WARNING", 12)])
        self.assertEqual(rules_at(r, "ssh-root-login"), [("WARNING", 19)])
        self.assertEqual(rules_at(r, "ssh-password-auth"), [("WARNING", 20)])
        self.assertEqual(rules_at(r, "bind-all-interfaces"), [("WARNING", 25), ("WARNING", 29)])
        self.assertEqual(rules_at(r, "open-firewall"), [("WARNING", 26)])
        self.assertEqual(rules_at(r, "plaintext-password"), [("CRITICAL", 31)])
        self.assertEqual(rules_at(r, "openai-style-key"), [("CRITICAL", 33)])
        self.assertEqual(rules_at(r, "allow-unfree"), [("INFO", 6)])
        for f in r["findings"]:
            self.assertEqual(f["file"], "configuration.nix")
            self.assertIn(f["severity"], audit_nix.SEVERITIES)

    def test_secrets_are_masked_in_output(self):
        out = _run("--path", str(FIXTURES / "risky"), "--format", "json").stdout
        self.assertNotIn("hunter2", out)
        self.assertNotIn("sk-FAKEfakeFAKEfake0123456789abcdef", out)


class TestGeneratedSecrets(unittest.TestCase):
    """Tokens reales en forma se generan aquí para no versionarlos en fixtures."""

    def test_github_tokens_and_private_keys(self):
        # Construido en tiempo de ejecución para que el bytecode .pyc no dispare validate_tasks.py.
        gh = "".join(["ghp", "_", "A" * 36])
        pk_header = "".join(["-----BEGIN ", "OPENSSH ", "PRIVATE KEY-----"])
        text = (
            "{\n"
            f'  services.ci.token = "{gh}";\n'
            f"  # comentado igual se filtra: {gh}\n"
            "  environment.etc.\"key\".text = ''\n"
            f"    {pk_header}\n"
            "  '';\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "secrets.nix").write_text(text, encoding="utf-8")
            r = audit_nix.audit_path(Path(tmp))
        self.assertEqual(rules_at(r, "github-token"), [("CRITICAL", 2), ("CRITICAL", 3)])
        self.assertEqual(rules_at(r, "private-key"), [("CRITICAL", 5)])
        self.assertEqual(rules_at(r, "plaintext-password"), [])  # no duplica el token
        self.assertFalse(any(gh in f["evidence"] for f in r["findings"]))


class TestParser(unittest.TestCase):
    def test_strip_comments_preserves_strings_and_lines(self):
        src = 'a = "x # not comment"; # real\n/* block\n more */ b = \'\'#keep\'\';\n'
        out = audit_nix.strip_comments(src)
        self.assertEqual(out.count("\n"), src.count("\n"))
        self.assertEqual(len(out), len(src))
        self.assertIn('"x # not comment"', out)
        self.assertNotIn("real", out)
        self.assertNotIn("block", out)
        self.assertIn("''#keep''", out)

    def test_firewall_disabled_and_nested_enable_false(self):
        bad = audit_nix.audit_text("{ networking.firewall.enable = false; }", "a.nix")
        self.assertEqual([f["rule"] for f in bad], ["firewall-disabled"])
        ok = audit_nix.audit_text("{ networking.firewall = { enable = true; logRefusedConnections.enable = false; }; }", "b.nix")
        self.assertEqual(ok, [])


class TestCli(unittest.TestCase):
    def test_markdown_and_json_formats(self):
        md = _run("--path", str(FIXTURES / "risky"), "--format", "markdown")
        self.assertEqual(md.returncode, 0)
        self.assertIn("| Severidad | Regla | Ubicación |", md.stdout)
        js = _run("--path", str(FIXTURES / "risky"), "--format", "json")
        data = json.loads(js.stdout)
        self.assertGreater(data["summary"]["CRITICAL"], 0)

    def test_fail_on_threshold(self):
        self.assertEqual(_run("--path", str(FIXTURES / "risky"), "--fail-on", "CRITICAL").returncode, 1)
        self.assertEqual(_run("--path", str(FIXTURES / "clean"), "--fail-on", "INFO").returncode, 0)

    def test_missing_path(self):
        proc = _run("--path", str(HERE / "no-existe"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("No existe", proc.stderr)


if __name__ == "__main__":
    unittest.main()
