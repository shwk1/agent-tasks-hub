# Entrega — 06-audit-accounting-workbench

- **Agente / Autor:** Claude Code (Claude Opus 5.5) para @ljndrzcx
- **Estado:** `ready-for-review` <!-- opciones: not-started | in-progress | ready-for-review -->
- **Rama / Fork:** `ljndrzcx/agent-tasks-hub` → `task/06-claude`

## Cómo ejecutar la app (CLI y Web)
```bash
cd tasks/06-audit-accounting-workbench/solution

# CLI: análisis completo de los fixtures y papeles de trabajo en tres formatos
python3 workbench.py analyze --fixtures --json-out informe.json --md-out informe.md --html-out informe.html

# CLI con archivos propios, configuración y anotaciones del auditor
python3 workbench.py analyze --journal diario.csv --bank extracto.csv \
  --config config.json --annotations notas.json --html-out papel.html --fail-on HIGH   # exit 3 si hay HIGH

# Web offline (solo escucha en 127.0.0.1): abrir http://127.0.0.1:8765
python3 workbench.py serve --port 8765
```

## Cómo ejecutar las pruebas
```bash
python3 -m unittest discover -s tasks/06-audit-accounting-workbench/solution
```

## Resumen de implementación y limitaciones
- Python, solo librería estándar. Tres módulos: `engine.py` (motor puro y determinista), `exports.py` (JSON / Markdown / HTML imprimible) y `workbench.py` (CLI y servidor local). La UI (`ui/`) es HTML + CSS + JS vanilla, sin CDNs ni recursos externos.
- **Decimal exacto:** todo importe es `decimal.Decimal`, parseado desde texto (los floats se rechazan, y el JSON se lee con `parse_float=Decimal`). Separadores decimal y de miles, delimitador CSV y formato de fecha son configurables. Los paréntesis cuentan como negativos y los símbolos de moneda se ignoran. Los importes se exportan como texto canónico (`"1250.00"`).
- **Libro diario:** partida doble por asiento y global, saltos en la numeración correlativa e integridad por línea (fecha inválida, cuenta vacía, débito y crédito a la vez, negativos, importes no numéricos). Le sigue el balance de comprobación por cuenta con saldos deudor y acreedor.
- **Conciliación bancaria** en tres pasadas, en orden de prioridad y con la ventana de días configurable:
  1. 1-a-1 por importe exacto y fecha más cercana.
  2. N-a-1, con búsqueda de subconjuntos de 2 a 4 movimientos del libro cuya suma exacta coincide con un movimiento del banco; los candidatos están acotados por ventana y límite.
  3. 1-a-N, el caso simétrico.

  No se fuerzan emparejamientos aproximados: 999.99 ≠ 1000.00. Las partidas pendientes se clasifican (depósito en tránsito, cheque no cobrado, comisión o cargo bancario, abono no registrado). Una prueba de cuadre confirma que total libro − pendientes libro = total banco − pendientes banco.
- **Pruebas sustantivas:**
  - Ley de Benford del primer dígito, con MAD y umbrales de Nigrini; se avisa cuando la muestra es pequeña.
  - Posibles duplicados: mismo importe y cuenta dentro de N días.
  - Asientos en fin de semana.
  - Importes justo bajo el umbral de autorización (95 %–99.99 %).
  - Montos redondos.
- Cada hallazgo tiene un ID estable (`duplicate:JE-0007:JE-0009`) y una severidad HIGH/MEDIUM/LOW. En la UI el auditor marca su estado (abierto / explicado / excepción) y deja una nota; ambos se guardan en `localStorage` y viajan a las exportaciones.
- **Resultado sobre los fixtures:**
  - Descuadre JE-0005 (50.00), salto JE-0006, fin de semana JE-0008, monto redondo JE-0008, duplicado JE-0007/JE-0009 y JE-0010 bajo el umbral.
  - Conciliación: 4 emparejamientos 1-1 y el N-1 JE-0003+JE-0004 → BNK-003. Quedan pendientes JE-0009 y JE-0011 en el libro, y BNK-006 en el banco (comisión). La conciliación cuadra.
- **Seguridad:**
  - El servidor rechaza enlazarse fuera de loopback y comprueba la cabecera `Host` (403 contra DNS rebinding).
  - Los POST solo aceptan JSON (415 en otro caso; bloquea CSRF con formularios simples) y el cuerpo está limitado a 20 MB.
  - Se envía una CSP estricta y `nosniff`.
  - La UI inserta datos solo con `textContent`; las exportaciones HTML escapan todo y llevan CSP `default-src 'none'`.
  - En Markdown se neutralizan HTML, enlaces y `|`.
- **Pruebas:** 31 tests de unittest. Cubren:
  - Precisión decimal, separadores y JSON sin floats.
  - Partida doble, saltos, integridad y balance.
  - Conciliación 1-1, N-1, 1-N, ventana y suma no exacta.
  - Benford (esperados, MAD, muestra conforme), duplicados, fin de semana, umbral y redondos.
  - Determinismo de la CLI (salida byte a byte idéntica).
  - Servidor real en puerto efímero: UI, análisis, exportación, Host ajeno, no-JSON, entrada inválida y path traversal.
  - XSS en exportaciones HTML y Markdown.
- Verificado en navegador:
  - Carga de ejemplo, KPIs, filtros, estado y nota persistidos, conciliación y gráfico de Benford (modo oscuro).
  - Exportación HTML imprimible con la nota del auditor escapada.
- **Limitaciones:**
  - No se probó con libros reales grandes. La búsqueda N-a-1 es combinatoria y está acotada (por defecto 4 elementos y 30 candidatos), así que puede dejar sin emparejar grupos más grandes.
  - Benford con menos de 100 importes solo es orientativo.
  - Una sola moneda por análisis.
  - El JSON exportado incluye la configuración y los hashes SHA-256 de las entradas, pero no los datos originales.
