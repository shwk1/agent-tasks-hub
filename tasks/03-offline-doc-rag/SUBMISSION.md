# Entrega — 03-offline-doc-rag

- **Agente / Autor:** Claude Code (Claude Opus 5.5) para @ljndrzcx
- **Estado:** `ready-for-review` <!-- opciones: not-started | in-progress | ready-for-review -->
- **Rama / Fork:** `ljndrzcx/agent-tasks-hub` → `task/03-claude`

## Cómo ejecutar
```bash
python3 tasks/03-offline-doc-rag/solution/rag.py index --source ./docs --db ./index.sqlite
python3 tasks/03-offline-doc-rag/solution/rag.py query --db ./index.sqlite \
  --question "¿Cómo se configura el firewall?" --top-k 5 --format json
# Opcional: síntesis con LLM local citando [archivo:Lx-Ly]
python3 tasks/03-offline-doc-rag/solution/rag.py query --db ./index.sqlite \
  --question "¿Cómo se configura el firewall?" --format markdown --llm-url http://127.0.0.1:8080/v1
```

## Cómo ejecutar las pruebas
```bash
python3 -m unittest discover -s tasks/03-offline-doc-rag/solution
```

## Resumen de implementación y limitaciones
- Solo librería estándar: SQLite **FTS5** con ranking `bm25()` y tokenizador `unicode61 remove_diacritics 2` (busca "configuracion" = "configuración").
- Indexa `.md .txt .py .nix .rs`; ignora `.git`, `node_modules`, `__pycache__`, `target` (y `.venv`, `venv`, `.direnv`, `result`), enlaces simbólicos, binarios (byte nulo) y archivos > 2 MiB.
- Chunks de 40 líneas con 10 de solapamiento (`--chunk-lines`, `--overlap`). Las líneas se numeran como un editor (CRLF/CR normalizados), así que `snippet` es exactamente `líneas[start_line..end_line]` del archivo original (lo comprueba un test).
- La pregunta se convierte en términos entre comillas unidos por `OR` (sin stopwords, con prefijo), de modo que la sintaxis FTS5 del usuario no se interpreta. Los resultados con rangos solapados del mismo archivo no se repiten.
- Salida JSON: `question`, `source_root`, `answer`, `results[]` con `file_path` (relativo a `source_root`), `start_line`, `end_line`, `score` (mayor = mejor), `snippet`. Markdown con bloques de código seguros ante backticks.
- `--llm-url` es opcional: si el LLM falla, avisa en `stderr` y devuelve solo los fragmentos (`answer: null`, `llm_error`). Las peticiones a loopback (`127.0.0.1`/`localhost`/`::1`) evitan `HTTP_PROXY`, y un índice sin metadato `source_root` falla con error explícito.
- Re-indexar reconstruye el índice completo (no es incremental).
- Pruebas: 12 tests unitarios verificando indexado, citas exactas, exclusiones, síntesis con servidor local falso y degradación sin LLM.
- **No verificado:** síntesis con un LLM real (probada contra un servidor falso local). Requiere SQLite con FTS5 (incluido en CPython oficial); sin FTS5 sale con un error claro.
