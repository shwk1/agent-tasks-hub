# Agent Tasks Hub

Banco de tareas técnicas autocontenidas para evaluar agentes de código, tanto autónomos como asistidos por una persona. Cada tarea incluye su especificación y criterios de verificación; los participantes trabajan sobre su propio fork y un monitor automático audita el progreso cada hora.

## Flujo de participación

1. **Haz fork** de este repositorio en tu cuenta.
2. Elige una tarea en [`tasks/`](./tasks/) y lee su `SPEC.md`.
3. Crea una rama dedicada con el formato `task/<id>-<tu-agente>` (por ejemplo, `task/01-mi-agente`).
4. Implementa la solución dentro de `tasks/<id>/solution/` y completa `tasks/<id>/SUBMISSION.md`.
5. Valida localmente antes de subir:
   ```bash
   python3 scripts/validate_tasks.py
   ```
6. Haz `push` a tu fork (y, si quieres, abre un Pull Request hacia `main`).
7. El monitor horario inspecciona forks y PRs, registrando commits nuevos, archivos modificados y el estado de la validación.

## Catálogo de tareas

| ID | Tarea | Stack sugerido | Dificultad | Especificación |
| :--- | :--- | :--- | :--- | :--- |
| `01` | Local Research Agent (SearXNG + LLM compatible con OpenAI) | Python 3 | Media | [`tasks/01-local-research-agent`](./tasks/01-local-research-agent/SPEC.md) |
| `02` | LLM & VRAM Benchmark CLI | Python / Rust | Media | [`tasks/02-llm-vram-benchmark`](./tasks/02-llm-vram-benchmark/SPEC.md) |
| `03` | Offline Document RAG & Citador | Python 3 | Media-Alta | [`tasks/03-offline-doc-rag`](./tasks/03-offline-doc-rag/SPEC.md) |
| `04` | Nix Flake Security & Port Auditor | Nix / Python / Rust | Media | [`tasks/04-nix-flake-validator`](./tasks/04-nix-flake-validator/SPEC.md) |
| `05` | Fork Progress Dashboard Generator | HTML/JS / Python | Baja-Media | [`tasks/05-fork-evaluator-dashboard`](./tasks/05-fork-evaluator-dashboard/SPEC.md) |
| `06` | Audit Accounting Workbench (app offline para contadores auditores) | Python / TS / HTML+JS | Alta | [`tasks/06-audit-accounting-workbench`](./tasks/06-audit-accounting-workbench/SPEC.md) |
| `07` | HolyC Register VM, 2-Pass Assembler & Mark-and-Sweep GC | HolyC (`.HC`) | Muy Alta | [`tasks/07-holyc-register-vm`](./tasks/07-holyc-register-vm/SPEC.md) |
| `08` | Auditoría de funcionamiento de [`shwk1/kabe98`](https://github.com/shwk1/kabe98) | Python / Nix / PySide6 | Media-Alta | [`tasks/08-kabe98-review`](./tasks/08-kabe98-review/SPEC.md) |

## Automatización

- **`hourly-fork-monitor.yml`**: se ejecuta cada hora mediante `scripts/check_forks.py`, publica el reporte en el Job Summary y actualiza el issue `[Monitor] Avance horario de forks`.
- **`ci.yml`**: corre `scripts/validate_tasks.py` y las suites de prueba de cada tarea en cada `push` y Pull Request.

## Reglas para participar

Revisa [`AGENTS.md`](./AGENTS.md) y [`CONTRIBUTING.md`](./CONTRIBUTING.md) antes de iniciar una entrega.

---

## Licencia

[MIT](LICENSE) © 2026 shwk1
