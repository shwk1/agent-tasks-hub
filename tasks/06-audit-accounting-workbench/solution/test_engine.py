import json
import math
import unittest
from decimal import Decimal
from pathlib import Path

import engine

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
JOURNAL = (FIXTURES / "journal_sample.csv").read_text(encoding="utf-8")
BANK = (FIXTURES / "bank_statement_sample.csv").read_text(encoding="utf-8")
HEADER = "entry_id,date,account_code,account_name,description,debit,credit,reference\n"


def ids(report, ftype):
    return [f["id"] for f in report["findings"] if f["type"] == ftype]


class TestDecimalPrecision(unittest.TestCase):
    def test_sums_are_exact(self):
        rows = "".join(f"JE-{i:04d},2026-11-02,1101,Caja,x,0.10,0.00,R\nJE-{i:04d},2026-11-02,4101,Ventas,x,0.00,0.10,R\n"
                       for i in range(1, 1001))
        r = engine.analyze(HEADER + rows)
        self.assertEqual(r["journal_validation"]["total_debit"], "100.00")  # con float: 99.9999999999986
        self.assertTrue(r["journal_validation"]["balanced"])

    def test_configurable_separators_and_formats(self):
        cfg = engine.make_config({"decimal_separator": ",", "thousands_separator": "."})
        self.assertEqual(engine.parse_amount("1.234,56", cfg), Decimal("1234.56"))
        self.assertEqual(engine.parse_amount("(1.234,56)", cfg), Decimal("-1234.56"))
        self.assertEqual(engine.parse_amount("€ 9.950,00", cfg), Decimal("9950.00"))
        std = engine.make_config()
        self.assertEqual(engine.parse_amount("$1,500.50", std), Decimal("1500.50"))
        for bad in ("1.2.3", "abc", "1,2,3.4.5"):
            with self.assertRaises(ValueError):
                engine.parse_amount(bad, std)

    def test_float_rejected_everywhere(self):
        with self.assertRaises(ValueError):
            engine.parse_amount(0.1, engine.make_config())
        with self.assertRaises(engine.InputError):
            engine.make_config({"threshold": 10000.0})

    def test_non_finite_decimal_rejected_in_config(self):
        for bad in ("NaN", "Infinity", "-inf"):
            with self.assertRaises(engine.InputError):
                engine.make_config({"threshold": bad})

    def test_json_journal_never_uses_float(self):
        doc = {"lines": [
            {"entry_id": "A-1", "date": "2026-11-02", "account_code": "1", "account_name": "a", "description": "",
             "debit": 0.1, "credit": 0, "reference": ""},
            {"entry_id": "A-1", "date": "2026-11-02", "account_code": "2", "account_name": "b", "description": "",
             "debit": 0, "credit": "0.10", "reference": ""}]}
        r = engine.analyze(json.dumps(doc), journal_format="json")
        self.assertEqual(r["journal_validation"]["unbalanced_entries"], [])

    def test_semicolon_csv_with_comma_decimals(self):
        text = ("entry_id;date;account_code;account_name;description;debit;credit;reference\n"
                "E-1;02/11/2026;1101;Caja;x;1.500,50;0;R\nE-1;02/11/2026;4101;Ventas;x;0;1.500,50;R\n")
        r = engine.analyze(text, config={"csv_delimiter": ";", "decimal_separator": ",", "thousands_separator": ".",
                                         "date_format": "%d/%m/%Y"})
        self.assertEqual(r["journal_validation"]["total_debit"], "1500.50")
        self.assertEqual([f["id"] for f in r["findings"] if f["severity"] == "HIGH"], [])
        self.assertTrue(r["journal_validation"]["balanced"])


class TestJournalValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = engine.analyze(JOURNAL, BANK)

    def test_unbalanced_entry_with_exact_difference(self):
        ub = self.r["journal_validation"]["unbalanced_entries"]
        self.assertEqual(ub, [{"entry_id": "JE-0005", "debit": "1250.00", "credit": "1200.00", "difference": "50.00"}])
        self.assertIn("unbalanced:GLOBAL", ids(self.r, "unbalanced_journal"))

    def test_sequence_gap(self):
        self.assertEqual(ids(self.r, "sequence_gap"), ["gap:JE-0006"])
        gap = self.r["journal_validation"]["sequence_gaps"][0]
        self.assertEqual((gap["after"], gap["before"], gap["missing"]), ("JE-0005", "JE-0007", ["JE-0006"]))

    def test_integrity_checks(self):
        text = HEADER + ("X-1,2026-13-40,1101,Caja,x,10.00,0.00,R\n"
                         "X-1,2026-11-02,,Sin cuenta,x,0.00,10.00,R\n"
                         "X-2,2026-11-02,1101,Caja,x,5.00,5.00,R\n"
                         "X-3,2026-11-02,1101,Caja,x,-7.00,0.00,R\n"
                         "X-3,2026-11-02,4101,Ventas,x,0.00,abc,R\n")
        r = engine.analyze(text)
        types = {f["type"] for f in r["findings"]}
        for t in ("invalid_date", "empty_account", "debit_and_credit", "negative_amount", "invalid_amount"):
            self.assertIn(t, types)

    def test_missing_columns(self):
        with self.assertRaises(engine.InputError):
            engine.analyze("entry_id,date\nA,2026-01-01\n")

    def test_trial_balance(self):
        tb = self.r["trial_balance"]
        cash = next(r for r in tb["rows"] if r["account_code"] == "1101")
        self.assertEqual((cash["debit"], cash["credit"], cash["debit_balance"], cash["credit_balance"]),
                         ("3650.50", "12836.55", "0.00", "9186.05"))
        self.assertEqual(tb["totals"]["debit"], "20737.05")
        self.assertEqual(tb["totals"]["credit"], "20687.05")
        self.assertFalse(tb["balanced"])
        self.assertEqual(tb["difference"], "50.00")
        self.assertEqual([r["account_code"] for r in tb["rows"]], sorted(r["account_code"] for r in tb["rows"]))


class TestReconciliation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = engine.analyze(JOURNAL, BANK)["reconciliation"]

    def test_one_to_one(self):
        pairs = {(tuple(m["book_ids"]), tuple(m["bank_ids"])) for m in self.rec["matched"] if m["type"] == "1-1"}
        self.assertEqual(pairs, {(("JE-0001",), ("BNK-001",)), (("JE-0002",), ("BNK-002",)),
                                 (("JE-0007",), ("BNK-004",)), (("JE-0010",), ("BNK-005",))})

    def test_n_to_one_grouped(self):
        group = [m for m in self.rec["matched"] if m["type"] == "N-1"]
        self.assertEqual(len(group), 1)
        self.assertEqual((group[0]["book_ids"], group[0]["bank_ids"], group[0]["amount"]),
                         (["JE-0003", "JE-0004"], ["BNK-003"], "-1000.00"))

    def test_pending_items_and_proof(self):
        self.assertEqual([p["id"] for p in self.rec["pending_book"]], ["JE-0009", "JE-0011"])
        self.assertEqual([p["id"] for p in self.rec["pending_bank"]], ["BNK-006"])
        self.assertIn("comisión", self.rec["pending_bank"][0]["classification"])
        self.assertTrue(self.rec["proof_ok"])

    def test_one_to_many_and_window(self):
        journal = HEADER + ("E-1,2026-11-02,1101,Banco,cobro,300.00,0.00,R\nE-1,2026-11-02,4101,Ventas,cobro,0.00,300.00,R\n"
                            "E-2,2026-11-20,1101,Banco,fuera,50.00,0.00,R\nE-2,2026-11-20,4101,Ventas,fuera,0.00,50.00,R\n")
        bank = ("tx_id,date,description,amount,reference\nB-1,2026-11-03,parte,100.00,\nB-2,2026-11-04,parte,200.00,\n"
                "B-3,2026-11-02,lejos,50.00,\n")
        rec = engine.analyze(journal, bank)["reconciliation"]
        self.assertEqual([(m["type"], m["book_ids"], m["bank_ids"]) for m in rec["matched"]],
                         [("1-N", ["E-1"], ["B-1", "B-2"])])
        self.assertEqual([p["id"] for p in rec["pending_book"]], ["E-2"])  # 18 días > ventana de 3
        rec7 = engine.analyze(journal, bank, {"match_window_days": 30})["reconciliation"]
        self.assertEqual(len(rec7["matched"]), 2)

    def test_group_needs_exact_sum(self):
        journal = HEADER + "".join(f"E-{i},2026-11-02,1101,Banco,p,0.00,{a},R\nE-{i},2026-11-02,5101,Gasto,p,{a},0.00,R\n"
                                   for i, a in enumerate(["333.33", "333.33", "333.33"], 1))
        bank = "tx_id,date,description,amount,reference\nB-1,2026-11-02,lote,-1000.00,\n"
        rec = engine.analyze(journal, bank)["reconciliation"]
        self.assertEqual(rec["matched"], [])  # 999.99 ≠ 1000.00: no se fuerza el emparejamiento


class TestSubstantive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = engine.analyze(JOURNAL, BANK)

    def test_fixture_detections(self):
        self.assertEqual(ids(self.r, "weekend_entry"), ["weekend:JE-0008"])
        self.assertEqual(ids(self.r, "possible_duplicate"), ["duplicate:JE-0007:JE-0009"])
        self.assertEqual(ids(self.r, "below_threshold"), ["threshold:JE-0010"])
        self.assertEqual(ids(self.r, "round_amount"), ["round:JE-0008"])

    def test_threshold_configurable(self):
        r = engine.analyze(JOURNAL, config={"threshold": "3100"})
        self.assertEqual(ids(r, "below_threshold"), ["threshold:JE-0008"])

    def test_benford_expected_and_mad(self):
        b = self.r["benford"]
        for d in b["digits"]:
            self.assertAlmostEqual(d["expected"], math.log10(1 + 1 / d["digit"]), places=6)
        self.assertEqual(b["sample_size"], 20)
        self.assertEqual(sum(d["count"] for d in b["digits"]), 20)
        self.assertAlmostEqual(b["mad"], sum(d["abs_diff"] for d in b["digits"]) / 9, places=6)
        self.assertTrue(b["small_sample"])

    def test_benford_conforming_sample(self):
        # Muestra construida con proporciones de Benford: MAD bajo, sin alerta.
        amounts = []
        for d in range(1, 10):
            amounts += [Decimal(f"{d}{k:03d}.00") for k in range(round(1000 * math.log10(1 + 1 / d)))]
        b = engine.benford(amounts, engine.make_config())
        self.assertLess(b["mad"], 0.006)
        self.assertEqual(b["conformity"], "conformidad cercana")
        self.assertFalse(b["alert"])
        self.assertEqual(engine.first_digit(Decimal("0.0042")), 4)


class TestDeterminism(unittest.TestCase):
    def test_same_input_same_report(self):
        a = json.dumps(engine.analyze(JOURNAL, BANK), sort_keys=True)
        b = json.dumps(engine.analyze(JOURNAL, BANK), sort_keys=True)
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
