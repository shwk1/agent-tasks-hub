#!/usr/bin/env python3
"""Genera un dashboard HTML autocontenido (sin CDNs) a partir del status.json de scripts/check_forks.py."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from html import escape
from pathlib import Path
from typing import Any


def esc(value: Any) -> str:
    """Escapado estricto para texto y atributos (<, >, &, \", ')."""
    return escape("" if value is None else str(value), quote=True)


def safe_href(url: Any) -> str | None:
    """Solo enlaces http(s); bloquea javascript:, data:, etc."""
    if not isinstance(url, str):
        return None
    try:
        scheme = urllib.parse.urlsplit(url.strip()).scheme.lower()
    except ValueError:
        return None
    return url.strip() if scheme in ("http", "https") else None


def link(text: Any, url: Any) -> str:
    href = safe_href(url)
    if not href:
        return esc(text)
    return f'<a href="{esc(href)}" rel="noopener noreferrer" target="_blank">{esc(text)}</a>'


def _int(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def build_rows(status: dict[str, Any]) -> list[dict[str, Any]]:
    prs = [p for p in status.get("open_prs") or [] if isinstance(p, dict)]
    rows = []
    for fk in status.get("forks") or []:
        if not isinstance(fk, dict):
            continue
        owner = str(fk.get("owner") or str(fk.get("full_name") or "").split("/")[0])
        branches = [b for b in fk.get("branches") or [] if isinstance(b, dict)]
        active = max(branches, key=lambda b: _int(b.get("ahead_by")), default={})
        branch = str(active.get("name") or "")
        fork_prs = [p for p in prs if p.get("head_ref") == f"{owner}:{branch}"] or \
                   [p for p in prs if p.get("author") == owner or str(p.get("head_ref") or "").startswith(f"{owner}:")]
        rows.append({
            "owner": owner,
            "full_name": fk.get("full_name") or owner,
            "html_url": fk.get("html_url"),
            "branch": branch,
            "ahead_by": _int(active.get("ahead_by", fk.get("max_ahead_by"))),
            "task_files": _int(active.get("task_files_count")),
            "touched_tasks": [str(t) for t in fk.get("touched_tasks") or []],
            "last_commit": (active.get("last_commit") or {}).get("message") or "",
            "pr": fork_prs[0] if fork_prs else None,
            "pushed_at": str(fk.get("pushed_at") or ""),
        })
    return rows


def render_row(r: dict[str, Any]) -> str:
    pr = r["pr"]
    if pr:
        state = "Draft" if pr.get("draft") else "Abierto"
        pr_html = (f'<span class="pill {"draft" if pr.get("draft") else "open"}">{state}</span> '
                   + link(f"#{pr.get('number', '?')} {pr.get('title', '')}", pr.get("html_url")))
        pr_sort = f"1 {state}" if not pr.get("draft") else f"0 {state}"
    else:
        pr_html, pr_sort = '<span class="pill none">Sin PR</span>', "-1"
    tasks = " ".join(f'<code>{esc(t)}</code>' for t in r["touched_tasks"]) or '<span class="muted">—</span>'
    commit = f'<div class="sub">{esc(r["last_commit"])}</div>' if r["last_commit"] else ""
    return (
        "<tr>"
        f'<td data-sort="{esc(r["owner"].lower())}">{link(r["owner"], r["html_url"])}'
        f'<div class="sub">{esc(r["full_name"])}</div></td>'
        f'<td data-sort="{esc(r["branch"].lower())}"><code>{esc(r["branch"]) or "—"}</code>{commit}</td>'
        f'<td class="num" data-sort="{r["ahead_by"]}">{r["ahead_by"]}</td>'
        f'<td data-sort="{r["task_files"]}"><span class="num-inline">{r["task_files"]}</span> {tasks}</td>'
        f'<td data-sort="{esc(pr_sort)}">{pr_html}</td>'
        f'<td data-sort="{esc(r["pushed_at"])}"><time>{esc(r["pushed_at"]) or "—"}</time></td>'
        "</tr>"
    )


CSS = """
:root{--bg:#f6f7f9;--panel:#fff;--text:#1b1f24;--muted:#5d6672;--line:#dfe3e8;--accent:#0b63ce;
--ok-bg:#e3f4e8;--ok:#17692f;--warn-bg:#fdf1d8;--warn:#7a5200;--none-bg:#eceef1;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0f1216;--panel:#171b21;--text:#e6e9ee;
--muted:#9aa4b1;--line:#2a313a;--accent:#6aa9ff;--ok-bg:#163322;--ok:#7fd49a;--warn-bg:#3a2d10;--warn:#f0c46a;
--none-bg:#232930;color-scheme:dark}}
:root[data-theme=dark]{--bg:#0f1216;--panel:#171b21;--text:#e6e9ee;--muted:#9aa4b1;--line:#2a313a;--accent:#6aa9ff;
--ok-bg:#163322;--ok:#7fd49a;--warn-bg:#3a2d10;--warn:#f0c46a;--none-bg:#232930;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1200px;margin:0 auto;padding:32px 20px 48px}
header{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap;margin-bottom:24px}
h1{font-size:22px;margin:0 0 4px}
.muted,.sub{color:var(--muted)}.sub{font-size:13px;overflow-wrap:anywhere}
a{color:var(--accent)}
button{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:6px 12px;cursor:pointer}
button:focus-visible,input:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:24px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px}
.card .label{color:var(--muted);font-size:13px}.card .value{font-size:28px;font-weight:600;font-variant-numeric:tabular-nums}
.card .value.small{font-size:16px;padding-top:10px}
.toolbar{display:flex;gap:12px;align-items:center;margin-bottom:12px;flex-wrap:wrap}
input[type=search]{flex:1;min-width:220px;font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 12px}
.table-wrap{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow-x:auto}
table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
tbody tr:last-child td{border-bottom:0}
th button{border:0;background:none;padding:0;font-weight:600;font-size:13px;color:var(--muted)}
th[aria-sort] button::after{content:" \\2195";opacity:.5}
th[aria-sort=ascending] button::after{content:" \\2191";opacity:1}
th[aria-sort=descending] button::after{content:" \\2193";opacity:1}
.num,.num-inline{font-variant-numeric:tabular-nums}.num{text-align:right}
code{font:13px ui-monospace,SFMono-Regular,Consolas,monospace;background:var(--none-bg);border-radius:4px;padding:1px 5px;overflow-wrap:anywhere}
.pill{display:inline-block;font-size:12px;font-weight:600;border-radius:999px;padding:1px 8px}
.pill.open{background:var(--ok-bg);color:var(--ok)}.pill.draft{background:var(--warn-bg);color:var(--warn)}
.pill.none{background:var(--none-bg);color:var(--muted)}
.empty{padding:24px;text-align:center;color:var(--muted)}
"""

JS = """
(function(){
  var root=document.documentElement, btn=document.getElementById('theme');
  function dark(){return root.dataset.theme?root.dataset.theme==='dark':matchMedia('(prefers-color-scheme: dark)').matches;}
  function label(){btn.textContent=dark()?'Modo claro':'Modo oscuro';}
  try{var saved=localStorage.getItem('dash-theme'); if(saved) root.dataset.theme=saved;}catch(e){}
  label();
  btn.addEventListener('click',function(){root.dataset.theme=dark()?'light':'dark';
    try{localStorage.setItem('dash-theme',root.dataset.theme);}catch(e){} label();});

  var tbody=document.querySelector('#forks tbody'), rows=Array.prototype.slice.call(tbody.rows).filter(function(r){return !r.querySelector('.empty');});
  var count=document.getElementById('count'), filter=document.getElementById('filter');
  function applyFilter(){var q=filter.value.trim().toLowerCase(), n=0;
    rows.forEach(function(r){var show=!q||r.textContent.toLowerCase().indexOf(q)>=0; r.hidden=!show; if(show)n++;});
    count.textContent=n+' de '+rows.length+' forks';}
  filter.addEventListener('input',applyFilter); applyFilter();

  var ths=document.querySelectorAll('#forks th[data-type]');
  ths.forEach(function(th,idx){th.querySelector('button').addEventListener('click',function(){
    var asc=th.getAttribute('aria-sort')!=='ascending', num=th.dataset.type==='num';
    ths.forEach(function(o){o.setAttribute('aria-sort','none');});
    th.setAttribute('aria-sort',asc?'ascending':'descending');
    rows.sort(function(a,b){var x=a.cells[idx].dataset.sort, y=b.cells[idx].dataset.sort;
      var c=num?(parseFloat(x)||0)-(parseFloat(y)||0):x.localeCompare(y); return asc?c:-c;});
    rows.forEach(function(r){tbody.appendChild(r);});
  });});
})();
"""

COLUMNS = [("Propietario", "text"), ("Rama activa", "text"), ("Commits adelante", "num"),
           ("Archivos en tasks/", "num"), ("Estado de PR", "text"), ("Último push", "text")]


def render_html(status: dict[str, Any]) -> str:
    summary = status.get("summary") or {}
    rows = build_rows(status)
    total = _int(summary.get("total_forks", len(rows)))
    active = _int(summary.get("active_forks", sum(1 for r in rows if r["ahead_by"] > 0)))
    open_prs = _int(summary.get("open_prs", len(status.get("open_prs") or [])))
    updated = status.get("generated_at_utc") or "—"
    repo = status.get("repo") or "agent-tasks-hub"
    head = "".join(f'<th scope="col" data-type="{t}" aria-sort="none"><button type="button">{esc(n)}</button></th>'
                   for n, t in COLUMNS)
    body = "".join(render_row(r) for r in rows)
    empty = '' if rows else f'<tr><td class="empty" colspan="{len(COLUMNS)}">Todavía no hay forks registrados.</td></tr>'
    cards = [("Forks totales", total, ""), ("Forks con commits nuevos", active, ""),
             ("PRs abiertos", open_prs, ""), ("Última actualización (UTC)", updated, " small")]
    cards_html = "".join(f'<div class="card"><div class="label">{esc(l)}</div><div class="value{c}">{esc(v)}</div></div>'
                         for l, v, c in cards)
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:">
<title>Avance de forks — {esc(repo)}</title>
<style>{CSS}</style>
</head>
<body>
<main>
<header>
  <div><h1>Avance de forks</h1><div class="muted"><code>{esc(repo)}</code></div></div>
  <button type="button" id="theme" aria-label="Cambiar tema">Modo oscuro</button>
</header>
<section class="cards" aria-label="Resumen">{cards_html}</section>
<div class="toolbar">
  <input type="search" id="filter" placeholder="Filtrar por propietario, rama, tarea o PR…" aria-label="Filtrar forks">
  <span id="count" class="muted" aria-live="polite"></span>
</div>
<div class="table-wrap">
<table id="forks">
<thead><tr>{head}</tr></thead>
<tbody>{body}{empty}</tbody>
</table>
</div>
</main>
<script>{JS}</script>
</body>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Genera dashboard.html desde status.json")
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--output", type=Path, default=Path("dashboard.html"))
    args = p.parse_args(argv)
    try:
        status = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(status, dict):
            raise ValueError("el JSON raíz debe ser un objeto")
        args.output.write_text(render_html(status), encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Dashboard escrito en {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
