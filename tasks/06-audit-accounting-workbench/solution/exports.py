"""Exportación del papel de trabajo: JSON, Markdown y HTML imprimible (escapado estricto)."""

from __future__ import annotations

import json
import re
from html import escape
from typing import Any

STATUSES = ("open", "explained", "exception")
STATUS_LABEL = {"open": "Abierto", "explained": "Explicado", "exception": "Excepción"}


def clean_annotations(raw: Any, findings: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Solo notas de hallazgos existentes, con estado válido y texto acotado."""
    ids = {f["id"] for f in findings}
    out: dict[str, dict[str, str]] = {}
    if not isinstance(raw, dict):
        return out
    for fid, ann in raw.items():
        if fid not in ids or not isinstance(ann, dict):
            continue
        status = ann.get("status") if ann.get("status") in STATUSES else "open"
        out[fid] = {"status": status, "note": str(ann.get("note") or "")[:4000]}
    return dict(sorted(out.items()))


def fmt_money(amount: Any, cfg: dict[str, Any]) -> str:
    """Formatea un importe canónico ("-1234.5") con los separadores configurados, sin float."""
    if amount is None:
        return "—"
    s = str(amount)
    neg = s.startswith("-")
    s = s.lstrip("+-")
    whole, _, frac = s.partition(".")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    out = cfg.get("thousands_separator", ",").join(groups)
    if frac:
        out += cfg.get("decimal_separator", ".") + frac
    return ("-" if neg else "") + out


def _status(annotations: dict[str, dict[str, str]], fid: str) -> tuple[str, str]:
    a = annotations.get(fid) or {}
    return a.get("status", "open"), a.get("note", "")


# ---------------------------------------------------------------- JSON


def to_json(report: dict[str, Any], annotations: dict[str, Any] | None = None) -> str:
    ann = clean_annotations(annotations or {}, report.get("findings", []))
    doc = dict(report)
    doc["findings"] = [dict(f, auditor_status=_status(ann, f["id"])[0], auditor_note=_status(ann, f["id"])[1])
                       for f in report.get("findings", [])]
    return json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


# ---------------------------------------------------------------- Markdown


def md_cell(value: Any) -> str:
    """Texto seguro para una celda: sin saltos, pipes escapados y HTML neutralizado."""
    text = escape("" if value is None else str(value), quote=False)
    text = re.sub(r"\s+", " ", text).replace("`", "'").strip()
    # Escapa la sintaxis Markdown para que un texto no pueda crear enlaces, imágenes o énfasis.
    return re.sub(r"([\\|*_\[\]!#])", r"\\\1", text)


def _md_table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(md_cell(c) for c in r) + " |" for r in rows]
    return out


def to_markdown(report: dict[str, Any], annotations: dict[str, Any] | None = None) -> str:
    cfg = report["config"]
    m = lambda v: fmt_money(v, cfg)  # noqa: E731
    ann = clean_annotations(annotations or {}, report["findings"])
    k, v, tb = report["kpis"], report["journal_validation"], report["trial_balance"]
    lines = [
        "# Papel de trabajo — Auditoría del libro diario",
        "",
        f"- **Moneda:** {md_cell(cfg['currency'])}",
        f"- **Libro diario (SHA-256):** `{report['inputs']['journal']['sha256']}`",
    ]
    if "bank" in report["inputs"]:
        lines.append(f"- **Extracto bancario (SHA-256):** `{report['inputs']['bank']['sha256']}`")
    sev = k["findings_by_severity"]
    lines += [
        f"- **Asientos / líneas:** {k['entries']} / {k['lines']}",
        f"- **Total débito / crédito:** {m(v['total_debit'])} / {m(v['total_credit'])} "
        f"({'cuadrado' if v['balanced'] else 'DESCUADRADO por ' + m(v['difference'])})",
        f"- **Hallazgos:** {k['findings_total']} (HIGH {sev['HIGH']} · MEDIUM {sev['MEDIUM']} · LOW {sev['LOW']})",
        "",
        "## Hallazgos",
        "",
    ]
    lines += _md_table(["Severidad", "ID", "Hallazgo", "Detalle", "Importe", "Estado", "Nota del auditor"],
                       [[f["severity"], f["id"], f["title"], f["message"], m(f["amount"]),
                         STATUS_LABEL[_status(ann, f["id"])[0]], _status(ann, f["id"])[1]]
                        for f in report["findings"]] or [["—", "—", "Sin hallazgos", "", "", "", ""]])
    lines += ["", "## Balance de comprobación", ""]
    lines += _md_table(["Cuenta", "Nombre", "Débito", "Crédito", "Saldo deudor", "Saldo acreedor"],
                       [[r["account_code"], r["account_name"], m(r["debit"]), m(r["credit"]),
                         m(r["debit_balance"]), m(r["credit_balance"])] for r in tb["rows"]]
                       + [["TOTALES", "", m(tb["totals"]["debit"]), m(tb["totals"]["credit"]),
                           m(tb["totals"]["debit_balance"]), m(tb["totals"]["credit_balance"])]])
    rec = report.get("reconciliation")
    if rec:
        lines += ["", f"## Conciliación bancaria (cuenta {md_cell(rec['bank_account'])}, ±{rec['window_days']} días)", "",
                  f"- Movimientos libro / banco: {rec['book_movements']} / {rec['bank_movements']}",
                  f"- Total libro {m(rec['book_total'])} − pendientes libro {m(rec['pending_book_total'])} = "
                  f"total banco {m(rec['bank_total'])} − pendientes banco {m(rec['pending_bank_total'])}: "
                  f"**{'cuadra' if rec['proof_ok'] else 'NO cuadra'}**", "", "### Conciliadas", ""]
        lines += _md_table(["Tipo", "Libro", "Banco", "Importe", "Desfase (días)"],
                           [[x["type"], ", ".join(x["book_ids"]), ", ".join(x["bank_ids"]), m(x["amount"]),
                             x["max_date_diff_days"]] for x in rec["matched"]] or [["—", "", "", "", ""]])
        for title, key in (("Pendientes en libro", "pending_book"), ("Pendientes en banco", "pending_bank")):
            lines += ["", f"### {title}", ""]
            lines += _md_table(["ID", "Fecha", "Descripción", "Importe", "Clasificación"],
                               [[x["id"], x["date"], x["description"], m(x["amount"]), x["classification"]]
                                for x in rec[key]] or [["—", "", "", "", ""]])
    b = report["benford"]
    lines += ["", "## Ley de Benford (primer dígito)", "",
              f"- Muestra: {b['sample_size']} importes ≥ {md_cell(b['min_amount'])} · MAD: {b['mad']} · "
              f"{md_cell(b['conformity'])}" + (" · muestra pequeña" if b["small_sample"] else ""), ""]
    lines += _md_table(["Dígito", "Casos", "Observado", "Esperado", "|Dif.|"],
                       [[d["digit"], d["count"], f"{d['observed']:.4f}", f"{d['expected']:.4f}",
                         f"{d['abs_diff']:.4f}"] for d in b["digits"]])
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- HTML imprimible


def e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def benford_svg(b: dict[str, Any], width: int = 560, height: int = 220) -> str:
    """Barras = observado, línea = esperado. Solo números y etiquetas fijas: nada del usuario."""
    pad_l, pad_b, pad_t = 36, 26, 10
    plot_w, plot_h = width - pad_l - 10, height - pad_b - pad_t
    top = max([0.35] + [d["observed"] for d in b["digits"]])
    step = plot_w / 9
    y = lambda v: pad_t + plot_h - (v / top) * plot_h  # noqa: E731
    parts = [f'<svg class="benford" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="Distribución del primer dígito: observado frente a Benford">']
    for t in (0, 0.1, 0.2, 0.3):
        parts.append(f'<line x1="{pad_l}" x2="{width - 10}" y1="{y(t):.1f}" y2="{y(t):.1f}" class="grid"/>'
                     f'<text x="{pad_l - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{int(t * 100)}%</text>')
    pts = []
    for i, d in enumerate(b["digits"]):
        x = pad_l + i * step
        parts.append(f'<rect x="{x + step * 0.18:.1f}" y="{y(d["observed"]):.1f}" width="{step * 0.64:.1f}" '
                     f'height="{plot_h + pad_t - y(d["observed"]):.1f}" class="obs"><title>{d["digit"]}: '
                     f'{d["observed"] * 100:.1f}% observado, {d["expected"] * 100:.1f}% esperado</title></rect>'
                     f'<text x="{x + step / 2:.1f}" y="{height - 8}" text-anchor="middle">{d["digit"]}</text>')
        pts.append(f"{x + step / 2:.1f},{y(d['expected']):.1f}")
    parts.append(f'<polyline points="{" ".join(pts)}" class="exp"/></svg>')
    return "".join(parts)


HTML_CSS = """
body{font:13px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#1b1f24;margin:24px;max-width:1100px}
h1{font-size:20px;margin:0 0 6px}h2{font-size:16px;margin:28px 0 8px;border-bottom:1px solid #ccd2d9;padding-bottom:4px}
h3{font-size:14px;margin:16px 0 6px}
table{border-collapse:collapse;width:100%;margin:6px 0}th,td{border:1px solid #d5dae0;padding:4px 6px;text-align:left;vertical-align:top}
th{background:#f1f3f5}.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.sev{font-weight:700}.HIGH{color:#a4161a}.MEDIUM{color:#8a5a00}.LOW{color:#3d5a80}
.meta{color:#555}.ok{color:#17692f}.bad{color:#a4161a}code{font-size:11px;word-break:break-all}
svg.benford{width:100%;max-width:560px;height:auto}svg .grid{stroke:#e3e6ea}svg .obs{fill:#4c78a8}
svg .exp{fill:none;stroke:#e45756;stroke-width:2}svg text{font-size:11px;fill:#555}
.sign{margin-top:40px;display:flex;gap:60px}.sign div{border-top:1px solid #333;padding-top:4px;width:220px}
@media print{body{margin:0}h2{break-after:avoid}tr{break-inside:avoid}}
"""


def _html_table(headers: list[str], rows: list[list[tuple[Any, str]]]) -> str:
    head = "".join(f"<th>{e(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f'<td class="{e(cls)}">{e(v)}</td>' for v, cls in r) + "</tr>" for r in rows)
    if not rows:
        body = f'<tr><td colspan="{len(headers)}">—</td></tr>'
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def to_html(report: dict[str, Any], annotations: dict[str, Any] | None = None) -> str:
    cfg = report["config"]
    m = lambda v: fmt_money(v, cfg)  # noqa: E731
    ann = clean_annotations(annotations or {}, report["findings"])
    k, v, tb, b = report["kpis"], report["journal_validation"], report["trial_balance"], report["benford"]
    sev = k["findings_by_severity"]
    findings_rows = []
    for f in report["findings"]:
        st, note = _status(ann, f["id"])
        findings_rows.append([(f["severity"], f"sev {f['severity']}"), (f["id"], ""), (f["title"], ""),
                              (f["message"], ""), (m(f["amount"]), "num"), (STATUS_LABEL[st], ""), (note, "")])
    tb_rows = [[(r["account_code"], ""), (r["account_name"], ""), (m(r["debit"]), "num"), (m(r["credit"]), "num"),
                (m(r["debit_balance"]), "num"), (m(r["credit_balance"]), "num")] for r in tb["rows"]]
    t = tb["totals"]
    tb_rows.append([("Totales", "sev"), ("", ""), (m(t["debit"]), "num"), (m(t["credit"]), "num"),
                    (m(t["debit_balance"]), "num"), (m(t["credit_balance"]), "num")])
    inputs = f"<li>Libro diario SHA-256: <code>{e(report['inputs']['journal']['sha256'])}</code></li>"
    if "bank" in report["inputs"]:
        inputs += f"<li>Extracto bancario SHA-256: <code>{e(report['inputs']['bank']['sha256'])}</code></li>"
    balanced = (f'<span class="ok">cuadrado</span>' if v["balanced"]
                else f'<span class="bad">descuadrado por {e(m(v["difference"]))}</span>')
    parts = [
        "<!DOCTYPE html><html lang=\"es\"><head><meta charset=\"utf-8\">",
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>Papel de trabajo — auditoría</title><style>{HTML_CSS}</style></head><body>",
        "<h1>Papel de trabajo — Auditoría del libro diario</h1>",
        f"<ul class=\"meta\"><li>Moneda: {e(cfg['currency'])}</li>{inputs}"
        f"<li>Asientos / líneas: {e(k['entries'])} / {e(k['lines'])}</li>"
        f"<li>Total débito / crédito: {e(m(v['total_debit']))} / {e(m(v['total_credit']))} — {balanced}</li>"
        f"<li>Hallazgos: {e(k['findings_total'])} (HIGH {e(sev['HIGH'])} · MEDIUM {e(sev['MEDIUM'])} · "
        f"LOW {e(sev['LOW'])})</li></ul>",
        "<h2>Hallazgos</h2>",
        _html_table(["Severidad", "ID", "Hallazgo", "Detalle", "Importe", "Estado", "Nota del auditor"], findings_rows),
        "<h2>Balance de comprobación</h2>",
        _html_table(["Cuenta", "Nombre", "Débito", "Crédito", "Saldo deudor", "Saldo acreedor"], tb_rows),
    ]
    rec = report.get("reconciliation")
    if rec:
        proof = '<span class="ok">cuadra</span>' if rec["proof_ok"] else '<span class="bad">NO cuadra</span>'
        parts += [
            f"<h2>Conciliación bancaria (cuenta {e(rec['bank_account'])}, ±{e(rec['window_days'])} días)</h2>",
            f"<p>Total libro {e(m(rec['book_total']))} − pendientes libro {e(m(rec['pending_book_total']))} = "
            f"total banco {e(m(rec['bank_total']))} − pendientes banco {e(m(rec['pending_bank_total']))}: {proof}</p>",
            "<h3>Conciliadas</h3>",
            _html_table(["Tipo", "Libro", "Banco", "Importe", "Desfase (días)"],
                        [[(x["type"], ""), (", ".join(x["book_ids"]), ""), (", ".join(x["bank_ids"]), ""),
                          (m(x["amount"]), "num"), (x["max_date_diff_days"], "num")] for x in rec["matched"]]),
        ]
        for title, key in (("Pendientes en libro", "pending_book"), ("Pendientes en banco", "pending_bank")):
            parts += [f"<h3>{title}</h3>",
                      _html_table(["ID", "Fecha", "Descripción", "Importe", "Clasificación"],
                                  [[(x["id"], ""), (x["date"], ""), (x["description"], ""), (m(x["amount"]), "num"),
                                    (x["classification"], "")] for x in rec[key]])]
    parts += [
        "<h2>Ley de Benford (primer dígito)</h2>",
        f"<p>Muestra: {e(b['sample_size'])} importes ≥ {e(b['min_amount'])} · MAD {e(b['mad'])} · "
        f"{e(b['conformity'])}{' · muestra pequeña, resultado orientativo' if b['small_sample'] else ''}</p>",
        benford_svg(b),
        _html_table(["Dígito", "Casos", "Observado", "Esperado", "|Dif.|"],
                    [[(d["digit"], "num"), (d["count"], "num"), (f"{d['observed']:.4f}", "num"),
                      (f"{d['expected']:.4f}", "num"), (f"{d['abs_diff']:.4f}", "num")] for d in b["digits"]]),
        '<div class="sign"><div>Preparado por / fecha</div><div>Revisado por / fecha</div></div>',
        "</body></html>\n",
    ]
    return "".join(parts)


EXPORTERS = {
    "json": (to_json, "application/json", "papel-de-trabajo.json"),
    "markdown": (to_markdown, "text/markdown", "papel-de-trabajo.md"),
    "html": (to_html, "text/html", "papel-de-trabajo.html"),
}
