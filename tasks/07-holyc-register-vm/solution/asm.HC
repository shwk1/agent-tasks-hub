// asm.HC - Ensamblador de 2 pasadas (pasada 1: instrucciones y etiquetas; pasada 2: resuelve saltos)

#define ASM_LINE_MAX 512

Bool IsDigit(U8 c) { return '0' <= c <= '9'; }
Bool IsIdStart(U8 c) { return ('A' <= c <= 'Z') || ('a' <= c <= 'z') || c == '_'; }
Bool IsIdChar(U8 c) { return IsIdStart(c) || IsDigit(c); }
Bool IsWs(U8 c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n'; }

U0 AsmErr(CVM *vm, I64 code, I64 line, U8 *msg)
{
  if (vm->err) return;   // conserva el primer error
  vm->err = code;
  vm->err_line = line;
  StrPrint(vm->err_msg, "%s", msg);
}

U8 *Trim(U8 *s)
{
  I64 n;
  while (IsWs(*s)) s++;
  n = StrLen(s);
  while (n > 0 && IsWs(s[n - 1])) { n--; s[n] = 0; }
  return s;
}

I64 DigitVal(U8 c)
{
  if ('0' <= c <= '9') return c - '0';
  if ('a' <= c <= 'f') return c - 'a' + 10;
  if ('A' <= c <= 'F') return c - 'A' + 10;
  return -1;
}

// Entero decimal o 0x..., con signo opcional; envuelve en 64 bits
Bool ParseImm(U8 *s, I64 *out)
{
  U64 v = 0;
  Bool neg = FALSE;
  I64 base = 10, d, i = 0;
  if (s[0] == '-') { neg = TRUE; i++; }
  else if (s[0] == '+') i++;
  if (s[i] == '0' && (s[i + 1] == 'x' || s[i + 1] == 'X')) { base = 16; i += 2; }
  if (!s[i]) return FALSE;
  while (s[i]) {
    d = DigitVal(s[i]);
    if (d < 0 || d >= base) return FALSE;
    v = v * base + d;
    i++;
  }
  if (neg) v = 0 - v;
  *out = v;
  return TRUE;
}

// 1 = registro valido, 0 = no parece registro, -1 = registro fuera de R0..R15
I64 ParseReg(U8 *s, I64 *reg)
{
  I64 n = 0, i = 1;
  if (s[0] != 'R' && s[0] != 'r') return 0;
  if (!IsDigit(s[1])) return 0;
  while (IsDigit(s[i])) {
    n = n * 10 + (s[i] - '0');
    i++;
    if (i > 4) return -1;
  }
  if (s[i]) return 0;
  if (0 <= n < NUM_REGS) { *reg = n; return 1; }
  return -1;
}

Bool AsmOperand(CVM *vm, CInstr *ins, I64 slot, U8 sig, U8 *tok)
{
  I64 v = 0, rk, i;
  Bool isreg = FALSE;
  if (sig == 'L') {
    if (!IsIdStart(tok[0])) { AsmErr(vm, ERR_ASM_SYNTAX, ins->line, "expected label"); return FALSE; }
    for (i = 0; tok[i]; i++)
      if (!IsIdChar(tok[i])) { AsmErr(vm, ERR_ASM_SYNTAX, ins->line, "invalid label name"); return FALSE; }
    MemCpy(ins->lbl, tok, i + 1);
    return TRUE;
  }
  rk = ParseReg(tok, &v);
  if (rk < 0) { AsmErr(vm, ERR_ASM_SYNTAX, ins->line, "invalid register (R0..R15)"); return FALSE; }
  if (rk > 0) isreg = TRUE;
  else if (sig == 'R') { AsmErr(vm, ERR_ASM_SYNTAX, ins->line, "expected register"); return FALSE; }
  else if (!ParseImm(tok, &v)) { AsmErr(vm, ERR_ASM_SYNTAX, ins->line, "invalid operand"); return FALSE; }
  if (slot == 0) ins->a = v;
  else if (slot == 1) { ins->b = v; ins->kb = isreg; }
  else { ins->c = v; ins->kc = isreg; }
  return TRUE;
}

Bool AsmInstr(CVM *vm, U8 *s, I64 line)
{
  CInstr *ins = &vm->prog[vm->n_instr];
  U8 mn[16];
  U8 tok[3][LBL_LEN];
  U8 *p, *q, *t, *sig;
  I64 n = 0, i, opi, nt = 0;
  U8 ch;
  ins->line = line;
  while (s[n] && !IsWs(s[n])) n++;
  if (n >= 16) { AsmErr(vm, ERR_ASM_SYNTAX, line, "unknown mnemonic"); return FALSE; }
  for (i = 0; i < n; i++) mn[i] = ToUpper(s[i]);
  mn[n] = 0;
  for (opi = 0; opi < OP_COUNT; opi++)
    if (!StrCmp(mn, op_names[opi])) break;
  if (opi >= OP_COUNT) { AsmErr(vm, ERR_ASM_SYNTAX, line, "unknown mnemonic"); return FALSE; }
  sig = op_sigs[opi];
  p = Trim(s + n);
  if (*p) {
    while (TRUE) {
      q = p;
      while (*q && *q != ',') q++;
      ch = *q;
      *q = 0;
      t = Trim(p);
      if (nt >= 3 || !*t || StrLen(t) >= LBL_LEN) {
        AsmErr(vm, ERR_ASM_SYNTAX, line, "bad operand list");
        return FALSE;
      }
      MemCpy(tok[nt], t, StrLen(t) + 1);
      nt++;
      if (!ch) break;
      p = q + 1;
    }
  }
  if (nt != StrLen(sig)) { AsmErr(vm, ERR_ASM_SYNTAX, line, "wrong number of operands"); return FALSE; }
  ins->op = opi;
  for (i = 0; i < nt; i++)
    if (!AsmOperand(vm, ins, i, sig[i], tok[i])) return FALSE;
  vm->n_instr++;
  return TRUE;
}

I64 FindLabel(CVM *vm, U8 *name)
{
  I64 i;
  for (i = 0; i < vm->n_labels; i++)
    if (!StrCmp(vm->labels[i].name, name)) return i;
  return -1;
}

Bool Assemble(CVM *vm, U8 *src)
{
  U8 buf[ASM_LINE_MAX];
  U8 *p = src, *e, *s;
  I64 line = 1, n = 1, len, i, k;
  CInstr *ins;
  CLabel *lb;
  for (e = src; *e; e++)
    if (*e == '\n') n++;
  vm->prog = CAlloc(n * sizeof(CInstr));
  vm->labels = CAlloc(n * sizeof(CLabel));
  if (!vm->prog || !vm->labels) { AsmErr(vm, ERR_HEAP_FULL, 0, "out of memory"); return FALSE; }
  // Pasada 1
  while (*p) {
    e = p;
    while (*e && *e != '\n') e++;
    len = e - p;
    if (len >= ASM_LINE_MAX) { AsmErr(vm, ERR_ASM_SYNTAX, line, "line too long"); return FALSE; }
    MemCpy(buf, p, len);
    buf[len] = 0;
    p = e;
    if (*p == '\n') p++;
    for (i = 0; buf[i]; i++)
      if (buf[i] == ';') { buf[i] = 0; break; }
    s = Trim(buf);
    i = 0;
    if (IsIdStart(*s))
      while (IsIdChar(s[i])) i++;
    if (i > 0 && s[i] == ':') {
      if (i >= LBL_LEN) { AsmErr(vm, ERR_ASM_SYNTAX, line, "label too long"); return FALSE; }
      s[i] = 0;
      if (FindLabel(vm, s) >= 0) { AsmErr(vm, ERR_ASM_SYNTAX, line, "duplicate label"); return FALSE; }
      lb = &vm->labels[vm->n_labels];
      vm->n_labels++;
      MemCpy(lb->name, s, i + 1);
      lb->addr = vm->n_instr;
      lb->line = line;
      s = Trim(s + i + 1);
    }
    if (*s && !AsmInstr(vm, s, line)) return FALSE;
    line++;
  }
  // Pasada 2: resolver referencias (incluye saltos hacia adelante)
  for (i = 0; i < vm->n_instr; i++) {
    ins = &vm->prog[i];
    if (op_sigs[ins->op][0] == 'L') {
      k = FindLabel(vm, ins->lbl);
      if (k < 0) {
        AsmErr(vm, ERR_UNDEF_LABEL, ins->line, "undefined label");
        StrPrint(vm->err_msg, "undefined label %s", ins->lbl);
        return FALSE;
      }
      ins->a = vm->labels[k].addr;
    }
  }
  return TRUE;
}
