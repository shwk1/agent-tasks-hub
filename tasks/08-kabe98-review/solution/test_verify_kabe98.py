"""Tests de la auditoria de kabe98.

Dos grupos:
  * TestVerifierSelf / TestReportDoc: corren siempre (sin kabe98), con fixtures en tempdir.
  * TestAgainstKabe98: ejecutan los flujos reales de kabe98; hacen skipTest limpio si
    KABE98_REPO no apunta a un clon, si falta una dependencia (numpy/Pillow/httpx/PySide6)
    o, para los hallazgos, si el HEAD no es el commit auditado.

Uso:
    python -m unittest discover -s tasks/08-kabe98-review/solution -v
    KABE98_REPO=/ruta/a/kabe98 python -m unittest discover -s tasks/08-kabe98-review/solution -v
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

import verify_kabe98 as v

HERE = Path(__file__).resolve().parent
SHA = v.PINNED_COMMIT


def _link(path: str, a: int, b: int | None = None, sha: str = SHA) -> str:
    frag = f"L{a}" + (f"-L{b}" if b else "")
    return f"[x](https://github.com/shwk1/kabe98/blob/{sha}/{path}#{frag})"


class TestVerifierSelf(unittest.TestCase):
    """Logica propia del verificador; no requiere kabe98."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_resolve_repo_prefers_cli_then_env_and_validates_layout(self):
        fake = self.tmp / "clone"
        (fake / "src" / "kabe98").mkdir(parents=True)
        self.assertEqual(v.resolve_repo(str(fake), env={}), fake)
        self.assertEqual(v.resolve_repo(None, env={v.ENV_VAR: str(fake)}), fake)
        self.assertIsNone(v.resolve_repo(None, env={}))
        self.assertIsNone(v.resolve_repo(str(self.tmp / "no-existe"), env={}))
        self.assertIsNone(v.resolve_repo(str(self.tmp), env={}))  # sin src/kabe98

    def test_extract_and_validate_citations(self):
        repo = self.tmp / "repo"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "a.py").write_text("1\n2\n3\n", encoding="utf-8")
        text = " ".join([
            _link("src/a.py", 2),          # ok
            _link("src/a.py", 1, 3),       # ok (rango)
            _link("src/a.py", 4),          # fuera de rango
            _link("src/nope.py", 1),       # no existe
            _link("src/a.py", 3, sha="0" * 40),  # commit distinto
        ])
        self.assertEqual(len(v.extract_citations(text)), 5)
        problems = v.validate_citations(text, repo)
        self.assertEqual(len(problems), 3, problems)
        self.assertTrue(any("fuera de rango" in p for p in problems))
        self.assertTrue(any("no existe" in p for p in problems))
        self.assertTrue(any("distinto del fijado" in p for p in problems))
        # sin repo solo se valida el sha y el rango
        self.assertEqual(len(v.validate_citations(text, None)), 1)

    def test_severity_counts_parses_table_rows(self):
        table = "\n".join([
            "| ID | Severidad | Archivo |",
            "|---|---|---|",
            "| F-01 | HIGH | a |",
            "| F-02 | **LOW** | b |",
            "| F-03 | LOW | c |",
            "| texto | CRITICAL | no es ID |",
        ])
        self.assertEqual(v.severity_counts(table),
                         {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 0, "LOW": 2})

    def test_isolated_env_redirects_and_restores(self):
        before = {k: os.environ.get(k) for k in v._ISOLATED_VARS}
        with v.isolated_env(self.tmp) as home:
            self.assertTrue(str(home).startswith(str(self.tmp)))
            for key in v._ISOLATED_VARS:
                self.assertTrue(os.environ[key].startswith(str(self.tmp)), key)
        self.assertEqual(before, {k: os.environ.get(k) for k in v._ISOLATED_VARS})

    def test_check_result_semantics(self):
        self.assertEqual(v._res("n", "regression", True).status, "PASS")
        self.assertEqual(v._res("n", "regression", False).status, "FAIL")
        self.assertEqual(v._res("n", "finding", True).status, "CONFIRMED")
        self.assertEqual(v._res("n", "finding", False).status, "NOT_REPRODUCED")
        self.assertTrue(v._res("n", "finding", True).ok)
        self.assertFalse(v._res("n", "regression", False).ok)

    def test_main_without_repo_returns_2(self):
        saved = os.environ.pop(v.ENV_VAR, None)
        self.addCleanup(lambda: os.environ.__setitem__(v.ENV_VAR, saved) if saved else None)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(v.main([]), 2)


class TestReportDoc(unittest.TestCase):
    """Calidad formal del REPORT.md entregado (sin kabe98)."""

    @classmethod
    def setUpClass(cls):
        cls.text = (HERE / "REPORT.md").read_text(encoding="utf-8")

    def test_citations_are_well_formed_and_pinned(self):
        cites = v.extract_citations(self.text)
        self.assertGreaterEqual(len(cites), 20)
        self.assertEqual(v.validate_citations(self.text, None), [])

    def test_findings_table_has_all_severity_levels_in_use(self):
        counts = v.severity_counts(self.text)
        self.assertGreater(sum(counts.values()), 10, counts)
        self.assertGreaterEqual(counts["MEDIUM"], 1)
        self.assertGreaterEqual(counts["LOW"], 1)

    def test_report_mentions_pinned_commit_and_has_no_ai_tool_mentions(self):
        self.assertIn(SHA, self.text)
        self.assertIsNone(re.search(r"claude|anthropic|chatgpt|copilot", self.text, re.I))


class TestAgainstKabe98(unittest.TestCase):
    """Flujos reales de kabe98 (offline). Se omiten si no hay clon o dependencias."""

    repo: Path | None = None
    k = None

    @classmethod
    def setUpClass(cls):
        cls.repo = v.resolve_repo()
        if cls.repo is None:
            raise unittest.SkipTest(f"{v.ENV_VAR} no apunta a un clon de kabe98")
        try:
            cls.k = v.load_kabe98(cls.repo)
        except v.Kabe98Unavailable as exc:
            raise unittest.SkipTest(str(exc)) from exc
        cls.pinned = v.is_pinned(cls.repo)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _run(self, fn, *, finding=False):
        if finding and not self.pinned:
            self.skipTest("HEAD distinto del commit auditado; el hallazgo puede haber cambiado")
        try:
            res = fn(self.k, self.tmp)
        except v.Kabe98Unavailable as exc:
            self.skipTest(str(exc))
        self.assertTrue(res.ok, f"{res.name}: {res.status} - {res.detail}")

    # --- regresiones: comportamiento correcto que debe mantenerse -------------
    def test_sha256_and_pt_blocked(self):
        self._run(v.check_sha_and_pt_guards)

    def test_download_integrity_and_redirect_downgrade(self):
        self._run(v.check_stream_to_file_integrity)

    def test_tiling_stitches_exactly_and_cancels(self):
        self._run(v.check_tiling_stitch)

    def test_fp16_fallback_and_oom_backoff_floor(self):
        self._run(v.check_fp16_fallback_and_oom)

    def test_crop_ratios(self):
        self._run(v.check_crop_ratios)

    def test_gui_shortcuts_offscreen(self):
        self._run(v.check_gui_shortcuts)

    # --- hallazgos del REPORT.md: reproducciones --------------------------------
    def test_finding_sha_skipped_for_symlink_alias(self):
        self._run(v.check_sha_keyed_by_resolved_name, finding=True)

    def test_finding_nix_guard_only_checks_leaf(self):
        self._run(v.check_nix_guard_leaf_only, finding=True)

    def test_finding_gallery_dl_cancel_waits_for_stdout(self):
        self._run(v.check_download_cancel_latency, finding=True)

    def test_finding_config_dir_override_diverges_on_save(self):
        self._run(v.check_config_dir_override, finding=True)

    def test_finding_default_wallpapers_dir_ignores_xdg_pictures(self):
        self._run(v.check_default_ignores_xdg_pictures, finding=True)

    def test_finding_wallhaven_purity_not_revalidated(self):
        self._run(v.check_wallhaven_purity_not_revalidated, finding=True)

    def test_finding_trash_test_not_hermetic(self):
        if not self.pinned:
            self.skipTest("HEAD distinto del commit auditado")
        res = v.check_test_suite_not_hermetic(self.k, self.repo)
        self.assertTrue(res.ok, res.detail)

    def test_report_citations_match_real_files(self):
        if not self.pinned:
            self.skipTest("HEAD distinto del commit auditado")
        text = (HERE / "REPORT.md").read_text(encoding="utf-8")
        self.assertEqual(v.validate_citations(text, self.repo), [])


if __name__ == "__main__":
    unittest.main()
