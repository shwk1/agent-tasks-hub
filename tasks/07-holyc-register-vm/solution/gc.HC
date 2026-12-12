// gc.HC - Heap de objetos y recolector Mark-and-Sweep (mark iterativo con pila gris: seguro ante ciclos)

Bool IsHandle(I64 v) { return (v & HANDLE_MASK) == HANDLE_BASE; }

// Objeto vivo de un handle, o NULL si no es handle / esta liberado / no existe
CHeapObj *HeapObj(CVM *vm, I64 v)
{
  I64 id;
  if (!IsHandle(v)) return NULL;
  id = v & 0xFFFFFFFF;
  if (0 < id < vm->next_id) return vm->tab[id];
  return NULL;
}

// Marca el objeto alcanzable desde v (si lo hay) y lo apila; devuelve el nuevo tope
I64 GcMark(CVM *vm, I64 v, CHeapObj **gray, I64 top)
{
  CHeapObj *o = HeapObj(vm, v);
  if (o && !o->marked) {
    o->marked = TRUE;
    gray[top] = o;
    top++;
  }
  return top;
}

U0 GcCollect(CVM *vm)
{
  CHeapObj **gray;
  CHeapObj *o, *prev, *nx;
  I64 top = 0, i;
  // cada objeto se apila una sola vez (se marca al apilar): cota = objetos vivos
  gray = MAlloc((vm->objects_live + 1) * sizeof(CHeapObj *));
  if (!gray) { vm->err = ERR_HEAP_FULL; return; }
  for (i = 0; i < NUM_REGS; i++) top = GcMark(vm, vm->r[i], gray, top);
  for (i = 0; i < vm->sp; i++) top = GcMark(vm, vm->stack[i], gray, top);
  while (top > 0) {
    top--;
    o = gray[top];
    for (i = 0; i < o->n; i++) top = GcMark(vm, o->f[i], gray, top);
  }
  Free(gray);
  prev = NULL;
  o = vm->objs;
  while (o) {
    nx = o->next;
    if (o->marked) {
      o->marked = FALSE;
      prev = o;
    } else {
      if (prev) prev->next = nx;
      else vm->objs = nx;
      vm->tab[o->id] = NULL;
      Free(o->f);
      Free(o);
      vm->objects_freed++;
      vm->objects_live--;
    }
    o = nx;
  }
  vm->gc_runs++;
  vm->gc_next = vm->objects_live + vm->gc_threshold;
}

// Reserva un objeto de n campos en 0; devuelve su handle o 0 (con vm->err) si falla
I64 HeapAlloc(CVM *vm, I64 n)
{
  CHeapObj *o;
  CHeapObj **nt;
  I64 cap;
  if (!(0 <= n <= MAX_FIELDS)) { vm->err = ERR_INVALID_HEAP_ACCESS; return 0; }
  if (vm->objects_live >= vm->gc_next) GcCollect(vm);   // GC automatico por umbral
  if (vm->objects_live >= MAX_OBJS || vm->next_id >= MAX_IDS) { vm->err = ERR_HEAP_FULL; return 0; }
  if (vm->next_id >= vm->tab_cap) {
    cap = vm->tab_cap * 2;
    if (cap < 64) cap = 64;
    nt = CAlloc(cap * sizeof(CHeapObj *));
    if (!nt) { vm->err = ERR_HEAP_FULL; return 0; }
    if (vm->tab) {
      MemCpy(nt, vm->tab, vm->tab_cap * sizeof(CHeapObj *));
      Free(vm->tab);
    }
    vm->tab = nt;
    vm->tab_cap = cap;
  }
  o = CAlloc(sizeof(CHeapObj));
  if (!o) { vm->err = ERR_HEAP_FULL; return 0; }
  o->f = CAlloc((n + 1) * sizeof(I64));
  if (!o->f) { Free(o); vm->err = ERR_HEAP_FULL; return 0; }
  o->id = vm->next_id;
  vm->next_id++;
  o->n = n;
  o->next = vm->objs;
  vm->objs = o;
  vm->tab[o->id] = o;
  vm->objects_allocated++;
  vm->objects_live++;
  return HANDLE_BASE | o->id;
}

U0 HeapFreeAll(CVM *vm)
{
  CHeapObj *o = vm->objs, *nx;
  while (o) {
    nx = o->next;
    Free(o->f);
    Free(o);
    o = nx;
  }
  vm->objs = NULL;
  Free(vm->tab);
  vm->tab = NULL;
}
