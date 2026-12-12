# Entrega — 08-kabe98-review

- **Autor:** `@ljndrzcx`
- **Estado:** `ready-for-review` <!-- opciones: not-started | in-progress | ready-for-review -->
- **Rama / Fork:** `ljndrzcx/agent-tasks-hub` → `task/08-ljndrzcx`
- **Repo auditado:** [`shwk1/kabe98`](https://github.com/shwk1/kabe98) en el commit fijo `1cde7831e5084066549f97013371f777392e8834` (v1.1.2). Todas las citas `archivo:línea` del reporte enlazan a ese commit.

## Contenido
- `solution/REPORT.md` — reporte: resumen ejecutivo, tabla de 24 hallazgos con archivo:línea, reproducción y recomendación, lo que está bien, resultados de comandos y limitaciones.
- `solution/verify_kabe98.py` — verificador offline (CLI + librería): 6 regresiones y 7 reproducciones de hallazgos, sin red, sin GPU y sin torch (se usa un módulo `torch` falso basado en numpy). HOME/XDG_* se redirigen a un directorio temporal.
- `solution/test_verify_kabe98.py` — suite `unittest`.

## Cómo ejecutar la verificación
```bash
# 1. Clonar kabe98 FUERA de este repo y fijar el commit auditado
git clone https://github.com/shwk1/kabe98.git ../kabe98
git -C ../kabe98 checkout 1cde7831e5084066549f97013371f777392e8834

# 2. (opcional, para correr contra kabe98) entorno ligero: NO se necesita torch/spandrel
uv venv --python 3.12 /tmp/k98venv
uv pip install --python /tmp/k98venv/bin/python pytest ruff Pillow numpy httpx safetensors PySide6

# 3. Verificador
KABE98_REPO=../kabe98 /tmp/k98venv/bin/python tasks/08-kabe98-review/solution/verify_kabe98.py
#   equivalente: ... verify_kabe98.py --repo ../kabe98 [--json]

# 4. Tests (con kabe98 y sin kabe98, como en CI)
KABE98_REPO=../kabe98 /tmp/k98venv/bin/python -m unittest discover -s tasks/08-kabe98-review/solution -v
python3 -m unittest discover -s tasks/08-kabe98-review/solution -v

# 5. Validador del hub
python3 scripts/validate_tasks.py
```
Sin `KABE98_REPO`, o si falta numpy/Pillow/httpx/PySide6, los tests que dependen de kabe98 se omiten con `skipTest`; siguen corriendo los tests de la lógica del verificador y del formato del reporte (siempre verdes). Los tests de "hallazgos" se omiten además si el HEAD del clon no es el commit auditado.

Para repetir los resultados de `ruff`/`pytest` de kabe98 (con `HOME` y `XDG_*` apuntando a un directorio temporal):
```bash
cd ../kabe98 && ruff check --no-cache src tests && python -m pytest -p no:cacheprovider -q
```

## Resumen de hallazgos y limitaciones
**Estado general:** sano para uso personal; sin hallazgos CRITICAL ni HIGH. **24 hallazgos: 7 MEDIUM, 17 LOW.** Los más relevantes:
- **F-01 (MEDIUM, reproducido):** la cancelación de `gallery-dl` solo se atiende al llegar otra línea de stdout (`downloader.py:226-231`).
- **F-02 (MEDIUM, por lectura):** al cerrar, `shutdown()` espera 3 s y luego descarga el motor aunque el worker siga ejecutando un tile (`upscale_tab.py:203-206`, `main_window.py:265-269`).
- **F-03 (MEDIUM, por lectura):** la descarga directa no es cancelable en vuelo y un fallo descarta lo ya descargado (`workers.py:263-277`).

Resultados de kabe98 en este entorno: `ruff check` limpio; `pytest` 44 passed y 2 failed (los dos tests que crean symlinks fallan en Windows sin privilegio, y uno de ellos además escribe en `XDG_DATA_HOME` real si está definido: F-18/F-19). El verificador: 6/6 regresiones PASS y 7/7 hallazgos CONFIRMED.

**No verificado / limitaciones:** pipeline real con `torch`/CUDA/`spandrel` (se probó la lógica de tiling, FP16 y OOM con un torch falso, no la corrección numérica ni el uso de VRAM); Nix (`nix develop`, `kabe98.sh` bajo Nix, evaluación de `flake.nix`, `/nix/store` real: se usan stubs); `gallery-dl`, Wallhaven y Konachan reales (mocks); descarga de modelos y contraste de sus SHA-256; carga `weights_only` de `spandrel`; GUI solo con humo `offscreen` (los hallazgos de flujos interactivos son por lectura). Cobertura de tests de kabe98 no medida (brechas por inspección de símbolos).
