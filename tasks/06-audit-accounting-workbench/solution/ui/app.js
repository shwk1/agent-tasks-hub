// Audit Accounting Workbench — UI sin dependencias. Los datos solo se insertan con textContent / createElement.
(function () {
  'use strict';
  var ANN_KEY = 'awb.annotations.v1';
  var STATUS = { open: 'Abierto', explained: 'Explicado', exception: 'Excepción' };
  var state = { journal: null, bank: null, report: null, annotations: loadAnnotations() };

  function $(id) { return document.getElementById(id); }
  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'text') node.textContent = attrs[k];
      else if (k === 'class') node.className = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { if (c != null) node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return node;
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function loadAnnotations() {
    try { return JSON.parse(localStorage.getItem(ANN_KEY) || '{}') || {}; } catch (e) { return {}; }
  }
  function saveAnnotations() {
    try { localStorage.setItem(ANN_KEY, JSON.stringify(state.annotations)); } catch (e) { /* almacenamiento no disponible */ }
  }

  function setStatus(msg, isError) {
    var s = $('status'); s.textContent = msg; s.className = 'status' + (isError ? ' error' : '');
  }

  // Formato monetario sobre el texto canónico ("-1234.50"), sin pasar por float.
  function money(v) {
    if (v === null || v === undefined) return '—';
    var cfg = state.report.config, s = String(v), neg = s.charAt(0) === '-';
    s = s.replace(/^[+-]/, '');
    var parts = s.split('.'), whole = parts[0], groups = [];
    while (whole.length > 3) { groups.unshift(whole.slice(-3)); whole = whole.slice(0, -3); }
    groups.unshift(whole);
    var out = groups.join(cfg.thousands_separator) + (parts[1] !== undefined ? cfg.decimal_separator + parts[1] : '');
    return (neg ? '-' : '') + out;
  }

  // ------------------------------------------------------------ carga de datos
  function readFile(input, kind) {
    var f = input.files && input.files[0];
    if (!f) return;
    var reader = new FileReader();
    reader.onload = function () {
      state[kind] = { text: String(reader.result), name: f.name, format: /\.json$/i.test(f.name) ? 'json' : 'csv' };
      $(kind + '-name').textContent = f.name + ' (' + Math.ceil(f.size / 1024) + ' KB)';
      $('analyze').disabled = !state.journal;
      setStatus('');
    };
    reader.onerror = function () { setStatus('No se pudo leer ' + f.name, true); };
    reader.readAsText(f);
  }
  $('journal-file').addEventListener('change', function () { readFile(this, 'journal'); });
  $('bank-file').addEventListener('change', function () { readFile(this, 'bank'); });

  $('load-fixtures').addEventListener('click', function () {
    fetch('/api/fixtures').then(function (r) { return r.json(); }).then(function (d) {
      state.journal = { text: d.journal, name: d.journal_name, format: 'csv' };
      state.bank = { text: d.bank, name: d.bank_name, format: 'csv' };
      $('journal-name').textContent = d.journal_name + ' (ejemplo)';
      $('bank-name').textContent = d.bank_name + ' (ejemplo)';
      $('analyze').disabled = false;
      analyze();
    }).catch(function () { setStatus('No se pudieron cargar los datos de ejemplo', true); });
  });

  function readConfig() {
    var cfg = {};
    document.querySelectorAll('[data-cfg]').forEach(function (inp) {
      if (inp.value.trim() !== '') cfg[inp.dataset.cfg] = inp.value.trim();
    });
    return cfg;
  }

  function analyze() {
    if (!state.journal) return;
    setStatus('Analizando…');
    fetch('/api/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        journal: state.journal.text, journal_format: state.journal.format,
        bank: state.bank ? state.bank.text : null, config: readConfig()
      })
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
      .then(function (res) {
        if (!res.ok) throw new Error(res.data.error || 'error desconocido');
        state.report = res.data;
        render();
        var k = res.data.kpis;
        setStatus('Análisis completo: ' + k.findings_total + ' hallazgos.');
      })
      .catch(function (e) { setStatus('Error: ' + e.message, true); });
  }
  $('analyze').addEventListener('click', analyze);

  // ------------------------------------------------------------ render
  function render() {
    $('results').hidden = false;
    renderKpis(); renderFindings(); renderTrialBalance(); renderReconciliation(); renderBenford();
  }

  function kpi(label, value, cls) {
    return el('div', { class: 'kpi' }, [el('div', { class: 'label', text: label }), el('div', { class: 'value ' + (cls || ''), text: String(value) })]);
  }
  function renderKpis() {
    var r = state.report, k = r.kpis, v = r.journal_validation, box = $('kpis'), sev = k.findings_by_severity;
    clear(box);
    box.appendChild(kpi('Asientos / líneas', k.entries + ' / ' + k.lines));
    box.appendChild(kpi('Partida doble', v.balanced ? 'Cuadrado' : 'Descuadre ' + money(v.difference), v.balanced ? 'good' : 'bad'));
    box.appendChild(kpi('Hallazgos HIGH', sev.HIGH, sev.HIGH ? 'bad' : 'good'));
    box.appendChild(kpi('MEDIUM / LOW', sev.MEDIUM + ' / ' + sev.LOW));
    if (r.reconciliation) {
      box.appendChild(kpi('Conciliadas', r.reconciliation.matched_count));
      box.appendChild(kpi('Pendientes libro / banco', k.pending_book + ' / ' + k.pending_bank));
    }
    box.appendChild(kpi('Benford (MAD)', k.benford_mad === null ? '—' : k.benford_mad, r.benford.alert ? 'bad' : ''));
  }

  function table(tableEl, headers, rows, numericCols) {
    clear(tableEl);
    numericCols = numericCols || [];
    var thead = el('thead', {}, [el('tr', {}, headers.map(function (h, i) {
      return el('th', { scope: 'col', class: numericCols.indexOf(i) >= 0 ? 'num' : '', text: h });
    }))]);
    var tbody = el('tbody');
    rows.forEach(function (row) {
      var tr = el('tr', row.cls ? { class: row.cls } : {});
      (row.cells || row).forEach(function (c, i) {
        var td = el('td', { class: numericCols.indexOf(i) >= 0 ? 'num' : '' });
        if (c instanceof Node) td.appendChild(c); else td.textContent = c == null ? '' : String(c);
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    if (!rows.length) tbody.appendChild(el('tr', {}, [el('td', { colspan: String(headers.length), class: 'muted', text: 'Sin datos' })]));
    tableEl.appendChild(thead); tableEl.appendChild(tbody);
  }

  function annotation(id) { return state.annotations[id] || { status: 'open', note: '' }; }
  function setAnnotation(id, patch) {
    var a = annotation(id);
    state.annotations[id] = { status: patch.status || a.status, note: patch.note !== undefined ? patch.note : a.note };
    saveAnnotations();
  }

  function renderFindings() {
    var sevF = $('f-sev').value, stF = $('f-status').value, q = $('f-text').value.trim().toLowerCase();
    var all = state.report.findings;
    var rows = all.filter(function (f) {
      var a = annotation(f.id);
      var hay = [f.id, f.title, f.message, f.entry_ids.join(' ')].join(' ').toLowerCase();
      return (!sevF || f.severity === sevF) && (!stF || a.status === stF) && (!q || hay.indexOf(q) >= 0);
    }).map(function (f) {
      var a = annotation(f.id);
      var sel = el('select', { 'aria-label': 'Estado de ' + f.id });
      Object.keys(STATUS).forEach(function (s) {
        var o = el('option', { value: s, text: STATUS[s] }); if (s === a.status) o.selected = true; sel.appendChild(o);
      });
      sel.addEventListener('change', function () { setAnnotation(f.id, { status: sel.value }); if (stF) renderFindings(); });
      var note = el('textarea', { 'aria-label': 'Nota del auditor para ' + f.id, maxlength: '4000', placeholder: 'Nota…' });
      note.value = a.note;
      note.addEventListener('input', function () { setAnnotation(f.id, { note: note.value }); });
      return [el('span', { class: 'pill ' + f.severity, text: f.severity }),
              el('div', {}, [el('strong', { text: f.title }), el('div', { class: 'fid', text: f.id })]),
              f.message, money(f.amount), sel, note];
    });
    table($('findings-table'), ['Severidad', 'Hallazgo', 'Detalle', 'Importe', 'Estado', 'Nota del auditor'], rows, [3]);
    $('f-count').textContent = rows.length + ' de ' + all.length;
  }
  ['f-sev', 'f-status'].forEach(function (id) { $(id).addEventListener('change', renderFindings); });
  $('f-text').addEventListener('input', renderFindings);

  function renderTrialBalance() {
    var tb = state.report.trial_balance, t = tb.totals;
    var rows = tb.rows.map(function (r) {
      return [r.account_code, r.account_name, money(r.debit), money(r.credit), money(r.debit_balance), money(r.credit_balance)];
    });
    rows.push({ cls: 'total', cells: ['Totales', '', money(t.debit), money(t.credit), money(t.debit_balance), money(t.credit_balance)] });
    table($('tb-table'), ['Cuenta', 'Nombre', 'Débito', 'Crédito', 'Saldo deudor', 'Saldo acreedor'], rows, [2, 3, 4, 5]);
    var p = $('tb-summary'); clear(p);
    p.appendChild(document.createTextNode('Moneda: ' + state.report.config.currency + ' · '));
    p.appendChild(el('span', { class: tb.balanced ? 'ok' : 'bad', text: tb.balanced ? 'Saldos cuadrados' : 'Saldos descuadrados por ' + money(tb.difference) }));
  }

  function renderReconciliation() {
    var box = $('rec-content'), rec = state.report.reconciliation;
    clear(box);
    if (!rec) { box.appendChild(el('p', { class: 'muted', text: 'Cargue un extracto bancario para conciliar.' })); return; }
    box.appendChild(el('ul', { class: 'summary-list' }, [
      el('li', { text: 'Cuenta bancaria del libro: ' + rec.bank_account + ' · ventana ±' + rec.window_days + ' días' }),
      el('li', { text: 'Movimientos libro / banco: ' + rec.book_movements + ' / ' + rec.bank_movements }),
      el('li', {}, ['Total libro ' + money(rec.book_total) + ' − pendientes libro ' + money(rec.pending_book_total) +
        ' = total banco ' + money(rec.bank_total) + ' − pendientes banco ' + money(rec.pending_bank_total) + ': ',
        el('span', { class: rec.proof_ok ? 'ok' : 'bad', text: rec.proof_ok ? 'cuadra' : 'no cuadra' })])
    ]));
    var t1 = el('table'), t2 = el('table'), t3 = el('table');
    box.appendChild(el('h3', { text: 'Conciliadas (' + rec.matched.length + ')' }));
    box.appendChild(el('div', { class: 'table-wrap' }, [t1]));
    table(t1, ['Tipo', 'Libro', 'Banco', 'Importe', 'Desfase (días)'], rec.matched.map(function (m) {
      return [m.type, m.book_ids.join(' + '), m.bank_ids.join(' + '), money(m.amount), m.max_date_diff_days];
    }), [3, 4]);
    [['Pendientes en libro', rec.pending_book, t2], ['Pendientes en banco', rec.pending_bank, t3]].forEach(function (x) {
      box.appendChild(el('h3', { text: x[0] + ' (' + x[1].length + ')' }));
      box.appendChild(el('div', { class: 'table-wrap' }, [x[2]]));
      table(x[2], ['ID', 'Fecha', 'Descripción', 'Importe', 'Clasificación'], x[1].map(function (p) {
        return [p.id, p.date, p.description, money(p.amount), p.classification];
      }), [3]);
    });
  }

  function svg(tag, attrs) {
    var n = document.createElementNS('http://www.w3.org/2000/svg', tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    return n;
  }
  function renderBenford() {
    var b = state.report.benford, box = $('benford-chart');
    clear(box);
    var W = 720, H = 280, L = 44, B = 30, T = 12, pw = W - L - 12, ph = H - B - T;
    var top = Math.max.apply(null, [0.35].concat(b.digits.map(function (d) { return d.observed; })));
    var y = function (v) { return T + ph - (v / top) * ph; }, step = pw / 9;
    var root = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'aria-label': 'Primer dígito: distribución observada frente a la ley de Benford' });
    [0, 0.1, 0.2, 0.3].forEach(function (t) {
      root.appendChild(svg('line', { x1: L, x2: W - 12, y1: y(t), y2: y(t), class: 'grid' }));
      var lab = svg('text', { x: L - 8, y: y(t) + 4, 'text-anchor': 'end' }); lab.textContent = Math.round(t * 100) + '%'; root.appendChild(lab);
    });
    var pts = [];
    b.digits.forEach(function (d, i) {
      var x = L + i * step, bar = svg('rect', { x: x + step * 0.2, y: y(d.observed), width: step * 0.6, height: T + ph - y(d.observed), class: 'obs' });
      var tip = svg('title'); tip.textContent = d.digit + ': ' + (d.observed * 100).toFixed(1) + '% observado (' + d.count + '), ' + (d.expected * 100).toFixed(1) + '% esperado';
      bar.appendChild(tip); root.appendChild(bar);
      var lab = svg('text', { x: x + step / 2, y: H - 10, 'text-anchor': 'middle' }); lab.textContent = d.digit; root.appendChild(lab);
      pts.push((x + step / 2) + ',' + y(d.expected));
    });
    root.appendChild(svg('polyline', { points: pts.join(' '), class: 'exp' }));
    pts.forEach(function (p) { var xy = p.split(','); root.appendChild(svg('circle', { cx: xy[0], cy: xy[1], r: 3.5, class: 'dot' })); });
    box.appendChild(root);
    var s = $('benford-summary'); clear(s);
    s.appendChild(document.createTextNode('Muestra: ' + b.sample_size + ' importes ≥ ' + b.min_amount + ' · MAD ' + (b.mad === null ? '—' : b.mad) + ' · '));
    s.appendChild(el('span', { class: b.alert ? 'bad' : 'ok', text: b.conformity }));
    if (b.small_sample) s.appendChild(document.createTextNode(' · muestra pequeña: resultado orientativo'));
    table($('benford-table'), ['Dígito', 'Casos', 'Observado', 'Esperado', '|Dif.|'], b.digits.map(function (d) {
      return [d.digit, d.count, (d.observed * 100).toFixed(2) + '%', (d.expected * 100).toFixed(2) + '%', (d.abs_diff * 100).toFixed(2) + ' pp'];
    }), [0, 1, 2, 3, 4]);
  }

  // ------------------------------------------------------------ pestañas
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role=tab]'));
  function selectTab(tab) {
    tabs.forEach(function (t) {
      var on = t === tab;
      t.setAttribute('aria-selected', on ? 'true' : 'false');
      t.tabIndex = on ? 0 : -1;
      $(t.getAttribute('aria-controls')).hidden = !on;
    });
  }
  tabs.forEach(function (t, i) {
    t.addEventListener('click', function () { selectTab(t); });
    t.addEventListener('keydown', function (e) {
      var d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
      if (d) { var n = tabs[(i + d + tabs.length) % tabs.length]; selectTab(n); n.focus(); }
    });
  });

  // ------------------------------------------------------------ exportación
  document.querySelectorAll('[data-export]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var fmt = btn.dataset.export;
      fetch('/api/export', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ format: fmt, report: state.report, annotations: state.annotations })
      }).then(function (r) {
        if (!r.ok) return r.json().then(function (d) { throw new Error(d.error); });
        var name = (r.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/);
        return r.blob().then(function (blob) {
          var a = el('a', { href: URL.createObjectURL(blob), download: name ? name[1] : 'papel-de-trabajo' });
          document.body.appendChild(a); a.click(); a.remove();
          setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
          setStatus('Exportado ' + a.download);
        });
      }).catch(function (e) { setStatus('Error al exportar: ' + e.message, true); });
    });
  });
})();
