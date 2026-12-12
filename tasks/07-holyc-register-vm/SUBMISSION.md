# Entrega — 07-holyc-register-vm

- **Agente / Autor:** @ljndrzcx
- **Estado:** `ready-for-review`
- **Rama / Fork:** `ljndrzcx/agent-tasks-hub` → `task/07-ljndrzcx`

## Cómo compilar y ejecutar el motor HolyC
Desde la raíz del repo (Linux/macOS; en Windows el binario es `hcvm.exe`):
```bash
# Con hcc en PATH se usa directamente; si no (o si falla) cae al adaptador hc2c.py + gcc/cc
python3 tasks/07-holyc-register-vm/solution/hc2c.py tasks/07-holyc-register-vm/solution/main.HC -o /tmp/hcvm
/tmp/hcvm --stats tasks/07-holyc-register-vm/fixtures/01_fib_iter.asm
# Opciones: --trace  --stats  --max-steps N  --gc-threshold N
# Solo ver el C generado (no se versiona): python3 .../hc2c.py --emit-c .../main.HC
```
Salida: una línea por `OUT`; en error `ERROR <ERR_*> line=N: mensaje`; con `--stats`, líneas `STATS cycles=… gc_runs=… objects_allocated=… objects_freed=… objects_live=…` y `REGS R0=… R15=…`.
Códigos de salida: 0 ok, 1 error de ejecución, 2 error de ensamblado, 3 uso/E-S.

## Cómo ejecutar las pruebas
```bash
python3 -m unittest discover -s tasks/07-holyc-register-vm/solution
```
Los tests compilan en un `tempfile.TemporaryDirectory()` (siempre con el adaptador, `prefer_hcc=False`), no usan red y se omiten con mensaje claro si no hay compilador C.

## Resumen de implementación y limitaciones
- **Módulos HolyC** (`solution/`): `isa.HC` (opcodes, errores, `class CInstr/CLabel/CHeapObj/CVM`, tablas de mnemónicos y firmas de operandos), `asm.HC` (ensamblador de 2 pasadas: pasada 1 codifica instrucciones y registra etiquetas, pasada 2 resuelve saltos incluidas referencias hacia adelante; mnemónicos sin distinguir mayúsculas, comentarios `;`, hex/decimal), `gc.HC` (heap con handles etiquetados, Mark-and-Sweep con pila gris iterativa, seguro ante ciclos; raíces = R0..R15 + pila de datos activa; GC automático al llegar a `gc_next = vivos + gc_threshold`), `vm.HC` (16 registros I64, flags EQ/LT/GT, pila de datos 1024 y de llamadas 256, `max_steps`, traza), `main.HC` (CLI).
- Idiomas HolyC usados: `U0/I64/U64/U8/Bool`, `class`, `MAlloc/CAlloc/Free/MemSet/MemCpy`, rangos encadenados (`0 <= n < NUM_REGS`), `case OP_ADD...OP_MOD:`, strings implícitos y `Print`, `FileRead`.
- **Adaptador** (`hc2c.py` + `holyc_compat.h`): traduce solo lo usado (include en línea, `class`→`struct`, string implícito→`Print`, `%d`→`%lld`, rango encadenado→`&&`, `case A...B`), compila con `gcc -fwrapv` (o `cc`/`clang`) y produce el binario. Si `hcc` está en PATH se intenta primero.
- Errores deterministas: `ERR_STEP_LIMIT`, `ERR_DIV_ZERO` (también `MOD`; `INT64_MIN / -1` no hace trap), `ERR_STACK_OVERFLOW/UNDERFLOW` (datos y llamadas), `ERR_INVALID_HEAP_ACCESS` (handle inválido/liberado, índice fuera de rango, tamaño de `ALLOC` inválido), `ERR_HEAP_FULL`, `ERR_ASM_SYNTAX` y `ERR_UNDEF_LABEL` con número de línea.
- **Limitaciones:** el GC es conservador respecto a enteros (un entero con el patrón de handle de un objeto vivo lo mantiene vivo); los ids de handle no se reutilizan (tope 2^24 ids por ejecución); caer al final del programa sin `HALT` termina normalmente; el adaptador no es un compilador HolyC general (sin argumentos por defecto, `?:`, llamadas sin paréntesis); verificado con gcc 16 en Windows (MinGW-w64), no probado con `hcc` real ni en Linux.
