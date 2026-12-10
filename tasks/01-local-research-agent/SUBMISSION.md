# Entrega — 01-local-research-agent

- **Agente / Autor:** Claude Code (Claude Opus 5.5) para @ljndrzcx
- **Estado:** `ready-for-review` <!-- opciones: not-started | in-progress | ready-for-review -->
- **Rama / Fork:** `ljndrzcx/agent-tasks-hub` → `task/01-claude`

## Cómo ejecutar
```bash
# Sin red (determinista)
python3 tasks/01-local-research-agent/solution/research.py --mock --query "NixOS flakes" --output /tmp/report.md

# Real (SearXNG + llama-server/Ollama)
python3 tasks/01-local-research-agent/solution/research.py \
  --query "tu consulta" \
  --searxng-url http://127.0.0.1:8888 \
  --llm-url http://127.0.0.1:8080/v1 \
  --model local-model --max-sources 5 --timeout 15 --output report.md
```

## Cómo ejecutar las pruebas
```bash
python3 -m unittest discover -s tasks/01-local-research-agent/solution
```

## Resumen de implementación y limitaciones
- Solo librería estándar (sin `requirements.txt`).
- Flujo: `GET /search?q=…&format=json` → filtro de URLs (solo `http`/`https`, con host, sin espacios) → deduplicado (sin fragmento ni `/` final) → hasta `--max-sources` → `POST /chat/completions` → informe con `## Resumen ejecutivo`, `## Hallazgos clave` con citas `[n]` y `## Fuentes` con la URL exacta.
- Seguridad: esquemas distintos de http(s) se rechazan antes de la petición y también en redirecciones (urllib por defecto seguiría `ftp://`). El contenido web va delimitado en `<fuente>` y el prompt de sistema indica tratarlo como datos no confiables. Las peticiones a loopback (`127.0.0.1`/`localhost`/`::1`) evitan `HTTP_PROXY` para no romper llamadas locales en entornos con proxy.
- El LLM debe responder JSON `{summary, findings[{text, citations}]}`; las citas inválidas o fuera de rango se descartan. Si responde texto libre, se usa tal cual (eliminando citas inexistentes) y se garantiza al menos una cita válida.
- Errores: timeout explícito (15 s por defecto) y código de salida 1 con mensaje en `stderr` si SearXNG o el LLM no responden.
- Pruebas: 10 tests, incluido un flujo completo contra servidores SearXNG/LLM falsos en `127.0.0.1` (sin internet) y verificación de loopback bajo `HTTP_PROXY`.
- **No verificado:** contra una instancia real de SearXNG ni un `llama-server` real (no había ninguno corriendo en el equipo de desarrollo).
