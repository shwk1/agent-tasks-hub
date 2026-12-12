// vm.HC - Maquina virtual de 16 registros con flags, pilas, heap y trazas

I64 Opnd(CVM *vm, Bool isreg, I64 v)
{
  if (isreg) return vm->r[v];
  return v;
}

U0 VmInit(CVM *vm, I64 max_steps, I64 gc_threshold)
{
  MemSet(vm, 0, sizeof(CVM));
  if (gc_threshold < 1) gc_threshold = 1;
  vm->max_steps = max_steps;
  vm->gc_threshold = gc_threshold;
  vm->gc_next = gc_threshold;
  vm->next_id = 1;
}

U0 VmStep(CVM *vm)
{
  CInstr *ins;
  CHeapObj *o;
  I64 x, y, z;
  Bool take;
  if (vm->pc >= vm->n_instr) { vm->halted = TRUE; return; }   // fin del programa
  ins = &vm->prog[vm->pc];
  if (vm->steps >= vm->max_steps) {
    vm->err = ERR_STEP_LIMIT;
    vm->err_line = ins->line;
    vm->halted = TRUE;
    return;
  }
  vm->steps++;
  if (vm->trace)
    "TRACE step=%d pc=%d line=%d op=%s\n", vm->steps, vm->pc, ins->line, op_names[ins->op];
  vm->pc++;
  switch (ins->op) {
    case OP_HALT:
      vm->halted = TRUE;
      break;
    case OP_MOV:
      vm->r[ins->a] = Opnd(vm, ins->kb, ins->b);
      break;
    case OP_ADD...OP_MOD:
      x = vm->r[ins->b];
      y = vm->r[ins->c];
      if (ins->op == OP_ADD) z = x + y;
      else if (ins->op == OP_SUB) z = x - y;
      else if (ins->op == OP_MUL) z = x * y;
      else if (y == 0) { vm->err = ERR_DIV_ZERO; break; }
      else if (y == -1) {   // evita el trap de I64_MIN / -1
        if (ins->op == OP_DIV) z = 0 - x;
        else z = 0;
      }
      else if (ins->op == OP_DIV) z = x / y;
      else z = x % y;
      vm->r[ins->a] = z;
      break;
    case OP_CMP:
      x = vm->r[ins->a];
      y = vm->r[ins->b];
      vm->eq = x == y;
      vm->lt = x < y;
      vm->gt = x > y;
      break;
    case OP_JMP...OP_JGE:
      take = TRUE;
      if (ins->op == OP_JEQ) take = vm->eq;
      else if (ins->op == OP_JNE) take = !vm->eq;
      else if (ins->op == OP_JLT) take = vm->lt;
      else if (ins->op == OP_JGT) take = vm->gt;
      else if (ins->op == OP_JLE) take = vm->eq || vm->lt;
      else if (ins->op == OP_JGE) take = vm->eq || vm->gt;
      if (take) vm->pc = ins->a;
      break;
    case OP_CALL:
      if (vm->csp >= CALL_MAX) { vm->err = ERR_STACK_OVERFLOW; break; }
      vm->calls[vm->csp] = vm->pc;
      vm->csp++;
      vm->pc = ins->a;
      break;
    case OP_RET:
      if (vm->csp <= 0) { vm->err = ERR_STACK_UNDERFLOW; break; }
      vm->csp--;
      vm->pc = vm->calls[vm->csp];
      break;
    case OP_PUSH:
      if (vm->sp >= STACK_MAX) { vm->err = ERR_STACK_OVERFLOW; break; }
      vm->stack[vm->sp] = vm->r[ins->a];
      vm->sp++;
      break;
    case OP_POP:
      if (vm->sp <= 0) { vm->err = ERR_STACK_UNDERFLOW; break; }
      vm->sp--;
      vm->r[ins->a] = vm->stack[vm->sp];
      break;
    case OP_ALLOC:
      x = HeapAlloc(vm, Opnd(vm, ins->kb, ins->b));
      if (x) vm->r[ins->a] = x;
      break;
    case OP_SETF:
      o = HeapObj(vm, vm->r[ins->a]);
      x = Opnd(vm, ins->kb, ins->b);
      if (!o || !(0 <= x < o->n)) { vm->err = ERR_INVALID_HEAP_ACCESS; break; }
      o->f[x] = Opnd(vm, ins->kc, ins->c);
      break;
    case OP_GETF:
      o = HeapObj(vm, vm->r[ins->b]);
      x = Opnd(vm, ins->kc, ins->c);
      if (!o || !(0 <= x < o->n)) { vm->err = ERR_INVALID_HEAP_ACCESS; break; }
      vm->r[ins->a] = o->f[x];
      break;
    case OP_GC:
      GcCollect(vm);
      break;
    case OP_OUT:
      "%d\n", vm->r[ins->a];
      break;
  }
  if (vm->err) {
    vm->err_line = ins->line;
    StrPrint(vm->err_msg, "runtime error at pc=%d", vm->pc - 1);
    vm->halted = TRUE;
  }
}

U0 VmRun(CVM *vm)
{
  while (!vm->halted) VmStep(vm);
}

U0 VmPrintStats(CVM *vm)
{
  I64 i;
  "STATS cycles=%d gc_runs=%d objects_allocated=%d objects_freed=%d objects_live=%d\n",
    vm->steps, vm->gc_runs, vm->objects_allocated, vm->objects_freed, vm->objects_live;
  "REGS";
  for (i = 0; i < NUM_REGS; i++)
    " R%d=%d", i, vm->r[i];
  "\n";
}
