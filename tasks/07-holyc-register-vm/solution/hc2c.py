#!/usr/bin/env python3
"""Adaptador minimo HolyC -> C.

Traduce solo los constructos HolyC que usan los .HC de esta carpeta:
  * #include "x.HC"            -> se expande en linea (una sola vez)
  * class X { ... };           -> struct X { ... };  (+ typedef hacia adelante)
  * "fmt", args;               -> Print("fmt", args);   (string implicito)
  * %d en strings              -> %lld  (I64 de 64 bits)
  * a <= b < c  (rango)        -> (a <= b && b < c)
  * case A...B:                -> case A ... B:  (extension GNU)
Tipos y funciones de runtime (I64, MAlloc, Print...) viven en holyc_compat.h.
Limites: los operandos del rango deben ser identificadores, numeros, 'c' o a->b;
no se soportan argumentos por defecto, ni llamadas sin parentesis, ni '?:'.
Si hcc esta en PATH, build() lo usa primero; si falla, cae al adaptador + gcc/cc.
"""
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
INCLUDE_RE = re.compile(r'^\s*#include\s+"([^"]+)"\s*$')
CLASS_RE = re.compile(r"^class\s+(\w+)\b")
STR_RE = re.compile(r'"(?:[^"\\]|\\.)*"')
FMT_RE = re.compile(r"%(-?\d*)d")
OPD = r"(?:'(?:\\.|[^'\\])'|-?\w+(?:(?:->|\.)\w+)*)"
CHAIN_RE = re.compile(
    rf"(?<![\w.>'])(?<![-+*/%&|^] )({OPD}) (<=|<) ({OPD}) (<=|<) ({OPD})(?![\w.'])"
)
CASE_RE = re.compile(r"^(\s*case\s+\w+)\.\.\.(\w+\s*:)")


def translate_line(line, state):
    """state = {'prev': ultimo caracter de la linea previa, 'open': string implicito multilinea}."""
    s = line.strip()
    indent = line[: len(line) - len(line.lstrip())]
    if state["open"]:
        state["open"] = not s.endswith(";")
        line = f"{indent}{s[:-1]});" if s.endswith(";") else line
    elif s.startswith('"') and state["prev"] in ("", ";", "{", "}", ")", ":"):  # string implicito
        state["open"] = not s.endswith(";")
        line = f"{indent}Print({s[:-1]});" if s.endswith(";") else f"{indent}Print({s}"
    if s and not s.startswith("//"):
        state["prev"] = s[-1]
    line = STR_RE.sub(lambda m: FMT_RE.sub(r"%\1lld", m.group(0)), line)
    prev = None
    while prev != line:
        prev = line
        line = CHAIN_RE.sub(r"(\1 \2 \3 && \3 \4 \5)", line)
    line = CASE_RE.sub(r"\1 ... \2", line)
    return CLASS_RE.sub(r"struct \1", line)


def _collect(path, seen, out):
    path = os.path.abspath(path)
    if path in seen:
        return
    seen.add(path)
    with open(path, encoding="utf-8") as fh:
        for line in fh.read().splitlines():
            m = INCLUDE_RE.match(line)
            if m:
                _collect(os.path.join(os.path.dirname(path), m.group(1)), seen, out)
            else:
                out.append(line)


def hc_to_c(main_hc):
    """Devuelve el codigo C generado a partir de main_hc (con sus #include)."""
    lines = []
    _collect(main_hc, set(), lines)
    classes = [m.group(1) for ln in lines if (m := CLASS_RE.match(ln))]
    head = ['#include "holyc_compat.h"'] + [f"typedef struct {c} {c};" for c in classes]
    state = {"prev": "", "open": False}
    return "\n".join(head + [translate_line(ln, state) for ln in lines]) + "\n"


def exe_name(base):
    return base + (".exe" if os.name == "nt" else "")


def find_cc():
    for cand in (os.environ.get("CC"), "gcc", "cc", "clang"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    return None


def build(main_hc, out_exe, prefer_hcc=True):
    """Compila main_hc a out_exe. Devuelve 'hcc' o 'hc2c+<cc>'. RuntimeError si no hay compilador."""
    hcc = shutil.which("hcc") if prefer_hcc else None
    if hcc:
        r = subprocess.run([hcc, main_hc, "-o", out_exe], capture_output=True, text=True)
        if r.returncode == 0 and os.path.exists(out_exe):
            return "hcc"
    cc = find_cc()
    if not cc:
        raise RuntimeError("no hay compilador C (gcc/cc/clang) ni hcc en PATH")
    c_path = os.path.splitext(out_exe)[0] + ".c"  # junto al binario (tempdir en los tests)
    with open(c_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(hc_to_c(main_hc))
    r = subprocess.run(
        [cc, "-O1", "-fwrapv", "-w", "-std=gnu11", "-I", HERE, c_path, "-o", out_exe],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"fallo la compilacion:\n{r.stderr}")
    return "hc2c+" + os.path.basename(cc)


def main(argv):
    if len(argv) >= 2 and argv[0] == "--emit-c":
        sys.stdout.write(hc_to_c(argv[1]))
        return 0
    if len(argv) != 3 or argv[1] != "-o":
        print("uso: hc2c.py main.HC -o salida | hc2c.py --emit-c main.HC", file=sys.stderr)
        return 3
    print("compilado con", build(argv[0], argv[2]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
