/* Atelier maquette : dessiner les volumes de chaque niveau et placer les ouvertures, sur un plan vu de dessus,
   avec la maquette 3D qui suit en direct et le plan de l'architecte en calque. Unités : mètres ; la rue (façade) est en bas. */
(function () {
  'use strict';
  function start() {
  var root = document.getElementById('at'); if (!root || !window.Maison3D) return;
  var CFG = JSON.parse(document.getElementById('at-data').textContent), T = JSON.parse(document.getElementById('at-t').textContent);
  var M3 = window.Maison3D, NS = 'http://www.w3.org/2000/svg';
  var svg = document.getElementById('at-svg'), insp = document.getElementById('at-insp'), hint = document.getElementById('at-hint');
  var HM = CFG.hm, fh = HM.fh || 3, CAN = !!CFG.can;
  var D = CFG.data ? JSON.parse(JSON.stringify(CFG.data)) : M3.autoCustom(HM);
  var fresh = !CFG.data;
  var lvl = 0, tool = 'sel', sel = null, undo = [], redo = [], dirty = fresh, view = null;
  var CQ = CFG.calque ? JSON.parse(JSON.stringify(CFG.calque)) : null, cqImg = null, cqHidden = false, cqMode = null, cqPts = [];
  var DEFW = { fen: 1.2, porte: 0.9, baie: 2.4, garage: 2.6 };
  var KCOL = { fen: '#4D8FB8', porte: '#8A5A2E', baie: '#2E9CB8', garage: '#5D636D' };

  function r2(v) { return Math.round(v * 10) / 10; }
  function el(n, a, p) { var e = document.createElementNS(NS, n); for (var k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; }
  function h(tag, a, html) { var e = document.createElement(tag); for (var k in a) e.setAttribute(k, a[k]); if (html != null) e.innerHTML = html; return e; }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function block(id) { return D.blocks.filter(function (b) { return b.id === id; })[0]; }
  function topF() { return D.blocks.reduce(function (a, b) { return Math.max(a, b.f0 + b.nf); }, 1); }
  function onLvl(b, f) { return b.f0 <= f && f < b.f0 + b.nf; }
  function lvName(f) { return f === 0 ? T.lv0 : T.lvn.replace('__N__', f); }
  function sideLen(b, s) { return s === 's' || s === 'n' ? b.w : b.d; }
  function sideAB(b, s) {   // mêmes côtés que le moteur 3D : u mesuré depuis a
    return s === 's' ? [[b.x, b.z + b.d], [b.x + b.w, b.z + b.d]] : s === 'n' ? [[b.x + b.w, b.z], [b.x, b.z]]
      : s === 'e' ? [[b.x + b.w, b.z + b.d], [b.x + b.w, b.z]] : [[b.x, b.z], [b.x, b.z + b.d]];
  }
  function snapshot() { undo.push(JSON.stringify(D)); if (undo.length > 80) undo.shift(); redo = []; }
  function changed() { dirty = true; status(T.dirty); render(); update3d(); }
  function newId() { var i = 1; while (block('b' + i)) i++; return 'b' + i; }

  /* -------------------------------------------------- vue du plan */
  function fitView() {
    var x0 = Infinity, z0 = Infinity, x1 = -Infinity, z1 = -Infinity;
    D.blocks.forEach(function (b) { x0 = Math.min(x0, b.x); z0 = Math.min(z0, b.z); x1 = Math.max(x1, b.x + b.w); z1 = Math.max(z1, b.z + b.d); });
    if (!isFinite(x0)) { x0 = 0; z0 = 0; x1 = 12; z1 = 10; }
    var cx = (x0 + x1) / 2, cz = (z0 + z1) / 2, r = svg.getBoundingClientRect(), asp = r.width && r.height ? r.width / r.height : 1.3;
    var w = Math.max(x1 - x0 + 8, 16), hh = Math.max(z1 - z0 + 8, 12);
    if (w / hh < asp) w = hh * asp; else hh = w / asp;
    view = { x: cx - w / 2, z: cz - hh / 2, w: w, h: hh };
    svg.setAttribute('viewBox', [view.x, view.z, view.w, view.h].join(' '));
  }
  function pt(e) {
    var p = svg.createSVGPoint(); p.x = e.clientX; p.y = e.clientY;
    var q = p.matrixTransform(svg.getScreenCTM().inverse()); return [q.x, q.y];
  }
  function px(n) { return view.w / (svg.getBoundingClientRect().width || 600) * n; }   // n pixels écran, en mètres

  function render() {
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    var g0 = el('g', {}, svg);
    // grille : 1 m, 5 m
    for (var x = Math.floor(view.x); x <= view.x + view.w; x++) el('line', { x1: x, y1: view.z, x2: x, y2: view.z + view.h, class: x % 5 === 0 ? 'g5' : 'g1' }, g0);
    for (var z = Math.floor(view.z); z <= view.z + view.h; z++) el('line', { x1: view.x, y1: z, x2: view.x + view.w, y2: z, class: z % 5 === 0 ? 'g5' : 'g1' }, g0);
    // calque
    if (CQ && cqImg && !cqHidden) {
      el('image', { href: CQ.url, x: 0, y: 0, width: cqImg.width, height: cqImg.height, opacity: CQ.alpha, class: 'cq',
        transform: 'translate(' + CQ.x + ' ' + CQ.z + ') rotate(' + CQ.rot + ') scale(' + CQ.scale + ')', preserveAspectRatio: 'none' }, svg);
    }
    // la rue
    var zb = D.blocks.reduce(function (a, b) { return Math.max(a, b.z + b.d); }, 0);
    var st = el('text', { x: view.x + view.w / 2, y: Math.min(zb + 2.6, view.z + view.h - px(10)), class: 'street', 'font-size': px(12) }, svg); st.textContent = '↓ ' + T.street;
    // volumes du niveau inférieur, en fantôme
    D.blocks.forEach(function (b) { if (!onLvl(b, lvl) && b.f0 + b.nf <= lvl && b.f0 + b.nf === lvl) el('rect', { x: b.x, y: b.z, width: b.w, height: b.d, class: 'ghost' }, svg); });
    // volumes du niveau
    D.blocks.forEach(function (b) {
      if (!onLvl(b, lvl)) return;
      var s = sel && sel.t === 'b' && sel.id === b.id;
      var r = el('rect', { x: b.x, y: b.z, width: b.w, height: b.d, class: 'blk k-' + b.kind + (s ? ' on' : ''), 'data-b': b.id, 'stroke-width': px(s ? 2.5 : 1.6) }, svg);
      r.style.cursor = CAN ? 'move' : 'default';
      var t = el('text', { x: b.x + b.w / 2, y: b.z + b.d / 2, class: 'lbl', 'font-size': px(12.5) }, svg);
      t.textContent = T[b.kind] + ' · ' + r2(b.w) + ' × ' + r2(b.d) + ' m';
      var t2 = el('text', { x: b.x + b.w / 2, y: b.z + b.d / 2 + px(16), class: 'lbl2', 'font-size': px(11) }, svg);
      t2.textContent = b.nf > 1 ? lvName(b.f0) + ' → ' + lvName(b.f0 + b.nf - 1) : lvName(b.f0);
    });
    // ouvertures du niveau
    D.openings.forEach(function (q, i) {
      var b = block(q.b); if (!b || q.f !== lvl) return;
      var ab = sideAB(b, q.side), L = sideLen(b, q.side), dx = (ab[1][0] - ab[0][0]) / L, dz = (ab[1][1] - ab[0][1]) / L;
      var a = [ab[0][0] + dx * (q.u - q.w / 2), ab[0][1] + dz * (q.u - q.w / 2)], c = [ab[0][0] + dx * (q.u + q.w / 2), ab[0][1] + dz * (q.u + q.w / 2)];
      var on = sel && sel.t === 'o' && sel.i === i;
      el('line', { x1: a[0], y1: a[1], x2: c[0], y2: c[1], class: 'op' + (on ? ' on' : ''), stroke: KCOL[q.k], 'stroke-width': px(on ? 9 : 7), 'data-o': i }, svg);
    });
    // poignées du volume choisi
    if (sel && sel.t === 'b' && CAN) {
      var b = block(sel.id);
      if (b && onLvl(b, lvl)) [[b.x, b.z], [b.x + b.w, b.z], [b.x + b.w, b.z + b.d], [b.x, b.z + b.d]].forEach(function (c, k) {
        el('circle', { cx: c[0], cy: c[1], r: px(9), class: 'hdl', 'data-h': k, 'stroke-width': px(2) }, svg);
      });
    }
    // points de mise à l'échelle
    cqPts.forEach(function (p) { el('circle', { cx: p[0], cy: p[1], r: px(6), class: 'cqpt' }, svg); });
    if (cqPts.length === 2) el('line', { x1: cqPts[0][0], y1: cqPts[0][1], x2: cqPts[1][0], y2: cqPts[1][1], class: 'cqln', 'stroke-width': px(2) }, svg);
    levels(); summary(); setHint();
  }

  function levels() {
    var box = document.getElementById('at-levels'), n = Math.max(topF() + (CAN ? 1 : 0), 1);
    box.innerHTML = '';
    for (var f = 0; f < n; f++) {
      var b = h('button', { type: 'button', role: 'tab', 'aria-selected': f === lvl ? 'true' : 'false' }, esc(lvName(f)) + (f >= topF() ? ' +' : ''));
      (function (f) { b.addEventListener('click', function () { lvl = f; sel = null; render(); inspect(); }); })(f);
      box.appendChild(b);
    }
  }
  function summary() {
    var area = 0; D.blocks.forEach(function (b) { if (b.f0 === 0) area += b.w * b.d; });
    document.getElementById('at-sum').innerHTML = '<div><dt>' + esc(T.s_area) + '</dt><dd>' + Math.round(area) + ' m²</dd></div><div><dt>' + esc(T.s_lv) + '</dt><dd>' + topF() +
      '</dd></div><div><dt>' + esc(T.s_bl) + '</dt><dd>' + D.blocks.length + '</dd></div><div><dt>' + esc(T.s_op) + '</dt><dd>' + D.openings.length + '</dd></div>';
  }
  function setHint() {
    hint.textContent = cqMode === 'scale' ? (cqPts.length ? T.h_scale2 : T.h_scale1) : cqMode === 'move' ? T.h_move
      : tool !== 'sel' ? T.h_op.replace('__K__', (tool === 'garage' ? T.pgarage : T[tool]).toLowerCase()) : (fresh && !sel ? T.start : T.h_sel);
  }

  /* -------------------------------------------------- inspecteur */
  function field(lab, inp) { var w = h('label', { class: 'at-f' }); w.appendChild(h('span', {}, esc(lab))); w.appendChild(inp); return w; }
  function num(v, lo, hi, step, on) { var i = h('input', { type: 'number', min: lo, max: hi, step: step, value: r2(v), inputmode: 'decimal' }); i.disabled = !CAN;
    i.addEventListener('change', function () { var x = parseFloat(String(i.value).replace(',', '.')); if (isNaN(x)) return; snapshot(); on(Math.max(lo, Math.min(hi, x))); changed(); inspect(); }); return i; }
  function pick(opts, v, on) { var s = h('select', {}); s.disabled = !CAN; opts.forEach(function (o) { var op = h('option', { value: o[0] }, esc(o[1])); if (String(o[0]) === String(v)) op.selected = true; s.appendChild(op); });
    s.addEventListener('change', function () { snapshot(); on(s.value); changed(); inspect(); }); return s; }
  function inspect() {
    insp.innerHTML = '';
    if (cqMode === 'scale' && cqPts.length === 2) {
      var d0 = Math.hypot(cqPts[1][0] - cqPts[0][0], cqPts[1][1] - cqPts[0][1]), inp = h('input', { type: 'number', min: 0.5, max: 200, step: 0.01, value: r2(d0), inputmode: 'decimal' });
      insp.appendChild(field(T.real, inp));
      var ok = h('button', { type: 'button', class: 'btn small' }, esc(T.ok)), no = h('button', { type: 'button', class: 'btn ghost small' }, esc(T.cancel));
      ok.addEventListener('click', function () { var real = parseFloat(String(inp.value).replace(',', '.')); if (real > 0 && d0 > 0.01) scaleCalque(real / d0); endCq(); });
      no.addEventListener('click', endCq);
      var row = h('div', { class: 'at-row' }); row.appendChild(ok); row.appendChild(no); insp.appendChild(row); inp.focus(); return;
    }
    if (!sel) { insp.appendChild(h('p', { class: 'muted small' }, esc(T.empty))); return; }
    if (sel.t === 'b') {
      var b = block(sel.id); if (!b) { sel = null; return inspect(); }
      var head = h('div', { class: 'at-ih' }, '<b>' + esc(T[b.kind]) + '</b>'); insp.appendChild(head);
      var g = h('div', { class: 'at-fs' });
      g.appendChild(field(T.kind, pick([['maison', T.maison], ['garage', T.garage], ['annexe', T.annexe]], b.kind, function (v) { b.kind = v; })));
      g.appendChild(field(T.w, num(b.w, 1, 80, 0.1, function (v) { b.w = v; clampOps(b); })));
      g.appendChild(field(T.d, num(b.d, 1, 80, 0.1, function (v) { b.d = v; clampOps(b); })));
      var lv = []; for (var f = 0; f < 7; f++) lv.push([f, lvName(f)]);
      g.appendChild(field(T.f0, pick(lv, b.f0, function (v) { var nv = +v; if (nv > 0 && !D.blocks.some(function (x) { return x !== b && x.f0 === 0; })) { alertHint(T.noground); return; } b.f0 = nv; dropOps(b); })));
      g.appendChild(field(T.nf, pick([[1, 1], [2, 2], [3, 3], [4, 4], [5, 5], [6, 6]], b.nf, function (v) { b.nf = +v; dropOps(b); })));
      var cov = D.blocks.some(function (x) { return x !== b && x.f0 === b.f0 + b.nf && x.x < b.x + b.w && x.x + x.w > b.x && x.z < b.z + b.d && x.z + x.d > b.z; });
      g.appendChild(field(T.roof, pick([['dalle', T.dalle], ['tole', T.tole], ['tuile', T.tuile]], b.roof, function (v) { b.roof = v; })));
      insp.appendChild(g);
      if (cov) insp.appendChild(h('p', { class: 'muted small' }, esc(T.under)));
      if (CAN) {
        var row2 = h('div', { class: 'at-row' }), up = h('button', { type: 'button', class: 'btn ghost small' }, esc(T.up)), del = h('button', { type: 'button', class: 'btn ghost small danger' }, esc(T.del));
        up.addEventListener('click', function () { snapshot(); var nb = { id: newId(), x: r2(b.x + b.w * 0.1), z: r2(b.z + b.d * 0.12), w: r2(b.w * 0.8), d: r2(b.d * 0.76), f0: b.f0 + b.nf, nf: 1, roof: 'dalle', kind: 'maison' };
          D.blocks.push(nb); lvl = nb.f0; sel = { t: 'b', id: nb.id }; changed(); inspect(); });
        del.addEventListener('click', function () { removeSel(); });
        row2.appendChild(up); row2.appendChild(del); insp.appendChild(row2);
      }
    } else {
      var q = D.openings[sel.i]; if (!q) { sel = null; return inspect(); }
      var bb = block(q.b), L = sideLen(bb, q.side);
      insp.appendChild(h('div', { class: 'at-ih' }, '<b>' + esc(q.k === 'garage' ? T.pgarage : T[q.k]) + '</b>'));
      var g2 = h('div', { class: 'at-fs' });
      g2.appendChild(field(T.kind, pick([['fen', T.fen], ['porte', T.porte], ['baie', T.baie], ['garage', T.pgarage]], q.k, function (v) { q.k = v; })));
      g2.appendChild(field(T.ow, num(q.w, 0.4, Math.min(L, 12), 0.05, function (v) { q.w = v; q.u = Math.max(v / 2, Math.min(L - v / 2, q.u)); })));
      g2.appendChild(field(T.ou, num(q.u - q.w / 2, 0, L - q.w, 0.05, function (v) { q.u = v + q.w / 2; })));
      insp.appendChild(g2);
      if (CAN) { var d2 = h('button', { type: 'button', class: 'btn ghost small danger' }, esc(T.del)); d2.addEventListener('click', removeSel); insp.appendChild(d2); }
    }
  }
  function alertHint(t) { hint.textContent = t; hint.classList.add('warn'); setTimeout(function () { hint.classList.remove('warn'); setHint(); }, 2600); }
  function clampOps(b) { D.openings.forEach(function (q) { if (q.b !== b.id) return; var L = sideLen(b, q.side); q.w = Math.min(q.w, L - 0.2); q.u = Math.max(q.w / 2, Math.min(L - q.w / 2, q.u)); }); }
  function dropOps(b) { D.openings = D.openings.filter(function (q) { return q.b !== b.id || onLvl(b, q.f); }); }
  function removeSel() {
    if (!sel || !CAN) return; snapshot();
    if (sel.t === 'b') {
      var b = block(sel.id);
      if (b && b.f0 === 0 && !D.blocks.some(function (x) { return x !== b && x.f0 === 0; })) { undo.pop(); alertHint(T.noground); return; }
      D.blocks = D.blocks.filter(function (x) { return x.id !== sel.id; }); D.openings = D.openings.filter(function (q) { return q.b !== sel.id; });
    } else D.openings.splice(sel.i, 1);
    sel = null; changed(); inspect();
  }

  /* -------------------------------------------------- gestes sur le plan */
  var drag = null;
  function nearestSide(p) {
    var best = null;
    D.blocks.forEach(function (b) {
      if (!onLvl(b, lvl)) return;
      ['s', 'n', 'e', 'w'].forEach(function (s) {
        var ab = sideAB(b, s), L = sideLen(b, s), dx = (ab[1][0] - ab[0][0]) / L, dz = (ab[1][1] - ab[0][1]) / L;
        var u = (p[0] - ab[0][0]) * dx + (p[1] - ab[0][1]) * dz; if (u < -0.3 || u > L + 0.3) return;
        var dist = Math.abs((p[0] - ab[0][0]) * dz - (p[1] - ab[0][1]) * dx);
        if (dist < Math.max(0.9, px(18)) && (!best || dist < best.dist)) best = { b: b, s: s, u: Math.max(0, Math.min(L, u)), L: L, dist: dist };
      });
    });
    return best;
  }
  function snapX(v, b, edge) {   // aligne un bord sur les bords des autres volumes, à 25 cm près
    var out = r2(v), lim = Math.max(0.25, px(8));
    D.blocks.forEach(function (o) { if (o === b) return; [o.x, o.x + o.w].forEach(function (e) { if (Math.abs(v + edge - e) < lim) out = e - edge; }); });
    return Math.round(out * 100) / 100;
  }
  function snapZ(v, b, edge) {
    var out = r2(v), lim = Math.max(0.25, px(8));
    D.blocks.forEach(function (o) { if (o === b) return; [o.z, o.z + o.d].forEach(function (e) { if (Math.abs(v + edge - e) < lim) out = e - edge; }); });
    return Math.round(out * 100) / 100;
  }
  svg.addEventListener('pointerdown', function (e) {
    var p = pt(e), t = e.target;
    if (cqMode === 'scale') { if (cqPts.length < 2) cqPts.push(p); render(); inspect(); return; }
    if (cqMode === 'move' && CQ) { drag = { k: 'cq', p: p, x: CQ.x, z: CQ.z }; svg.setPointerCapture(e.pointerId); return; }
    if (!CAN) { if (t.dataset.b) { sel = { t: 'b', id: t.dataset.b }; render(); inspect(); } return; }
    if (tool !== 'sel') {
      var ns = nearestSide(p); if (!ns) { alertHint(T.h_op.replace('__K__', (tool === 'garage' ? T.pgarage : T[tool]).toLowerCase())); return; }
      snapshot();
      var w = Math.min(DEFW[tool], ns.L - 0.2);
      D.openings.push({ b: ns.b.id, side: ns.s, f: lvl, u: r2(Math.max(w / 2, Math.min(ns.L - w / 2, ns.u))), w: w, k: tool });
      sel = { t: 'o', i: D.openings.length - 1 }; changed(); inspect(); return;
    }
    if (t.dataset.h != null) { var b = block(sel.id); snapshot(); drag = { k: 'h', h: +t.dataset.h, b: b, o: { x: b.x, z: b.z, w: b.w, d: b.d } }; }
    else if (t.dataset.o != null) { snapshot(); sel = { t: 'o', i: +t.dataset.o }; drag = { k: 'o', i: +t.dataset.o }; }
    else if (t.dataset.b) { var b2 = block(t.dataset.b); snapshot(); sel = { t: 'b', id: b2.id }; drag = { k: 'b', b: b2, p: p, x: b2.x, z: b2.z }; }
    else { sel = null; render(); inspect(); return; }
    drag.moved = false; svg.setPointerCapture(e.pointerId); render(); inspect();
  });
  svg.addEventListener('pointermove', function (e) {
    if (!drag) return;
    var p = pt(e); drag.moved = true;
    if (drag.k === 'cq') { CQ.x = drag.x + p[0] - drag.p[0]; CQ.z = drag.z + p[1] - drag.p[1]; dirty = true; render(); return; }
    if (drag.k === 'b') { var b = drag.b; b.x = snapX(drag.x + p[0] - drag.p[0], b, 0); b.z = snapZ(drag.z + p[1] - drag.p[1], b, 0); b.x = snapX(b.x, b, b.w); b.z = snapZ(b.z, b, b.d); }
    else if (drag.k === 'h') {
      var o = drag.o, bb = drag.b, x0 = o.x, z0 = o.z, x1 = o.x + o.w, z1 = o.z + o.d, H = drag.h;
      if (H === 0 || H === 3) x0 = Math.min(snapX(p[0], bb, 0), x1 - 1); else x1 = Math.max(snapX(p[0], bb, 0), x0 + 1);
      if (H === 0 || H === 1) z0 = Math.min(snapZ(p[1], bb, 0), z1 - 1); else z1 = Math.max(snapZ(p[1], bb, 0), z0 + 1);
      bb.x = x0; bb.z = z0; bb.w = Math.round((x1 - x0) * 100) / 100; bb.d = Math.round((z1 - z0) * 100) / 100; clampOps(bb);
    } else if (drag.k === 'o') {
      var q = D.openings[drag.i], b3 = block(q.b), ab = sideAB(b3, q.side), L = sideLen(b3, q.side), dx = (ab[1][0] - ab[0][0]) / L, dz = (ab[1][1] - ab[0][1]) / L;
      var u = (p[0] - ab[0][0]) * dx + (p[1] - ab[0][1]) * dz; q.u = r2(Math.max(q.w / 2, Math.min(L - q.w / 2, u)));
    }
    dirty = true; render(); update3d();
  });
  function endDrag() { if (!drag) return; if (!drag.moved && drag.k !== 'cq') undo.pop(); else { status(T.dirty); } drag = null; inspect(); }
  svg.addEventListener('pointerup', endDrag); svg.addEventListener('pointercancel', endDrag);

  /* -------------------------------------------------- outils et boutons */
  document.querySelectorAll('[data-tool]').forEach(function (b) {
    b.disabled = !CAN && b.dataset.tool !== 'sel';
    b.addEventListener('click', function () { tool = b.dataset.tool; endCq(true);
      document.querySelectorAll('[data-tool]').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      root.classList.toggle('at-placing', tool !== 'sel'); setHint(); });
  });
  var add = document.getElementById('at-add');
  if (!CAN) add.hidden = true;
  add.addEventListener('click', function () {
    snapshot();
    var below = D.blocks.filter(function (b) { return b.f0 + b.nf === lvl; })[0], nb;
    if (below) nb = { id: newId(), x: r2(below.x + 1), z: r2(below.z + 1), w: r2(Math.max(3, below.w - 2)), d: r2(Math.max(3, below.d - 2)), f0: lvl, nf: 1, roof: 'dalle', kind: 'maison' };
    else if (lvl === 0 && D.blocks.length) {      // un garage accolé à droite, aligné sur la façade
      var mx = -Infinity, fz = -Infinity; D.blocks.forEach(function (b) { if (b.f0 === 0) { mx = Math.max(mx, b.x + b.w); fz = Math.max(fz, b.z + b.d); } });
      nb = { id: newId(), x: r2(mx), z: r2(fz - 6), w: 3.5, d: 6, f0: 0, nf: 1, roof: 'dalle', kind: 'garage' };
    } else nb = { id: newId(), x: r2(view.x + view.w / 2 - 3), z: r2(view.z + view.h / 2 - 2.5), w: 6, d: 5, f0: lvl, nf: 1, roof: 'dalle', kind: lvl === 0 ? 'garage' : 'maison' };
    D.blocks.push(nb); sel = { t: 'b', id: nb.id }; changed(); inspect();
  });
  function doUndo(from, to) { if (!from.length) return; to.push(JSON.stringify(D)); D = JSON.parse(from.pop()); sel = null; changed(); inspect(); }
  document.getElementById('at-undo').addEventListener('click', function () { doUndo(undo, redo); });
  document.getElementById('at-redo').addEventListener('click', function () { doUndo(redo, undo); });
  document.addEventListener('keydown', function (e) {
    if (/INPUT|SELECT|TEXTAREA/.test((e.target.tagName || ''))) return;
    if ((e.key === 'Delete' || e.key === 'Backspace') && sel) { e.preventDefault(); removeSel(); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? doUndo(redo, undo) : doUndo(undo, redo); }
    else if (e.key === 'Escape') { sel = null; endCq(); render(); inspect(); }
  });

  /* -------------------------------------------------- calque */
  function loadCq() {
    if (!CQ) { cqImg = null; return; }
    var im = new Image(); im.onload = function () { cqImg = { width: im.naturalWidth, height: im.naturalHeight }; syncCq(); render(); }; im.src = CQ.url;
  }
  function syncCq() {
    var c = document.getElementById('at-cq-ctl'); if (!c) return; c.hidden = !CQ;
    if (!CQ) return;
    document.getElementById('at-cq-alpha').value = Math.round(CQ.alpha * 100); document.getElementById('at-cq-rot').value = CQ.rot;
  }
  function scaleCalque(k) {
    // la mise à l'échelle garde fixe le premier point touché
    var p1 = cqPts[0], a = CQ.rot * Math.PI / 180, ca = Math.cos(a), sa = Math.sin(a);
    var lx = ((p1[0] - CQ.x) * ca + (p1[1] - CQ.z) * sa) / CQ.scale, lz = (-(p1[0] - CQ.x) * sa + (p1[1] - CQ.z) * ca) / CQ.scale;
    CQ.scale = CQ.scale * k;
    CQ.x = p1[0] - (lx * ca - lz * sa) * CQ.scale; CQ.z = p1[1] - (lx * sa + lz * ca) * CQ.scale;
    dirty = true; status(T.dirty);
  }
  function endCq(quiet) {
    cqMode = null; cqPts = [];
    var mv = document.getElementById('at-cq-move'); if (mv) mv.setAttribute('aria-pressed', 'false');
    root.classList.remove('at-cqmode'); if (!quiet) { render(); inspect(); }
  }
  var cqFile = document.getElementById('at-cq-file');
  if (cqFile) {
    if (!CAN) cqFile.closest('label').hidden = true;
    cqFile.addEventListener('change', function () {
      var f = cqFile.files[0]; if (!f) return;
      var fd = new FormData(); fd.append('csrf', CFG.csrf); fd.append('image', f);
      status(T.saving);
      fetch(CFG.cq, { method: 'POST', body: fd, credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
        if (!j.ok) { status(j.error || T.err); return; }
        CQ = j.calque; status(''); loadCq();
        var lab = cqFile.closest('label'); if (lab && lab.lastChild && lab.lastChild.nodeType === 3) lab.lastChild.textContent = T.cqchg;
        // calque posé sous la maison, à l'échelle approchée : on le centre sur les volumes
        var x0 = Infinity, z0 = Infinity; D.blocks.forEach(function (b) { x0 = Math.min(x0, b.x); z0 = Math.min(z0, b.z); });
        CQ.x = r2(x0 - 1); CQ.z = r2(z0 - 1); dirty = true; status(T.dirty);
      }).catch(function () { status(T.err); });
    });
    document.getElementById('at-cq-alpha').addEventListener('input', function (e) { if (!CQ) return; CQ.alpha = e.target.value / 100; dirty = true; render(); });
    document.getElementById('at-cq-rot').addEventListener('input', function (e) { if (!CQ) return; CQ.rot = +e.target.value; dirty = true; render(); });
    document.getElementById('at-cq-scale').addEventListener('click', function () { endCq(true); cqMode = 'scale'; cqPts = []; root.classList.add('at-cqmode'); render(); inspect(); });
    document.getElementById('at-cq-move').addEventListener('click', function (e) {
      var on = cqMode !== 'move'; endCq(true); if (on) { cqMode = 'move'; e.currentTarget.setAttribute('aria-pressed', 'true'); root.classList.add('at-cqmode'); } render(); });
    document.getElementById('at-cq-hide').addEventListener('click', function (e) { cqHidden = !cqHidden; e.currentTarget.setAttribute('aria-pressed', cqHidden ? 'true' : 'false'); render(); });
    document.getElementById('at-cq-del').addEventListener('click', function () {
      var fd = new FormData(); fd.append('csrf', CFG.csrf);
      fetch(CFG.cqdel, { method: 'POST', body: fd, credentials: 'same-origin' }).then(function () { CQ = null; cqImg = null; endCq(true); syncCq(); render(); });
    });
  }

  /* -------------------------------------------------- 3D en direct */
  var box3 = document.getElementById('at-3d'), v3 = null, ALL = { site: 'done', fond: 'done', soub: 'done', dalle0: 'done', toit: 'done', menext: 'done', enduit: 'done', peinture: 'done', ext: 'done', _frac: {} };
  var raf3 = 0;
  function update3d() {
    if (raf3) return;
    raf3 = requestAnimationFrame(function () {
      raf3 = 0;
      var m = M3.withCustom(HM, D), st = {}; for (var k in ALL) st[k] = ALL[k];
      for (var f = 0; f < m.floors; f++) { st['murs' + f] = 'done'; if (f) st['dalle' + f] = 'done'; }
      if (!v3) { v3 = M3.View(box3, m); } else v3.setModel(m);
      v3.setState(st);
    });
  }
  var gb = document.getElementById('at-goal-btn');
  if (gb) {
    var gi = document.getElementById('at-goal'), ga = document.getElementById('at-goal-a');
    gb.addEventListener('click', function () { var on = gi.hidden; gi.hidden = !on; ga.hidden = !on; gb.setAttribute('aria-pressed', on ? 'true' : 'false'); gi.style.opacity = ga.value / 100; });
    ga.addEventListener('input', function () { gi.style.opacity = ga.value / 100; });
  }

  /* -------------------------------------------------- enregistrer */
  var stEl = document.getElementById('at-status'), saveBtn = document.getElementById('at-save'), val = document.getElementById('at-val');
  function status(t) { if (stEl) stEl.textContent = t || ''; if (val && dirty) val.disabled = true; }
  if (saveBtn) saveBtn.addEventListener('click', function () {
    var fd = new FormData(); fd.append('csrf', CFG.csrf);
    fd.append('payload', JSON.stringify({ data: D, calque: CQ ? { scale: CQ.scale, x: CQ.x, z: CQ.z, rot: CQ.rot, alpha: CQ.alpha } : null }));
    saveBtn.disabled = true; status(T.saving);
    fetch(CFG.save, { method: 'POST', body: fd, credentials: 'same-origin' }).then(function (r) { return r.json().then(function (j) { return [r.ok, j]; }); }).then(function (a) {
      saveBtn.disabled = false;
      if (!a[0] || !a[1].ok) { status(a[1].error || T.err); return; }
      dirty = false; fresh = false; status(T.saved);
      if (val) val.disabled = a[1].ref === 'ok';
      var ref = document.getElementById('at-ref'); if (ref && a[1].changed) location.reload();
    }).catch(function () { saveBtn.disabled = false; status(T.err); });
  });
  /* -------------------------------------------------- export pour l'architecte */
  document.querySelectorAll('[data-exp]').forEach(function (b) {
    b.addEventListener('click', function () {
      if (dirty && CAN && !fresh) { status(T.expdirty); alertHint(T.expdirty); return; }
      var fmt = b.dataset.exp, url = CFG.exp.replace('FMT', fmt);
      if (fmt === 'dxf' || fmt === 'ifc') { location.href = url; return; }
      var f = document.getElementById('at-exp-f'), cv = box3.querySelector('canvas');
      try { document.getElementById('at-exp-view').value = cv ? cv.toDataURL('image/png') : ''; } catch (e) { document.getElementById('at-exp-view').value = ''; }
      f.action = url; f.submit();
    });
  });
  window.addEventListener('beforeunload', function (e) { if (dirty && CAN && !fresh) { e.preventDefault(); e.returnValue = T.leave; } });

  var ro = 'ResizeObserver' in window ? new ResizeObserver(function () { fitView(); render(); }) : null;
  fitView(); render(); inspect(); update3d(); loadCq();
  if (ro) ro.observe(svg); else window.addEventListener('resize', function () { fitView(); render(); });
  if (fresh) status('');
  }
  // maison3d.js se charge après ce fichier (scripts différés) : on attend que la page soit prête
  if (document.readyState === 'complete') start(); else document.addEventListener('DOMContentLoaded', start);
})();
