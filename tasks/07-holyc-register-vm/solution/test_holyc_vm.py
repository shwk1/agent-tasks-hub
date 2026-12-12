"""Tests de la VM HolyC: sintaxis de los .HC, adaptador hc2c y ejecucion real del binario compilado."""
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "..", "fixtures")
sys.path.insert(0, HERE)
import hc2c  # noqa: E402

HC_FILES = ["isa.HC", "asm.HC", "gc.HC", "vm.HC", "main.HC"]


def read_hc():
    out = {}
    for name in HC_FILES:
        with open(os.path.join(HERE, name), encoding="utf-8") as fh:
            out[name] = fh.read()
    return out


class TestHolyCSyntax(unittest.TestCase):
    def setUp(self):
        self.src = read_hc()
        self.all = "\n".join(self.src.values())

    def test_holyc_idioms_present(self):
        for pat in [
            r"\bclass CVM\b", r"\bclass CHeapObj\b", r"\bclass CInstr\b", r"\bclass CLabel\b",
            r"\bU0 \w+\(", r"\bI64\b", r"\bU64\b", r"\bU8\b", r"\bBool\b",
            r"\bMAlloc\(", r"\bCAlloc\(", r"\bFree\(", r"\bMemSet\(", r"\bMemCpy\(",
            r"\b0 <= \w+ < NUM_REGS\b",                  # rango encadenado
            r"case OP_ADD\.\.\.OP_MOD:", r"case OP_JMP\.\.\.OP_JGE:",   # case con rango
            r'^\s*"[^"\n]*%d[^"\n]*", .*;$',             # string implicito
        ]:
            self.assertRegex(self.all, re.compile(pat, re.M), pat)

    def test_no_c_leftovers(self):
        banned = [r"#include\s*<", r"\bprintf\s*\(", r"\bint\s+main\b", r"\bmalloc\s*\(",
                  r"\bfree\s*\(", r"\btypedef\b", r"\bstruct\b", r"\bvoid\b", r"\bunsigned\b",
                  r"\blong long\b", r"\bstdio\b", r"\bsizeof\s*\(\s*int\b"]
        for name, text in self.src.items():
            code = re.sub(r"//.*", "", text)
            for pat in banned:
                self.assertIsNone(re.search(pat, code), f"{name}: construccion C prohibida {pat}")

    def test_modules_have_real_logic(self):
        self.assertIn("Assemble(", self.src["asm.HC"])
        self.assertIn("GcCollect(", self.src["gc.HC"])
        self.assertIn("VmStep(", self.src["vm.HC"])
        self.assertIn("Main()", self.src["main.HC"])


class TestAdapter(unittest.TestCase):
    def tr(self, line, state=None):
        return hc2c.translate_line(line, state or {"prev": ";", "open": False})

    def test_chained_range(self):
        self.assertEqual(self.tr("if (0 <= n < NUM_REGS) x;"), "if ((0 <= n && n < NUM_REGS)) x;")
        self.assertEqual(self.tr("if (!(0 <= x <= o->n)) y;"), "if (!((0 <= x && x <= o->n))) y;")
        self.assertEqual(self.tr("return 'a' <= c <= 'f';"), "return ('a' <= c && c <= 'f');")
        self.assertEqual(self.tr("if (a < b) x;"), "if (a < b) x;")

    def test_case_range_and_class(self):
        self.assertEqual(self.tr("    case OP_ADD...OP_MOD:"), "    case OP_ADD ... OP_MOD:")
        self.assertEqual(self.tr("class CVM"), "struct CVM")

    def test_implicit_string(self):
        self.assertEqual(self.tr('"%d\\n", x;'), 'Print("%lld\\n", x);')
        st = {"prev": ";", "open": False}
        self.assertEqual(self.tr('"a=%d "', st), 'Print("a=%lld "')
        self.assertEqual(self.tr("  v, w;", st), "  v, w);")
        # no confunde filas de un inicializador con strings implicitos
        self.assertEqual(self.tr('"RV", "R"};', {"prev": ",", "open": False}), '"RV", "R"};')

    def test_includes_expanded_once(self):
        c = hc2c.hc_to_c(os.path.join(HERE, "main.HC"))
        self.assertNotIn("#include \"isa.HC\"", c)
        self.assertEqual(c.count("typedef struct CVM CVM;"), 1)
        self.assertEqual(c.count("I64 HeapAlloc("), 1)


@unittest.skipUnless(hc2c.find_cc() or hc2c.shutil.which("hcc"), "sin compilador C (gcc/cc/clang): se omiten los tests de ejecucion")
class TestVM(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.exe = hc2c.exe_name(os.path.join(cls._tmp.name, "hcvm"))
        # prefer_hcc=False: los tests ejercitan siempre el adaptador determinista
        hc2c.build(os.path.join(HERE, "main.HC"), cls.exe, prefer_hcc=False)

    def run_asm(self, text=None, fixture=None, *args):
        path = os.path.join(FIXTURES, fixture) if fixture else os.path.join(self._tmp.name, "t.asm")
        if text is not None:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        p = subprocess.run([self.exe, *args, path], capture_output=True, text=True, timeout=60)
        lines = p.stdout.splitlines()
        outs = [ln for ln in lines if re.fullmatch(r"-?\d+", ln)]
        stats = {}
        for ln in lines:
            if ln.startswith("STATS"):
                stats = {k: int(v) for k, v in re.findall(r"(\w+)=(-?\d+)", ln)}
        return p, outs, stats

    def assert_err(self, text, code, line=None, rc=1, *args):
        p, _, _ = self.run_asm(text, None, *args)
        self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        self.assertRegex(p.stdout, rf"ERROR {code} line={line if line else r'\d+'}:")
        return p

    # --- fixtures ---
    def test_fixture_01_fib(self):
        p, outs, stats = self.run_asm(fixture="01_fib_iter.asm")
        self.assertEqual((p.returncode, outs), (0, ["6765"]))

    def test_fixture_02_gc_cycles(self):
        p, outs, stats = self.run_asm(None, "02_gc_cycles.asm", "--stats")
        self.assertEqual(outs[:3], ["111", "222", "333"])
        self.assertGreaterEqual(stats["objects_freed"], 3)
        self.assertEqual(stats["objects_live"], 3)
        self.assertEqual(stats["gc_runs"], 1)

    def test_fixture_03_sort(self):
        p, outs, _ = self.run_asm(fixture="03_sort_array.asm")
        self.assertEqual(outs, ["3", "7", "11", "19", "25", "42"])

    def test_fixture_04_div_zero(self):
        p, outs, stats = self.run_asm(None, "04_error_cases.asm", "--stats")
        self.assertEqual(p.returncode, 1)  # error limpio, no senal/segfault
        self.assertIn("ERROR ERR_DIV_ZERO line=6", p.stdout)
        self.assertEqual(outs, [])
        self.assertEqual(stats["cycles"], 3)

    # --- ensamblador ---
    def test_case_insensitive_comments_label_same_line(self):
        p, outs, _ = self.run_asm("Start: mov r0, 0x10 ; hex\n  Out R0\n\n; solo comentario\n  halt\n")
        self.assertEqual((p.returncode, outs), (0, ["16"]))

    def test_forward_reference(self):
        p, outs, _ = self.run_asm("  JMP end\n  MOV R0, 1\n  OUT R0\nend:\n  MOV R0, 7\n  OUT R0\n")
        self.assertEqual(outs, ["7"])

    def test_undefined_label(self):
        p = self.assert_err("  MOV R0, 1\n  JMP nowhere\n", "ERR_UNDEF_LABEL", 2, 2)
        self.assertIn("nowhere", p.stdout)

    def test_syntax_errors_with_line(self):
        self.assert_err("MOV R0, 1\nFOO R1\n", "ERR_ASM_SYNTAX", 2, 2)
        self.assert_err("\n\nMOV R16, 1\n", "ERR_ASM_SYNTAX", 3, 2)
        self.assert_err("ADD R0, R1\n", "ERR_ASM_SYNTAX", 1, 2)
        self.assert_err("MOV R0, 1,\n", "ERR_ASM_SYNTAX", 1, 2)
        self.assert_err("MOV R0, abc\n", "ERR_ASM_SYNTAX", 1, 2)
        self.assert_err("x:\nx:\n  HALT\n", "ERR_ASM_SYNTAX", 2, 2)

    # --- errores de ejecucion ---
    def test_step_limit(self):
        p, _, stats = self.run_asm("loop: JMP loop\n", None, "--max-steps", "1000", "--stats")
        self.assertEqual(p.returncode, 1)
        self.assertIn("ERR_STEP_LIMIT", p.stdout)
        self.assertEqual(stats["cycles"], 1000)

    def test_stack_underflow_overflow(self):
        self.assert_err("POP R0\n", "ERR_STACK_UNDERFLOW", 1)
        self.assert_err("MOV R0, 1\nRET\n", "ERR_STACK_UNDERFLOW", 2)
        self.assert_err("l: PUSH R0\n JMP l\n", "ERR_STACK_OVERFLOW", 1)
        self.assert_err("f: CALL f\n", "ERR_STACK_OVERFLOW", 1)

    def test_invalid_heap_access(self):
        self.assert_err("GETF R1, R0, 0\n", "ERR_INVALID_HEAP_ACCESS", 1)          # no es handle
        self.assert_err("ALLOC R0, 2\nGETF R1, R0, 2\n", "ERR_INVALID_HEAP_ACCESS", 2)
        self.assert_err("ALLOC R0, 2\nMOV R1, -1\nGETF R2, R0, R1\n", "ERR_INVALID_HEAP_ACCESS", 3)
        self.assert_err("ALLOC R0, 2\nSETF R0, 5, R0\n", "ERR_INVALID_HEAP_ACCESS", 2)
        self.assert_err("ALLOC R0, -1\n", "ERR_INVALID_HEAP_ACCESS", 1)
        self.assert_err("ALLOC R0, 100000000\n", "ERR_INVALID_HEAP_ACCESS", 1)

    def test_use_after_free_detected(self):
        asm = ("ALLOC R0, 1\nMOV R3, 5\nSUB R1, R0, R3\nMOV R0, 0\nGC\n"   # R1 oculta el handle
               "ADD R2, R1, R3\nGETF R4, R2, 0\n")
        self.assert_err(asm, "ERR_INVALID_HEAP_ACCESS", 7)

    def test_mod_zero_and_min_div(self):
        self.assert_err("MOV R0, 5\nMOV R1, 0\nMOD R2, R0, R1\n", "ERR_DIV_ZERO", 3)
        asm = "MOV R0, -9223372036854775808\nMOV R1, -1\nDIV R2, R0, R1\nOUT R2\nMOD R3, R0, R1\nOUT R3\n"
        p, outs, _ = self.run_asm(asm)
        self.assertEqual((p.returncode, outs), (0, ["-9223372036854775808", "0"]))

    # --- GC ---
    def test_auto_gc_threshold(self):
        asm = ("MOV R1, 0\nMOV R2, 5000\nMOV R3, 1\nloop:\n CMP R1, R2\n JGE done\n ALLOC R0, 2\n"
               " ADD R1, R1, R3\n JMP loop\ndone:\n HALT\n")
        p, _, s = self.run_asm(asm, None, "--gc-threshold", "100", "--stats")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(s["objects_allocated"], 5000)
        self.assertGreater(s["gc_runs"], 10)
        self.assertLessEqual(s["objects_live"], 101)
        self.assertEqual(s["objects_allocated"] - s["objects_freed"], s["objects_live"])

    def test_data_stack_is_gc_root(self):
        asm = ("ALLOC R0, 1\nMOV R1, 77\nSETF R0, 0, R1\nPUSH R0\nMOV R0, 0\nGC\n"
               "POP R2\nGETF R3, R2, 0\nOUT R3\n")
        p, outs, s = self.run_asm(asm, None, "--stats")
        self.assertEqual(outs, ["77"])
        self.assertEqual((s["objects_live"], s["objects_freed"]), (1, 0))

    def test_self_cycle_collected(self):
        asm = "ALLOC R0, 1\nSETF R0, 0, R0\nMOV R0, 0\nGC\n"
        _, _, s = self.run_asm(asm, None, "--stats")
        self.assertEqual((s["objects_freed"], s["objects_live"]), (1, 0))

    # --- traza / CLI ---
    def test_trace_and_regs(self):
        p, outs, s = self.run_asm("MOV R0, 3\nOUT R0\nHALT\n", None, "--trace", "--stats")
        self.assertEqual(len([ln for ln in p.stdout.splitlines() if ln.startswith("TRACE")]), s["cycles"])
        self.assertIn(" R0=3 ", p.stdout)

    def test_cli_errors(self):
        p = subprocess.run([self.exe, os.path.join(self._tmp.name, "no_existe.asm")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 3)
        p = subprocess.run([self.exe], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 3)


if __name__ == "__main__":
    unittest.main()
