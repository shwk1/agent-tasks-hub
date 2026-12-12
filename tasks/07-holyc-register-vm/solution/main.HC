// main.HC - Punto de entrada: hcvm [--trace] [--stats] [--max-steps N] [--gc-threshold N] programa.asm
// Salida: lineas de OUT; en error "ERROR <codigo> line=N: msg". Exit: 0 ok, 1 error de ejecucion,
// 2 error de ensamblado, 3 uso/E-S.
#include "isa.HC"
#include "asm.HC"
#include "gc.HC"
#include "vm.HC"

I64 Usage()
{
  "usage: hcvm [--trace] [--stats] [--max-steps N] [--gc-threshold N] program.asm\n";
  return 3;
}

I64 Main()
{
  CVM *vm;
  U8 *src, *path = NULL;
  I64 size, i, rc, max_steps = DEF_MAX_STEPS, thr = DEF_GC_THRESHOLD;
  Bool trace = FALSE, stats = FALSE;
  for (i = 1; i < ArgC; i++) {
    if (!StrCmp(ArgV[i], "--trace")) trace = TRUE;
    else if (!StrCmp(ArgV[i], "--stats")) stats = TRUE;
    else if (!StrCmp(ArgV[i], "--max-steps")) {
      i++;
      if (i >= ArgC || !ParseImm(ArgV[i], &max_steps)) return Usage();
    } else if (!StrCmp(ArgV[i], "--gc-threshold")) {
      i++;
      if (i >= ArgC || !ParseImm(ArgV[i], &thr)) return Usage();
    } else if (!path) path = ArgV[i];
    else return Usage();
  }
  if (!path) return Usage();
  src = FileRead(path, &size);
  if (!src) {
    "ERROR cannot read %s\n", path;
    return 3;
  }
  vm = CAlloc(sizeof(CVM));
  VmInit(vm, max_steps, thr);
  vm->trace = trace;
  rc = 0;
  if (Assemble(vm, src)) {
    VmRun(vm);
    if (vm->err) rc = 1;
  } else rc = 2;
  if (vm->err)
    "ERROR %s line=%d: %s\n", ErrName(vm->err), vm->err_line, vm->err_msg;
  if (stats && rc != 2) VmPrintStats(vm);
  HeapFreeAll(vm);
  Free(vm->prog);
  Free(vm->labels);
  Free(vm);
  Free(src);
  return rc;
}
