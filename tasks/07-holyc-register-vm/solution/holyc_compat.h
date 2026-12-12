/* holyc_compat.h - runtime minimo que usa el codigo generado por hc2c.py.
 * Mapea los tipos y funciones de HolyC que usan los .HC a la libc. */
#ifndef HOLYC_COMPAT_H
#define HOLYC_COMPAT_H
#define __USE_MINGW_ANSI_STDIO 1
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>

#define U0 void
typedef long long I64;
typedef unsigned long long U64;
typedef unsigned char U8;
typedef unsigned char Bool;
#ifndef TRUE
#define TRUE 1
#define FALSE 0
#endif

#define Print(...)        printf(__VA_ARGS__)
#define StrPrint(d, ...)  sprintf((char *)(d), __VA_ARGS__)
#define MAlloc(n)         malloc((size_t)(n))
#define CAlloc(n)         calloc(1, (size_t)(n))
#define Free(p)           free(p)
#define MemSet(p, v, n)   memset((p), (v), (size_t)(n))
#define MemCpy(d, s, n)   memcpy((d), (s), (size_t)(n))
#define StrLen(s)         ((I64)strlen((const char *)(s)))
#define StrCmp(a, b)      strcmp((const char *)(a), (const char *)(b))
#define ToUpper(c)        toupper(c)

/* Equivalente a FileRead de HolyC: devuelve buffer terminado en NUL (o NULL). */
static U8 *FileRead(U8 *name, I64 *size)
{
  FILE *f = fopen((const char *)name, "rb");
  long n;
  U8 *b;
  if (!f) return NULL;
  fseek(f, 0, SEEK_END);
  n = ftell(f);
  fseek(f, 0, SEEK_SET);
  b = (U8 *)malloc((size_t)n + 1);
  if (!b) { fclose(f); return NULL; }
  n = (long)fread(b, 1, (size_t)n, f);
  b[n] = 0;
  fclose(f);
  if (size) *size = n;
  return b;
}

/* Argumentos de linea de comandos (HolyC no tiene argv) y punto de entrada. */
I64 ArgC;
U8 **ArgV;
I64 Main();
int main(int argc, char **argv)
{
  ArgC = argc;
  ArgV = (U8 **)argv;
  return (int)Main();
}
#endif
