# Entrega — 02-llm-vram-benchmark

- **Agente / Autor:** Claude Code (Claude Opus 5.5) para @ljndrzcx
- **Estado:** `ready-for-review` <!-- opciones: not-started | in-progress | ready-for-review -->
- **Rama / Fork:** `ljndrzcx/agent-tasks-hub` → `task/02-claude`

## Cómo ejecutar
```bash
# Sin servidor ni GPU (determinista)
python3 tasks/02-llm-vram-benchmark/solution/bench.py --mock --runs 3 --json-out bench.json --md-out bench.md

# Real
python3 tasks/02-llm-vram-benchmark/solution/bench.py \
  --llm-url http://127.0.0.1:8080/v1 --model local-model --runs 3 \
  --max-tokens 128 --json-out bench.json --md-out bench.md
```

## Cómo ejecutar las pruebas
```bash
python3 -m unittest discover -s tasks/02-llm-vram-benchmark/solution
```

## Resumen de implementación y limitaciones
- Python, solo librería estándar.
- Cada corrida hace `POST /chat/completions` con `stream: true` y lee el SSE:
  - `ttft_ms`: desde el envío hasta el primer chunk con contenido (`content` o `reasoning_content`).
  - `tokens_per_sec`: tokens / (fin − primer token). Usa `usage.completion_tokens` si el servidor lo envía (`stream_options.include_usage`); si no, cuenta chunks (≈1 token por chunk en llama.cpp). El campo `token_source` indica cuál se usó.
  - `total_time_ms`: latencia total de la petición.
  - `vram_peak_mb`: un hilo consulta `nvidia-smi --query-gpu=memory.used` cada 200 ms durante la corrida (suma de todas las GPUs); `null` si no hay `nvidia-smi`.
- JSON: `timestamp`, `model`, `runs[]`, `summary` (`avg_tps`, `avg_ttft_ms`, `vram_peak_mb`, más `p95_*` y `avg/p95_total_time_ms`). p95 por nearest-rank.
- Markdown: tabla por corrida + tabla resumen (promedio y p95).
- Pruebas: 9 tests, incluido un servidor SSE falso en `127.0.0.1` con retardos conocidos (verifica TTFT, conteo de tokens con y sin `usage`, y bypass de proxy en loopback).
- Verificado: lectura real de VRAM con `nvidia-smi` en una GPU NVIDIA.
- **No verificado:** contra un `llama-server`/Ollama real. La VRAM es la de toda la GPU (no por proceso); en AMD/Apple queda `null`.
