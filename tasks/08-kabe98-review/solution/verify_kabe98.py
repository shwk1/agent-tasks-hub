#!/usr/bin/env python3
"""Verificador offline de la auditoria de shwk1/kabe98 (commit fijado).

Sin red, sin GPU, sin torch/spandrel: torch se sustituye por stubs en memoria
y todo el estado (HOME, XDG_*) se redirige a un directorio temporal.

Uso:
    python verify_kabe98.py --repo /ruta/a/kabe98 [--json]
    KABE98_REPO=/ruta/a/kabe98 python verify_kabe98.py

Cada comprobacion devuelve un CheckResult:
  kind="regression": comportamiento correcto que no debe romperse (PASS/FAIL).
  kind="finding":    reproduce un hallazgo del REPORT.md (CONFIRMED/NOT_REPRODUCED).
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
from dataclasses import asdict, dataclass
from pathlib import Path
from unittest import mock

PINNED_COMMIT = "1cde7831e5084066549f97013371f777392e8834"
ENV_VAR = "KABE98_REPO"
_ISOLATED_VARS = (
    "HOME", "USERPROFILE", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "XDG_CACHE_HOME", "XDG_PICTURES_DIR",
)


class Kabe98Unavailable(Exception):
    """kabe98 o una de sus dependencias ligeras no esta disponible."""


@dataclass
class CheckResult:
    name: str
    kind: str  # "regression" | "finding"
    status: str  # PASS | FAIL | CONFIRMED | NOT_REPRODUCED
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status in ("PASS", "CONFIRMED")


# --------------------------------------------------------------------------
# Resolucion del repo y utilidades
# --------------------------------------------------------------------------

def resolve_repo(cli_value: str | None = None, env: dict[str, str] | None = None) -> Path | None:
    raw = cli_value or (env if env is not None else os.environ).get(ENV_VAR, "")
    if not raw.strip():
        return None
    path = Path(raw).expanduser()
    return path if (path / "src" / "kabe98").is_dir() else None


def repo_head(repo: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    head = out.stdout.strip()
    return head if out.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", head) else None


def is_pinned(repo: Path) -> bool:
    """True si el HEAD es el commit auditado (o no se puede determinar)."""
    head = repo_head(repo)
    return head is None or head == PINNED_COMMIT


def load_kabe98(repo: Path) -> types.SimpleNamespace:
    src = str(repo / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    try:
        names = ("config", "library", "image_ops", "models", "search", "downloader", "upscaler")
        mods = {n: importlib.import_module(f"kabe98.core.{n}") for n in names}
    except ImportError as exc:  # numpy/Pillow/httpx ausentes
        raise Kabe98Unavailable(f"no se pudo importar kabe98.core: {exc}") from exc
    return types.SimpleNamespace(**mods)


@contextlib.contextmanager
def isolated_env(root: Path):
    """Redirige HOME/XDG_* a `root` y restaura el entorno al salir."""
    saved = {k: os.environ.get(k) for k in _ISOLATED_VARS}
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    try:
        os.environ.update({
            "HOME": str(home), "USERPROFILE": str(home),
            "XDG_CONFIG_HOME": str(root / "xdg-config"),
            "XDG_DATA_HOME": str(root / "xdg-data"),
            "XDG_CACHE_HOME": str(root / "xdg-cache"),
            "XDG_PICTURES_DIR": str(root / "xdg-pictures"),
        })
        yield home
    finally:
        for key, val in saved.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val


@contextlib.contextmanager
def fake_torch(**attrs):
    """Instala un modulo `torch` falso (numpy) en sys.modules mientras dura el bloque."""
    import numpy as np

    mod = types.ModuleType("torch")
    mod.uint8 = np.uint8
    mod.empty = lambda shape, dtype=None: np.empty(shape, dtype=dtype)
    mod.inference_mode = contextlib.nullcontext
    for k, v in attrs.items():
        setattr(mod, k, v)
    with mock.patch.dict(sys.modules, {"torch": mod}):
        yield mod


# --------------------------------------------------------------------------
# Validador de citas del REPORT.md (no necesita kabe98 salvo para contar lineas)
# --------------------------------------------------------------------------

_BLOB_RE = re.compile(
    r"github\.com/shwk1/kabe98/blob/(?P<sha>[0-9a-f]{40})/(?P<path>[^\s#)]+)#L(?P<a>\d+)(?:-L(?P<b>\d+))?"
)


def extract_citations(text: str) -> list[tuple[str, str, int, int]]:
    """Devuelve (sha, ruta, linea_ini, linea_fin) de cada enlace blob/...#Ln[-Lm]."""
    out = []
    for m in _BLOB_RE.finditer(text):
        a = int(m["a"])
        out.append((m["sha"], m["path"], a, int(m["b"] or a)))
    return out


def validate_citations(text: str, repo: Path | None) -> list[str]:
    """Lista de problemas: sha distinto al fijado, archivo inexistente o linea fuera de rango."""
    problems = []
    for sha, rel, a, b in extract_citations(text):
        if sha != PINNED_COMMIT:
            problems.append(f"{rel}#L{a}: commit {sha[:7]} distinto del fijado")
        if b < a:
            problems.append(f"{rel}#L{a}-L{b}: rango invertido")
        if repo is None:
            continue
        f = repo / rel
        if not f.is_file():
            problems.append(f"{rel}: no existe en el repo")
            continue
        n = len(f.read_text(encoding="utf-8", errors="replace").splitlines())
        if a < 1 or b > n:
            problems.append(f"{rel}#L{a}-L{b}: fuera de rango (archivo de {n} lineas)")
    return problems


def severity_counts(text: str) -> dict[str, int]:
    """Cuenta filas de la tabla de hallazgos por severidad (celdas que empiezan con la etiqueta)."""
    counts = {s: 0 for s in ("CRITICAL", "HIGH", "MEDIUM", "LOW")}
    for line in text.splitlines():
        cells = [c.strip().strip("*") for c in line.split("|")]
        if len(cells) > 2 and re.fullmatch(r"[A-Z]-?\d+|[A-Z]{1,3}\d+", cells[1] or ""):
            if cells[2] in counts:
                counts[cells[2]] += 1
    return counts


# --------------------------------------------------------------------------
# Comprobaciones sobre kabe98
# --------------------------------------------------------------------------

def _res(name, kind, cond, detail=""):
    ok_s, bad_s = ("PASS", "FAIL") if kind == "regression" else ("CONFIRMED", "NOT_REPRODUCED")
    return CheckResult(name, kind, ok_s if cond else bad_s, detail)


def check_sha_and_pt_guards(k, tmp: Path) -> CheckResult:
    """Regresion: modelo con nombre builtin y bytes corruptos -> ValueError SHA-256; .pt -> ValueError."""
    engine = k.upscaler.UpscaleEngine(use_fp16=False)
    bad = tmp / "RealESRGAN_x4plus.pth"
    bad.write_bytes(b"no soy un modelo")
    pt = tmp / "model.pt"
    pt.write_bytes(b"x")
    msgs = []
    for path, needle in ((bad, "SHA-256"), (pt, "no permitida")):
        try:
            engine.load_model(path)
            msgs.append(f"{path.name}: no lanzo excepcion")
        except ValueError as exc:
            if needle not in str(exc):
                msgs.append(f"{path.name}: mensaje inesperado {exc}")
        except Exception as exc:  # p.ej. ImportError de spandrel => SHA no se verifico antes
            msgs.append(f"{path.name}: {type(exc).__name__}")
    return _res("sha256_y_pt_bloqueados", "regression", not msgs, "; ".join(msgs) or "ok")


def check_sha_keyed_by_resolved_name(k, tmp: Path) -> CheckResult:
    """Hallazgo: la SHA se busca por el nombre del destino resuelto (upscaler.py:143), no por el del enlace."""
    target = tmp / "evil.pth"
    target.write_bytes(b"payload")

    class _AliasPath:  # imita un symlink RealESRGAN_x4plus.pth -> evil.pth
        name = "RealESRGAN_x4plus.pth"

        def resolve(self):
            return target

    verify = mock.Mock()
    engine = k.upscaler.UpscaleEngine(use_fp16=False)
    with mock.patch.object(k.upscaler, "verify_file_sha256", verify), \
            mock.patch.dict(sys.modules, {"spandrel": None}):  # corta tras el chequeo
        with contextlib.suppress(ImportError):
            engine.load_model(_AliasPath())
    return _res("sha_omitida_por_alias_symlink", "finding", not verify.called,
                f"verify_file_sha256 llamada={verify.called}")


class _FakeStream:
    def __init__(self, chunks, url="https://example.invalid/m.pth", headers=None):
        self._chunks, self.url, self.headers = chunks, url, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        return None

    def iter_bytes(self, chunk_size=0):
        yield from self._chunks


def check_stream_to_file_integrity(k, tmp: Path) -> CheckResult:
    """Regresion: SHA incorrecta no deja destino ni .part; SHA correcta si; redireccion a http se bloquea."""
    import hashlib

    data = b"abc" * 1000
    good = hashlib.sha256(data).hexdigest()
    problems = []

    def client_for(stream):
        return types.SimpleNamespace(stream=lambda *a, **kw: stream)

    dest = tmp / "dl" / "m.pth"
    with mock.patch.object(k.search, "get_http_client", lambda: client_for(_FakeStream([data]))):
        try:
            k.search.stream_to_file("https://example.invalid/m.pth", dest, max_bytes=10**6,
                                    expected_sha256="0" * 64)
            problems.append("SHA mala aceptada")
        except ValueError:
            pass
        if dest.exists() or list(dest.parent.glob("*.part")):
            problems.append("quedaron restos tras SHA mala")
        k.search.stream_to_file("https://example.invalid/m.pth", dest, max_bytes=10**6,
                                expected_sha256=good)
        if dest.read_bytes() != data:
            problems.append("descarga correcta no escrita")
    down = _FakeStream([data], url="http://example.invalid/m.pth")
    with mock.patch.object(k.search, "get_http_client", lambda: client_for(down)):
        try:
            k.search.stream_to_file("https://example.invalid/x.pth", tmp / "dl" / "x.pth",
                                    max_bytes=10**6)
            problems.append("redireccion a http aceptada")
        except ValueError:
            pass
    return _res("descarga_atomica_sha_y_redireccion", "regression", not problems,
                "; ".join(problems) or "ok")


def _expected_nn(arr, scale):
    import numpy as np

    return np.repeat(np.repeat(arr, scale, axis=2), scale, axis=3)


def check_tiling_stitch(k, tmp: Path) -> CheckResult:
    """Regresion: _run_tiled real recompone sin huecos ni desplazamientos (modelo = vecino mas cercano)."""
    import numpy as np

    rng = np.random.default_rng(0)
    problems = []
    with fake_torch():
        for (h, w, scale, tile, pad) in ((45, 70, 2, 32, 8), (33, 33, 4, 16, 0), (10, 10, 2, 64, 24)):
            arr = rng.integers(0, 256, (1, 3, h, w), dtype=np.uint8)
            eng = k.upscaler.UpscaleEngine(use_fp16=False)
            eng._infer_tile_uint8 = lambda _d, t, s=scale: _expected_nn(t, s)
            seen = []
            out = eng._run_tiled(None, arr, scale=scale, tile_size=tile, tile_pad=pad,
                                 progress_cb=lambda d, t: seen.append((d, t)), cancel_check=None)
            if not np.array_equal(out, _expected_nn(arr, scale)):
                problems.append(f"{w}x{h} x{scale} tile={tile} pad={pad}: salida distinta")
            if not seen or seen[-1][0] != seen[-1][1]:
                problems.append(f"{w}x{h}: progreso incompleto {seen[-1:] }")
        eng = k.upscaler.UpscaleEngine(use_fp16=False)
        eng._infer_tile_uint8 = lambda _d, t: _expected_nn(t, 2)
        calls = []
        try:
            eng._run_tiled(None, rng.integers(0, 255, (1, 3, 64, 64), dtype=np.uint8), scale=2,
                           tile_size=16, tile_pad=2, progress_cb=lambda d, t: calls.append(d),
                           cancel_check=lambda: len(calls) >= 2)
            problems.append("cancelacion ignorada")
        except InterruptedError:
            if calls != [1, 2]:
                problems.append(f"cancelacion tardia: {calls}")
    return _res("tiling_recompone_y_cancela", "regression", not problems, "; ".join(problems) or "ok")


class _T:
    """Tensor falso minimo (numpy) para _infer_tile_uint8."""

    def __init__(self, a):
        self.a = a

    to = half = float = cpu = lambda self, *_a: self  # noqa: E731

    def clamp(self, lo, hi):
        import numpy as np
        return _T(np.clip(self.a, lo, hi))

    def mul(self, k):
        return _T(self.a * k)

    def round(self):
        import numpy as np
        return _T(np.round(self.a))

    def byte(self):
        import numpy as np
        return _T(self.a.astype(np.uint8))


def check_fp16_fallback_and_oom(k, tmp: Path) -> CheckResult:
    """Regresion: error no-OOM en FP16 -> reintento FP32 una vez; OOM se re-lanza y el piso de tile es 64."""
    import numpy as np
    from PIL import Image

    problems = []
    with fake_torch():
        eng = k.upscaler.UpscaleEngine(use_fp16=True)
        eng._device = types.SimpleNamespace(type="cpu")
        eng._model_fp16 = True
        floats = []

        class _Desc:
            calls = 0
            model = types.SimpleNamespace(float=lambda: floats.append(1))

            def __call__(self, t):
                _Desc.calls += 1
                if _Desc.calls == 1:
                    raise RuntimeError("expected scalar type Half")
                return t

        out = eng._infer_tile_uint8(_Desc(), _T(np.full((1, 3, 2, 2), 0.5, dtype=np.float32)))
        if not (floats == [1] and eng._model_fp16 is False and out.a.dtype == np.uint8):
            problems.append(f"fallback FP32 incorrecto floats={floats} fp16={eng._model_fp16}")

        eng2 = k.upscaler.UpscaleEngine(use_fp16=True)
        eng2._device, eng2._model_fp16 = types.SimpleNamespace(type="cpu"), True

        def _oom(_t):
            raise RuntimeError("CUDA out of memory")

        try:
            eng2._infer_tile_uint8(_oom, _T(np.zeros((1, 3, 2, 2), dtype=np.float32)))
            problems.append("OOM tragado")
        except RuntimeError:
            if eng2._model_fp16 is not True:
                problems.append("OOM degrado a FP32 en vez de reducir tile")

    with fake_torch(from_numpy=mock.MagicMock(), cuda=mock.MagicMock()):
        eng3 = k.upscaler.UpscaleEngine(use_fp16=False)
        eng3.load_model = lambda _p: mock.MagicMock(scale=2)
        seen = []

        def _always_oom(_d, _t, *, tile_size, **_kw):
            seen.append(tile_size)
            raise RuntimeError("CUDA out of memory")

        eng3._run_tiled = _always_oom
        try:
            eng3.upscale_pil(Image.new("RGB", (8, 8)), tmp / "m.safetensors", tile_size=512)
            problems.append("no fallo con OOM permanente")
        except RuntimeError:
            if seen != [512, 256, 128, 64]:
                problems.append(f"escalera de tiles {seen}")
    return _res("fp16_fallback_y_backoff_oom", "regression", not problems, "; ".join(problems) or "ok")


def check_crop_ratios(k, tmp: Path) -> CheckResult:
    """Regresion: recortes 16:9, 16:10 y 4:3 (horizontal) producen la proporcion pedida."""
    from PIL import Image

    problems = []
    for label, aspect in (("16:9", 16 / 9), ("16:10", 16 / 10), ("4:3", 4 / 3)):
        for size in ((1600, 1200), (1920, 1080), (1000, 1000)):
            box = k.image_ops.compute_aspect_crop_box(*size, aspect)
            got = k.image_ops.apply_normalized_crop(Image.new("RGB", size), box).size
            if abs(got[0] / got[1] - aspect) > 0.01:
                problems.append(f"{label} sobre {size}: {got}")
    return _res("recortes_16_9_16_10_4_3", "regression", not problems, "; ".join(problems) or "ok")


def check_nix_guard_leaf_only(k, tmp: Path) -> CheckResult:
    """Hallazgo: trash_wallpaper solo protege si la hoja es symlink (library.py:255); archivo bajo carpeta-symlink no."""

    class _Str(str):
        pass

    class _Leaf:
        name, stem, suffix = "w.jpg", "w", ".jpg"

        def __init__(self, sym):
            self._sym = sym

        def is_symlink(self):
            return self._sym

        def resolve(self):
            return _Str("/nix/store/abc-wallpapers/w.jpg")

        def __str__(self):
            return "/home/u/Pictures/Wallpapers/w.jpg"

    problems = []
    with isolated_env(tmp), mock.patch.object(k.library.shutil, "move") as move:
        try:
            k.library.trash_wallpaper(_Leaf(True))
            problems.append("symlink directo a /nix/store no fue rechazado")
        except PermissionError:
            pass
        move.reset_mock()
        k.library.trash_wallpaper(_Leaf(False))
        moved_through_dir_symlink = move.called
    if problems:
        return _res("guardia_nix_solo_hoja", "finding", False, "; ".join(problems))
    return _res("guardia_nix_solo_hoja", "finding", moved_through_dir_symlink,
                f"se intento mover archivo resuelto a /nix/store: {moved_through_dir_symlink}")


def check_download_cancel_latency(k, tmp: Path) -> CheckResult:
    """Hallazgo: la cancelacion de gallery-dl solo se observa al llegar la siguiente linea de stdout."""
    delay = 1.0

    class _FakePopen:
        returncode = None

        def __init__(self, *a, **kw):
            def lines():
                yield "# ya existia\n"
                time.sleep(delay)  # gallery-dl 'dormido' (--sleep-request / red lenta)
                yield "# otra\n"
            self.stdout = lines()

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        kill = terminate

        def wait(self, timeout=None):
            return self.returncode

    ev = threading.Event()
    job = k.downloader.DownloadJob(tags=["x"], dest_dir=tmp / "dest")
    threading.Timer(0.2, ev.set).start()
    t0 = time.perf_counter()
    with mock.patch.object(k.downloader.shutil, "which", return_value="gallery-dl"), \
            mock.patch.object(k.downloader.subprocess, "Popen", _FakePopen):
        res = k.downloader.run_download_job(job, cancel_event=ev)
    elapsed = time.perf_counter() - t0
    return _res("cancelacion_gallery_dl_bloqueada_por_stdout", "finding",
                res.cancelled and elapsed >= delay * 0.9,
                f"cancel solicitado a 0.2 s, run_download_job volvio a {elapsed:.2f} s")


def check_config_dir_override(k, tmp: Path) -> CheckResult:
    """Hallazgo: config.json con config_dir distinto hace que save() escriba fuera del archivo leido."""
    import json as _json

    with isolated_env(tmp):
        base = Path(os.environ["XDG_CONFIG_HOME"]) / "kabe98"
        base.mkdir(parents=True)
        other = tmp / "otro-config"
        (base / "config.json").write_text(_json.dumps({
            "config_dir": str(other), "wallpapers_dir": str(tmp / "w"),
            "data_dir": str(tmp / "d"), "cache_dir": str(tmp / "c"), "theme_mode": "dark",
        }), encoding="utf-8")
        cfg = k.config.AppConfig.load()
        cfg.theme_mode = "light"
        cfg.save()
        original = _json.loads((base / "config.json").read_text(encoding="utf-8"))["theme_mode"]
        diverged = (other / "config.json").is_file() and original == "dark"
    return _res("save_diverge_de_config_leido", "finding", diverged,
                f"original={original!r}, otro_config_existe={(other / 'config.json').is_file()}")


def check_default_ignores_xdg_pictures(k, tmp: Path) -> CheckResult:
    """Hallazgo: wallpapers_dir por defecto es HOME/Pictures/Wallpapers aunque XDG_PICTURES_DIR este definido."""
    with isolated_env(tmp) as home:
        got = k.config.AppConfig().wallpapers_dir
        expected_default = home / "Pictures" / "Wallpapers"
    return _res("wallpapers_dir_ignora_xdg_pictures", "finding", got == expected_default, str(got))


def check_wallhaven_purity_not_revalidated(k, tmp: Path) -> CheckResult:
    """Regresion + hallazgo: la peticion fuerza purity=100, pero la respuesta no se re-filtra por 'purity'."""
    captured = {}
    payload = {"data": [{"id": "x1", "path": "https://w.wallhaven.invalid/full/x1.jpg",
                         "purity": "nsfw", "dimension_x": 100, "dimension_y": 50,
                         "thumbs": {"small": "https://t.invalid/s.jpg"}}],
               "meta": {"current_page": 1, "last_page": 1, "total": 1}}

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    def _get(url, params=None, timeout=None):
        captured.update(params or {})
        return _Resp()

    with mock.patch.object(k.search, "get_http_client", lambda: types.SimpleNamespace(get=_get)):
        page = k.search.search_wallhaven(k.search.SearchQuery(query="a"))
    kept = len(page.items) == 1
    return _res("wallhaven_purity_sin_revalidar", "finding", captured.get("purity") == "100" and kept,
                f"purity enviado={captured.get('purity')!r}, item nsfw conservado={kept}")


def check_test_suite_not_hermetic(k, repo: Path) -> CheckResult:
    """Hallazgo (estatico): el test de papelera no aisla XDG_DATA_HOME, que _xdg_trash_root prioriza sobre Path.home()."""
    src = (repo / "tests" / "test_core.py").read_text(encoding="utf-8")
    name = "test_trash_wallpaper_moves_file_handles_collision_and_symlinks"
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == name)
    body = ast.get_source_segment(src, fn) or ""
    lib = (repo / "src" / "kabe98" / "core" / "library.py").read_text(encoding="utf-8")
    return _res("test_papelera_no_aisla_xdg_data_home", "finding",
                "XDG_DATA_HOME" not in body and 'environ.get("XDG_DATA_HOME"' in lib,
                "el test solo parchea Path.home()")


def check_gui_shortcuts(k, tmp: Path) -> CheckResult:
    """Regresion (headless, requiere PySide6): atajos globales registrados y Ctrl+N cambia de pestana."""
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QShortcut
        from PySide6.QtWidgets import QApplication
        gui_cfg = importlib.import_module("kabe98.core.config")
        theme = importlib.import_module("kabe98.gui.theme")
        mw = importlib.import_module("kabe98.gui.main_window")
    except ImportError as exc:
        raise Kabe98Unavailable(f"PySide6/GUI no disponible: {exc}") from exc
    with isolated_env(tmp):
        app = QApplication.instance() or QApplication([])
        cfg = gui_cfg.AppConfig.load()
        theme.apply_neo_win98_theme(app, mode="dark")
        win = mw.MainWindow(cfg)
        try:
            shortcuts = {s.key().toString(): s for s in win.findChildren(QShortcut)}
            expected = {"Ctrl+1", "Ctrl+2", "Ctrl+3", "Ctrl+4", "Ctrl+F", "Del", "Return", "Enter", "0", "1", "2"}
            problems = [f"faltan {sorted(expected - set(shortcuts))}"] if expected - set(shortcuts) else []
            for i in range(4):
                shortcuts[f"Ctrl+{i + 1}"].activated.emit()
                if win.tabs.currentIndex() != i:
                    problems.append(f"Ctrl+{i + 1} no cambia a la pestana {i}")
        finally:
            win.close()
    return _res("gui_atajos_offscreen", "regression", not problems, "; ".join(problems) or "ok")


CHECKS_NEEDING_TMP = (
    check_sha_and_pt_guards, check_sha_keyed_by_resolved_name, check_stream_to_file_integrity,
    check_tiling_stitch, check_fp16_fallback_and_oom, check_crop_ratios, check_nix_guard_leaf_only,
    check_download_cancel_latency, check_config_dir_override, check_default_ignores_xdg_pictures,
    check_wallhaven_purity_not_revalidated,
)



def run_all(repo: Path) -> list[CheckResult]:
    k = load_kabe98(repo)
    results = []
    for fn in CHECKS_NEEDING_TMP:
        with tempfile.TemporaryDirectory(prefix="verify_kabe98_") as d:
            try:
                results.append(fn(k, Path(d)))
            except Exception as exc:  # una comprobacion rota no debe ocultar las demas
                results.append(CheckResult(fn.__name__, "regression", "FAIL", f"{type(exc).__name__}: {exc}"))
    results.append(check_test_suite_not_hermetic(k, repo))
    if importlib.util.find_spec("PySide6"):
        with tempfile.TemporaryDirectory(prefix="verify_kabe98_") as d:
            with contextlib.suppress(Kabe98Unavailable):
                results.append(check_gui_shortcuts(k, Path(d)))
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", help=f"ruta al clon de kabe98 (o variable {ENV_VAR})")
    ap.add_argument("--json", action="store_true", help="salida JSON")
    args = ap.parse_args(argv)
    repo = resolve_repo(args.repo)
    if repo is None:
        print(f"ERROR: indica --repo o {ENV_VAR} con un clon valido de kabe98.", file=sys.stderr)
        return 2
    if not is_pinned(repo):
        print(f"AVISO: HEAD distinto de {PINNED_COMMIT[:7]}; los hallazgos pueden haber cambiado.", file=sys.stderr)
    try:
        results = run_all(repo)
    except Kabe98Unavailable as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False))
    else:
        for r in results:
            print(f"[{r.status:<14}] {r.kind:<10} {r.name}: {r.detail}")
    return 0 if all(r.kind == "finding" or r.ok for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
