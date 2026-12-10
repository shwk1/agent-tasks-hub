"""Motor determinista de auditoría contable: libro diario, balance, conciliación y pruebas sustantivas.

Todos los importes son `Decimal` (nunca float). Solo librería estándar, sin red.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import itertools
import json
import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

SCHEMA = "audit-workbench/1"
SEVERITY_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
JOURNAL_COLUMNS = ["entry_id", "date", "account_code", "account_name", "description", "debit", "credit", "reference"]
BANK_COLUMNS = ["tx_id", "date", "description", "amount", "reference"]
ZERO = Decimal("0")

DEFAULT_CONFIG: dict[str, Any] = {
    "currency": "USD",
    "decimal_separator": ".",
    "thousands_separator": ",",
    "csv_delimiter": ",",
    "date_format": "%Y-%m-%d",
    "bank_account": "1101",
    "match_window_days": 3,
    "group_max_items": 4,
    "group_candidate_limit": 30,
    "duplicate_window_days": 3,
    "threshold": "10000.00",
    "threshold_lower_pct": "0.95",
    "threshold_upper_pct": "0.9999",
    "round_multiple": "1000",
    "round_min": "1000",
    "benford_min_amount": "10",
    "benford_min_sample": 100,
}
_INT_KEYS = {"match_window_days", "group_max_items", "group_candidate_limit", "duplicate_window_days",
             "benford_min_sample"}
_DEC_KEYS = {"threshold", "threshold_lower_pct", "threshold_upper_pct", "round_multiple", "round_min",
             "benford_min_amount"}


class InputError(ValueError):
    """Entrada inválida (columnas faltantes, formato no soportado, configuración errónea)."""


# ---------------------------------------------------------------- configuración y números


def make_config(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    for key, value in (overrides or {}).items():
        if key not in DEFAULT_CONFIG:
            raise InputError(f"opción de configuración desconocida: {key}")
        if value is None or value == "":
            continue
        if isinstance(value, float):
            raise InputError(f"{key}: use texto o entero, no float")
        if key in _INT_KEYS:
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise InputError(f"{key} debe ser entero") from None
            if value < 0:
                raise InputError(f"{key} no puede ser negativo")
        elif key in _DEC_KEYS:
            try:
                dec = Decimal(str(value))
                if not dec.is_finite():
                    raise InvalidOperation("no finito")
                value = str(dec)
            except InvalidOperation:
                raise InputError(f"{key} debe ser un número decimal") from None
        else:
            value = str(value)
        cfg[key] = value
    if not 2 <= cfg["group_max_items"] <= 6:
        raise InputError("group_max_items debe estar entre 2 y 6")
    if cfg["decimal_separator"] == cfg["thousands_separator"]:
        raise InputError("los separadores decimal y de miles deben ser distintos")
    if len(cfg["csv_delimiter"]) != 1:
        raise InputError("csv_delimiter debe ser un único carácter")
    return cfg


def parse_amount(raw: Any, cfg: dict[str, Any]) -> Decimal:
    """Convierte un importe a Decimal exacto respetando los separadores configurados."""
    if isinstance(raw, bool) or isinstance(raw, float):
        raise ValueError("importe en float binario no permitido")
    if isinstance(raw, (Decimal, int)):
        return Decimal(raw)
    s = str(raw if raw is not None else "").strip()
    if not s:
        return ZERO
    negative = s.startswith("(") and s.endswith(")")  # notación contable (1.234,56)
    if negative:
        s = s[1:-1]
    s = re.sub(r"[^\d+\-" + re.escape(cfg["decimal_separator"] + cfg["thousands_separator"]) + "]", "", s)
    if cfg["thousands_separator"]:
        s = s.replace(cfg["thousands_separator"], "")
    s = s.replace(cfg["decimal_separator"], ".")
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", s):
        raise ValueError(f"importe inválido: {raw!r}")
    value = Decimal(s)
    return -value if negative else value


def money(d: Decimal) -> str:
    """Representación canónica (punto decimal, sin exponente)."""
    return format(d, "f")


def parse_date(raw: Any, cfg: dict[str, Any]) -> dt.date | None:
    try:
        return dt.datetime.strptime(str(raw).strip(), cfg["date_format"]).date()
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------- ingesta


@dataclass
class JournalLine:
    row: int
    entry_id: str
    date_raw: str
    date: dt.date | None
    account_code: str
    account_name: str
    description: str
    debit: Decimal
    credit: Decimal
    reference: str
    amount_error: str | None = None


@dataclass
class BankTx:
    row: int
    tx_id: str
    date_raw: str
    date: dt.date | None
    description: str
    amount: Decimal
    reference: str
    amount_error: str | None = None


def _rows(text: str, fmt: str, required: list[str], cfg: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    text = text.lstrip("﻿")
    if fmt == "json":
        try:
            data = json.loads(text, parse_float=Decimal)  # sin pasar nunca por float
        except ValueError as exc:
            raise InputError(f"JSON inválido: {exc}") from None
        if isinstance(data, dict):
            data = data.get("lines") or data.get("entries") or data.get("transactions")
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise InputError("el JSON debe ser una lista de objetos (o {\"lines\": [...]})")
        rows = [(i + 1, r) for i, r in enumerate(data)]
        cols = set().union(*(r.keys() for r in data)) if data else set()
    elif fmt == "csv":
        reader = csv.DictReader(io.StringIO(text), delimiter=cfg["csv_delimiter"])
        cols = {c.strip() for c in reader.fieldnames or []}
        rows = []
        for r in reader:
            rows.append((reader.line_num, {(k or "").strip(): v for k, v in r.items()}))
    else:
        raise InputError(f"formato no soportado: {fmt}")
    missing = [c for c in required if c not in cols]
    if missing:
        raise InputError(f"faltan columnas: {', '.join(missing)}")
    return rows


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def load_journal(text: str, cfg: dict[str, Any], fmt: str = "csv") -> list[JournalLine]:
    lines = []
    for row, r in _rows(text, fmt, JOURNAL_COLUMNS, cfg):
        err = None
        amounts = []
        for col in ("debit", "credit"):
            try:
                amounts.append(parse_amount(r.get(col), cfg))
            except ValueError as exc:
                amounts.append(ZERO)
                err = f"{col}: {exc}"
        lines.append(JournalLine(row, _text(r.get("entry_id")), _text(r.get("date")), parse_date(r.get("date"), cfg),
                                 _text(r.get("account_code")), _text(r.get("account_name")),
                                 _text(r.get("description")), amounts[0], amounts[1], _text(r.get("reference")), err))
    return lines


def load_bank(text: str, cfg: dict[str, Any], fmt: str = "csv") -> list[BankTx]:
    txs = []
    for row, r in _rows(text, fmt, BANK_COLUMNS, cfg):
        err = None
        try:
            amount = parse_amount(r.get("amount"), cfg)
        except ValueError as exc:
            amount, err = ZERO, str(exc)
        txs.append(BankTx(row, _text(r.get("tx_id")), _text(r.get("date")), parse_date(r.get("date"), cfg),
                          _text(r.get("description")), amount, _text(r.get("reference")), err))
    return txs


# ---------------------------------------------------------------- hallazgos


def finding(fid: str, ftype: str, severity: str, title: str, message: str, entry_ids: list[str] | None = None,
            amount: Decimal | None = None, **details: Any) -> dict[str, Any]:
    return {"id": fid, "type": ftype, "severity": severity, "title": title, "message": message,
            "entry_ids": entry_ids or [], "amount": money(amount) if amount is not None else None,
            "details": details}


# ---------------------------------------------------------------- libro diario


def _entries(lines: list[JournalLine]) -> dict[str, list[JournalLine]]:
    out: dict[str, list[JournalLine]] = {}
    for ln in lines:
        out.setdefault(ln.entry_id, []).append(ln)
    return out


def validate_journal(lines: list[JournalLine]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    entries = _entries(lines)

    unbalanced = []
    for eid, group in entries.items():
        d = sum((ln.debit for ln in group), ZERO)
        c = sum((ln.credit for ln in group), ZERO)
        if d != c:
            diff = d - c
            unbalanced.append({"entry_id": eid, "debit": money(d), "credit": money(c), "difference": money(diff)})
            findings.append(finding(f"unbalanced:{eid}", "unbalanced_entry", "HIGH", "Asiento descuadrado",
                                    f"{eid}: débito {money(d)} ≠ crédito {money(c)} (diferencia {money(diff)})",
                                    [eid], diff, debit=money(d), credit=money(c)))
    total_d = sum((ln.debit for ln in lines), ZERO)
    total_c = sum((ln.credit for ln in lines), ZERO)
    if total_d != total_c:
        findings.append(finding("unbalanced:GLOBAL", "unbalanced_journal", "HIGH", "Libro diario descuadrado",
                                f"Total débito {money(total_d)} ≠ total crédito {money(total_c)}",
                                [], total_d - total_c))

    # Correlatividad: prefijo + número (JE-0001); se agrupa por prefijo y ancho.
    groups: dict[tuple[str, int], list[int]] = {}
    non_sequential = []
    for eid in entries:
        m = re.fullmatch(r"(.*?)(\d+)", eid)
        if m:
            groups.setdefault((m.group(1), len(m.group(2))), []).append(int(m.group(2)))
        else:
            non_sequential.append(eid)
    gaps = []
    for (prefix, width), nums in sorted(groups.items()):
        nums = sorted(set(nums))
        for a, b in zip(nums, nums[1:]):
            if b - a > 1:
                missing = [f"{prefix}{n:0{width}d}" for n in range(a + 1, min(b, a + 51))]
                after, before = f"{prefix}{a:0{width}d}", f"{prefix}{b:0{width}d}"
                gaps.append({"after": after, "before": before, "missing": missing, "missing_count": b - a - 1})
                findings.append(finding(f"gap:{missing[0]}", "sequence_gap", "MEDIUM", "Salto en la numeración",
                                        f"Faltan {b - a - 1} asiento(s) entre {after} y {before}: "
                                        f"{', '.join(missing)}", missing, None, after=after, before=before))
    for eid in non_sequential:
        findings.append(finding(f"nonseq:{eid}", "non_sequential_id", "LOW", "Identificador no correlativo",
                                f"'{eid}' no tiene numeración secuencial verificable", [eid]))

    # Integridad por línea
    integrity = 0
    for ln in lines:
        loc = f"{ln.entry_id or '(sin id)'} (fila {ln.row})"
        checks = [
            (ln.amount_error is not None, "invalid_amount", "HIGH", "Importe ilegible", f"{loc}: {ln.amount_error}"),
            (ln.date is None, "invalid_date", "HIGH", "Fecha inválida", f"{loc}: fecha '{ln.date_raw}' inválida"),
            (not ln.account_code, "empty_account", "HIGH", "Cuenta vacía", f"{loc}: línea sin código de cuenta"),
            (not ln.entry_id, "empty_entry_id", "HIGH", "Asiento sin identificador", f"fila {ln.row}: sin entry_id"),
            (ln.debit > 0 and ln.credit > 0, "debit_and_credit", "MEDIUM", "Débito y crédito simultáneos",
             f"{loc}: débito {money(ln.debit)} y crédito {money(ln.credit)} en la misma línea"),
            (ln.debit < 0 or ln.credit < 0, "negative_amount", "MEDIUM", "Importe negativo",
             f"{loc}: débito {money(ln.debit)} / crédito {money(ln.credit)}"),
        ]
        for cond, ftype, sev, title, msg in checks:
            if cond:
                integrity += 1
                findings.append(finding(f"{ftype}:row{ln.row}", ftype, sev, title, msg,
                                        [ln.entry_id] if ln.entry_id else [], None, row=ln.row))

    summary = {
        "lines": len(lines),
        "entries": len(entries),
        "total_debit": money(total_d),
        "total_credit": money(total_c),
        "difference": money(total_d - total_c),
        "balanced": total_d == total_c,
        "unbalanced_entries": unbalanced,
        "sequence_gaps": gaps,
        "integrity_issues": integrity,
    }
    return summary, findings


def trial_balance(lines: list[JournalLine]) -> dict[str, Any]:
    accounts: dict[str, dict[str, Any]] = {}
    for ln in lines:
        code = ln.account_code or "(vacía)"
        acc = accounts.setdefault(code, {"account_code": code, "account_name": ln.account_name,
                                         "debit": ZERO, "credit": ZERO})
        acc["debit"] += ln.debit
        acc["credit"] += ln.credit
    rows = []
    totals = {"debit": ZERO, "credit": ZERO, "debit_balance": ZERO, "credit_balance": ZERO}
    for code in sorted(accounts):
        a = accounts[code]
        net = a["debit"] - a["credit"]
        zero = net - net  # cero con la misma escala decimal (0.00, no 0)
        db, cb = (net, zero) if net > 0 else (zero, -net)
        for k, v in (("debit", a["debit"]), ("credit", a["credit"]), ("debit_balance", db), ("credit_balance", cb)):
            totals[k] += v
        rows.append({"account_code": code, "account_name": a["account_name"], "debit": money(a["debit"]),
                     "credit": money(a["credit"]), "debit_balance": money(db), "credit_balance": money(cb)})
    return {
        "rows": rows,
        "totals": {k: money(v) for k, v in totals.items()},
        "balanced": totals["debit_balance"] == totals["credit_balance"],
        "difference": money(totals["debit_balance"] - totals["credit_balance"]),
    }


# ---------------------------------------------------------------- conciliación bancaria


@dataclass
class _Item:
    id: str
    entry_ids: list[str]
    date: dt.date
    amount: Decimal
    reference: str
    description: str


def book_items(lines: list[JournalLine], bank_account: str) -> list[_Item]:
    """Movimientos del Libro Banco: líneas de la cuenta bancaria (débito = ingreso, crédito = egreso)."""
    items: list[_Item] = []
    seen: dict[str, int] = {}
    for ln in lines:
        if ln.account_code != bank_account or ln.date is None:
            continue
        amount = ln.debit - ln.credit
        if amount == 0:
            continue
        seen[ln.entry_id] = seen.get(ln.entry_id, 0) + 1
        iid = ln.entry_id if seen[ln.entry_id] == 1 else f"{ln.entry_id}/{seen[ln.entry_id]}"
        items.append(_Item(iid, [ln.entry_id], ln.date, amount, ln.reference, ln.description))
    return sorted(items, key=lambda i: (i.date, i.id))


def bank_items(txs: list[BankTx]) -> list[_Item]:
    return sorted((_Item(t.tx_id, [], t.date, t.amount, t.reference, t.description)
                   for t in txs if t.date is not None and t.amount != 0), key=lambda i: (i.date, i.id))


def _days(a: _Item, b: _Item) -> int:
    return abs((a.date - b.date).days)


def _group_match(target: _Item, pool: list[_Item], cfg: dict[str, Any]) -> list[_Item] | None:
    """Subset-sum acotado: 2..group_max_items elementos del pool que suman exactamente target."""
    window = cfg["match_window_days"]
    sign = 1 if target.amount > 0 else -1
    cands = [p for p in pool if _days(p, target) <= window and (p.amount > 0) == (sign > 0)
             and abs(p.amount) < abs(target.amount)]
    cands.sort(key=lambda p: (_days(p, target), p.date, p.id))
    cands = cands[: cfg["group_candidate_limit"]]
    for k in range(2, cfg["group_max_items"] + 1):
        best = None
        for combo in itertools.combinations(cands, k):
            if sum((c.amount for c in combo), ZERO) == target.amount:
                key = (sum(_days(c, target) for c in combo), [c.id for c in combo])
                if best is None or key < best[0]:
                    best = (key, combo)
        if best:
            return sorted(best[1], key=lambda c: (c.date, c.id))
    return None


def reconcile(lines: list[JournalLine], txs: list[BankTx], cfg: dict[str, Any]) -> tuple[dict[str, Any], list]:
    book = book_items(lines, cfg["bank_account"])
    bank = bank_items(txs)
    ub, uk = list(book), list(bank)  # sin conciliar: libro / banco
    matches = []

    # 1) 1-a-1: mismo importe y fecha dentro de la ventana; desempata referencia, cercanía e id.
    for b in list(uk):
        cands = [x for x in ub if x.amount == b.amount and _days(x, b) <= cfg["match_window_days"]]
        if cands:
            x = min(cands, key=lambda x: (x.reference != b.reference, _days(x, b), x.date, x.id))
            ub.remove(x)
            uk.remove(b)
            matches.append({"type": "1-1", "book_ids": [x.id], "bank_ids": [b.id], "amount": money(b.amount),
                            "max_date_diff_days": _days(x, b)})

    # 2) N-a-1: varios movimientos del libro = 1 del banco.
    for b in list(uk):
        group = _group_match(b, ub, cfg)
        if group:
            for g in group:
                ub.remove(g)
            uk.remove(b)
            matches.append({"type": "N-1", "book_ids": [g.id for g in group], "bank_ids": [b.id],
                            "amount": money(b.amount), "max_date_diff_days": max(_days(g, b) for g in group)})

    # 3) 1-a-N: 1 movimiento del libro = varios del banco.
    for x in list(ub):
        group = _group_match(x, uk, cfg)
        if group:
            for g in group:
                uk.remove(g)
            ub.remove(x)
            matches.append({"type": "1-N", "book_ids": [x.id], "bank_ids": [g.id for g in group],
                            "amount": money(x.amount), "max_date_diff_days": max(_days(g, x) for g in group)})

    def item(i: _Item, kind: str) -> dict[str, Any]:
        return {"id": i.id, "date": i.date.isoformat(), "amount": money(i.amount), "reference": i.reference,
                "description": i.description, "classification": kind}

    pending_book = [item(i, "Depósito no acreditado / en tránsito" if i.amount > 0 else "Cheque o pago en tránsito")
                    for i in ub]
    pending_bank = [item(i, "Crédito bancario no contabilizado" if i.amount > 0
                         else "Cargo / comisión bancaria no contabilizada") for i in uk]

    book_total = sum((i.amount for i in book), ZERO)
    bank_total = sum((i.amount for i in bank), ZERO)
    pb = sum((i.amount for i in ub), ZERO)
    pk = sum((i.amount for i in uk), ZERO)
    findings = []
    for p in pending_bank:
        findings.append(finding(f"bank_pending:{p['id']}", "bank_unrecorded", "MEDIUM", "Pendiente en banco",
                                f"{p['id']} ({p['date']}, {p['description']}): {p['classification']}",
                                [], Decimal(p["amount"]), tx_id=p["id"]))
    for p in pending_book:
        findings.append(finding(f"book_pending:{p['id']}", "book_unreconciled", "LOW", "Pendiente en libro",
                                f"{p['id']} ({p['date']}, {p['description']}): {p['classification']}",
                                [p["id"].split("/")[0]], Decimal(p["amount"])))
    summary = {
        "bank_account": cfg["bank_account"],
        "window_days": cfg["match_window_days"],
        "book_movements": len(book),
        "bank_movements": len(bank),
        "book_total": money(book_total),
        "bank_total": money(bank_total),
        "pending_book_total": money(pb),
        "pending_bank_total": money(pk),
        # Prueba: movimientos del libro sin partidas pendientes = movimientos del banco sin pendientes.
        "proof_ok": book_total - pb == bank_total - pk,
        "matched": matches,
        "matched_count": len(matches),
        "pending_book": pending_book,
        "pending_bank": pending_bank,
    }
    return summary, findings


# ---------------------------------------------------------------- pruebas sustantivas


def first_digit(d: Decimal) -> int | None:
    d = abs(d)
    if d == 0:
        return None
    return int(str(d.scaleb(-d.adjusted()))[0])


BENFORD_EXPECTED = {d: math.log10(1 + 1 / d) for d in range(1, 10)}


def benford(amounts: list[Decimal], cfg: dict[str, Any]) -> dict[str, Any]:
    minimum = Decimal(cfg["benford_min_amount"])
    sample = [a for a in (abs(x) for x in amounts) if a >= minimum and a > 0]
    counts = {d: 0 for d in range(1, 10)}
    for a in sample:
        counts[first_digit(a)] += 1
    n = len(sample)
    digits = []
    for d in range(1, 10):
        obs = counts[d] / n if n else 0.0
        digits.append({"digit": d, "count": counts[d], "observed": round(obs, 6),
                       "expected": round(BENFORD_EXPECTED[d], 6), "abs_diff": round(abs(obs - BENFORD_EXPECTED[d]), 6)})
    mad = round(sum(x["abs_diff"] for x in digits) / 9, 6) if n else None
    # Umbrales de Nigrini para el primer dígito.
    if mad is None:
        conformity = "sin datos"
    elif mad <= 0.006:
        conformity = "conformidad cercana"
    elif mad <= 0.012:
        conformity = "conformidad aceptable"
    elif mad <= 0.015:
        conformity = "conformidad marginal"
    else:
        conformity = "no conformidad"
    return {"sample_size": n, "min_amount": cfg["benford_min_amount"], "digits": digits, "mad": mad,
            "conformity": conformity, "alert": conformity == "no conformidad",
            "small_sample": n < cfg["benford_min_sample"]}


def substantive_tests(lines: list[JournalLine], cfg: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    entries = _entries(lines)

    def entry_amount(group: list[JournalLine]) -> Decimal:
        return max((max(ln.debit, ln.credit) for ln in group), default=ZERO)

    # Duplicados: misma cuenta + mismo lado + mismo importe + fecha dentro de la ventana, en asientos distintos.
    pairs: dict[tuple[str, str], set[str]] = {}
    keyed: dict[tuple[str, str, Decimal], list[JournalLine]] = {}
    for ln in lines:
        side, amt = ("D", ln.debit) if ln.debit > 0 else ("C", ln.credit)
        if amt > 0 and ln.date is not None and ln.account_code:
            keyed.setdefault((ln.account_code, side, amt), []).append(ln)
    for (acct, _side, _amt), group in keyed.items():
        for a, b in itertools.combinations(group, 2):
            if a.entry_id != b.entry_id and abs((a.date - b.date).days) <= cfg["duplicate_window_days"]:
                pairs.setdefault(tuple(sorted((a.entry_id, b.entry_id))), set()).add(acct)
    for (a, b), accts in sorted(pairs.items()):
        amt = entry_amount(entries[b])
        findings.append(finding(f"duplicate:{a}:{b}", "possible_duplicate", "HIGH", "Posible asiento duplicado",
                                f"{b} repite importe {money(amt)} y cuenta(s) {', '.join(sorted(accts))} de {a} "
                                f"dentro de ±{cfg['duplicate_window_days']} días", [a, b], amt,
                                accounts=sorted(accts)))

    lower = Decimal(cfg["threshold"]) * Decimal(cfg["threshold_lower_pct"])
    upper = Decimal(cfg["threshold"]) * Decimal(cfg["threshold_upper_pct"])
    cents = Decimal(cfg["threshold"]) if Decimal(cfg["threshold"]).as_tuple().exponent < 0 else Decimal("0.01")
    lower_s, upper_s = money(lower.quantize(cents)), money(upper.quantize(cents))  # solo para mostrar
    rmult, rmin = Decimal(cfg["round_multiple"]), Decimal(cfg["round_min"])
    for eid in sorted(entries):
        group = entries[eid]
        dates = {ln.date for ln in group if ln.date}
        weekend = sorted(d for d in dates if d.weekday() >= 5)
        if weekend:
            findings.append(finding(f"weekend:{eid}", "weekend_entry", "LOW", "Asiento en día inhábil",
                                    f"{eid} registrado el {weekend[0].isoformat()} "
                                    f"({'sábado' if weekend[0].weekday() == 5 else 'domingo'})",
                                    [eid], entry_amount(group), date=weekend[0].isoformat()))
        amounts = sorted({max(ln.debit, ln.credit) for ln in group}, reverse=True)
        near = [a for a in amounts if lower <= a <= upper]
        if near:
            findings.append(finding(f"threshold:{eid}", "below_threshold", "MEDIUM", "Importe justo bajo el umbral",
                                    f"{eid}: {money(near[0])} está entre {lower_s} y {upper_s} "
                                    f"(umbral {cfg['threshold']})", [eid], near[0], threshold=cfg["threshold"]))
        if rmult > 0:
            rounds = [a for a in amounts if a >= rmin and a % rmult == 0]
            if rounds:
                findings.append(finding(f"round:{eid}", "round_amount", "LOW", "Monto redondo inusual",
                                        f"{eid}: {money(rounds[0])} es múltiplo exacto de {cfg['round_multiple']}",
                                        [eid], rounds[0]))

    ben = benford([max(ln.debit, ln.credit) for ln in lines], cfg)
    if ben["alert"]:
        sev = "LOW" if ben["small_sample"] else "MEDIUM"
        note = " (muestra pequeña: resultado orientativo)" if ben["small_sample"] else ""
        findings.append(finding("benford:first_digit", "benford_nonconformity", sev, "Ley de Benford: no conformidad",
                                f"MAD {ben['mad']} sobre {ben['sample_size']} importes{note}", [], None,
                                mad=ben["mad"]))
    return {"benford": ben}, findings


# ---------------------------------------------------------------- análisis completo


def analyze(journal_text: str, bank_text: str | None = None, config: dict[str, Any] | None = None,
            journal_format: str = "csv", bank_format: str = "csv") -> dict[str, Any]:
    cfg = make_config(config)
    lines = load_journal(journal_text, cfg, journal_format)
    validation, findings = validate_journal(lines)
    tb = trial_balance(lines)
    subst, f2 = substantive_tests(lines, cfg)
    findings += f2
    inputs = {"journal": {"sha256": hashlib.sha256(journal_text.encode("utf-8")).hexdigest(),
                          "format": journal_format, "lines": len(lines)}}
    rec = None
    if bank_text is not None:
        txs = load_bank(bank_text, cfg, bank_format)
        inputs["bank"] = {"sha256": hashlib.sha256(bank_text.encode("utf-8")).hexdigest(),
                          "format": bank_format, "transactions": len(txs)}
        for t in txs:
            if t.date is None or t.amount_error:
                findings.append(finding(f"bank_invalid:row{t.row}", "bank_invalid_row", "HIGH",
                                        "Movimiento bancario inválido",
                                        f"{t.tx_id or '(sin id)'} (fila {t.row}): "
                                        f"{t.amount_error or 'fecha ' + repr(t.date_raw) + ' inválida'}"))
        rec, f3 = reconcile(lines, txs, cfg)
        findings += f3
    findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], f["type"], f["id"]))
    by_sev = {s: sum(1 for f in findings if f["severity"] == s) for s in SEVERITY_ORDER}
    kpis = {
        "entries": validation["entries"],
        "lines": validation["lines"],
        "total_debit": validation["total_debit"],
        "total_credit": validation["total_credit"],
        "journal_balanced": validation["balanced"],
        "unbalanced_entries": len(validation["unbalanced_entries"]),
        "findings_total": len(findings),
        "findings_by_severity": by_sev,
        "reconciled_matches": rec["matched_count"] if rec else None,
        "pending_book": len(rec["pending_book"]) if rec else None,
        "pending_bank": len(rec["pending_bank"]) if rec else None,
        "benford_mad": subst["benford"]["mad"],
    }
    return {
        "schema": SCHEMA,
        "config": cfg,
        "inputs": inputs,
        "kpis": kpis,
        "journal_validation": validation,
        "trial_balance": tb,
        "reconciliation": rec,
        "benford": subst["benford"],
        "findings": findings,
    }
