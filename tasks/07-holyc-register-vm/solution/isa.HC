// isa.HC - ISA, codigos de error y estructuras de la VM de registros

#define NUM_REGS         16
#define STACK_MAX        1024
#define CALL_MAX         256
#define LBL_LEN          64
#define MAX_FIELDS       65536
#define MAX_OBJS         1048576
#define MAX_IDS          16777216
#define DEF_MAX_STEPS    1000000
#define DEF_GC_THRESHOLD 1024

// Handle de objeto = HANDLE_BASE | id (los enteros normales nunca lo igualan en los 32 bits altos)
#define HANDLE_BASE      0x4800000000000000
#define HANDLE_MASK      0x7FFFFFFF00000000

#define OP_HALT   0
#define OP_MOV    1
#define OP_ADD    2
#define OP_SUB    3
#define OP_MUL    4
#define OP_DIV    5
#define OP_MOD    6
#define OP_CMP    7
#define OP_JMP    8
#define OP_JEQ    9
#define OP_JNE    10
#define OP_JLT    11
#define OP_JGT    12
#define OP_JLE    13
#define OP_JGE    14
#define OP_CALL   15
#define OP_RET    16
#define OP_PUSH   17
#define OP_POP    18
#define OP_ALLOC  19
#define OP_SETF   20
#define OP_GETF   21
#define OP_GC     22
#define OP_OUT    23
#define OP_COUNT  24

#define ERR_NONE                 0
#define ERR_STEP_LIMIT           1
#define ERR_DIV_ZERO             2
#define ERR_STACK_OVERFLOW       3
#define ERR_STACK_UNDERFLOW      4
#define ERR_INVALID_HEAP_ACCESS  5
#define ERR_HEAP_FULL            6
#define ERR_ASM_SYNTAX           7
#define ERR_UNDEF_LABEL          8

U8 *op_names[OP_COUNT] = {"HALT", "MOV", "ADD", "SUB", "MUL", "DIV", "MOD", "CMP",
  "JMP", "JEQ", "JNE", "JLT", "JGT", "JLE", "JGE", "CALL", "RET", "PUSH", "POP",
  "ALLOC", "SETF", "GETF", "GC", "OUT"};

// Firma de operandos: R = registro, V = registro o inmediato, L = etiqueta
U8 *op_sigs[OP_COUNT] = {"", "RV", "RRR", "RRR", "RRR", "RRR", "RRR", "RR",
  "L", "L", "L", "L", "L", "L", "L", "L", "", "R", "R",
  "RV", "RVV", "RRV", "", "R"};

U8 *ErrName(I64 e)
{
  switch (e) {
    case ERR_STEP_LIMIT:          return "ERR_STEP_LIMIT";
    case ERR_DIV_ZERO:            return "ERR_DIV_ZERO";
    case ERR_STACK_OVERFLOW:      return "ERR_STACK_OVERFLOW";
    case ERR_STACK_UNDERFLOW:     return "ERR_STACK_UNDERFLOW";
    case ERR_INVALID_HEAP_ACCESS: return "ERR_INVALID_HEAP_ACCESS";
    case ERR_HEAP_FULL:           return "ERR_HEAP_FULL";
    case ERR_ASM_SYNTAX:          return "ERR_ASM_SYNTAX";
    case ERR_UNDEF_LABEL:         return "ERR_UNDEF_LABEL";
  }
  return "ERR_NONE";
}

class CInstr
{
  I64 op;
  I64 a;
  I64 b;
  I64 c;
  Bool kb;   // b es registro (TRUE) o inmediato
  Bool kc;   // c es registro (TRUE) o inmediato
  I64 line;
  U8 lbl[LBL_LEN];
};

class CLabel
{
  U8 name[LBL_LEN];
  I64 addr;
  I64 line;
};

class CHeapObj
{
  CHeapObj *next;
  I64 id;
  I64 n;
  Bool marked;
  I64 *f;
};

class CVM
{
  I64 r[NUM_REGS];
  I64 pc;
  I64 steps;
  I64 max_steps;
  Bool eq;
  Bool lt;
  Bool gt;
  Bool halted;
  Bool trace;
  I64 stack[STACK_MAX];
  I64 sp;
  I64 calls[CALL_MAX];
  I64 csp;
  CInstr *prog;
  I64 n_instr;
  CLabel *labels;
  I64 n_labels;
  CHeapObj *objs;
  CHeapObj **tab;
  I64 tab_cap;
  I64 next_id;
  I64 gc_threshold;
  I64 gc_next;
  I64 gc_runs;
  I64 objects_allocated;
  I64 objects_freed;
  I64 objects_live;
  I64 err;
  I64 err_line;
  U8 err_msg[128];
};
