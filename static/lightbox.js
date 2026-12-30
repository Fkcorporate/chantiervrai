/* Visionneuse plein écran des preuves : glisser pour passer d'une photo à l'autre, pincer pour zoomer,
   et un curseur pour comparer à l'image du projet. Sur tout lien a[data-lb] (groupé par la valeur de data-lb). */
(function () {
  'use strict';
  var T = { close: 'Fermer', cmp: "Comparer à l'image du projet", prev: 'Précédente', next: 'Suivante', today: "Aujourd'hui", goal: 'Demain' };
  try { var t = document.getElementById('lb-t'); if (t) { var o = JSON.parse(t.textContent); for (var k in o) T[k] = o[k]; } } catch (e) {}
  var box, img, ghost, cap, meta, count, cmpBtn, range, list = [], idx = 0, cmpOn = false, trustEl, strip, valBtn, chipL, chipR;
  function fmt(s, o) { return String(s || '').replace(/%\((\w+)\)s/g, function (_, k) { return o[k] != null ? o[k] : ''; }); }
  function L(k) { return (window.CV_T && CV_T[k]) || k; }
  function esc(s) { var d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; }
  function trustOf(a) { try { return JSON.parse(a.dataset.trust || '{}'); } catch (e) { return {}; } }
  function miniMap(m) {
    if (!m) return '';
    var cone = '';
    if (m.h != null) {
      var r = 20, a = m.h * Math.PI / 180, p1 = [m.pt[0] + r * Math.sin(a - 0.5), m.pt[1] - r * Math.cos(a - 0.5)], p2 = [m.pt[0] + r * Math.sin(a + 0.5), m.pt[1] - r * Math.cos(a + 0.5)];
      cone = '<path d="M' + m.pt[0] + ' ' + m.pt[1] + ' L' + p1[0].toFixed(1) + ' ' + p1[1].toFixed(1) + ' L' + p2[0].toFixed(1) + ' ' + p2[1].toFixed(1) + ' Z" fill="#5FD39A" fill-opacity=".45"/>';
    }
    return '<svg viewBox="0 0 76 76" width="76" height="76" aria-hidden="true"><rect width="76" height="76" rx="16" fill="#4C5A38"/>' +
      '<polygon points="' + m.poly + '" fill="#F3E6C833" stroke="#F3E6C8" stroke-width="1.5" stroke-dasharray="4 3"/>' + cone +
      '<circle cx="' + m.pt[0] + '" cy="' + m.pt[1] + '" r="5.5" fill="' + (m.bad ? '#D9622B' : '#5FD39A') + '" stroke="#06140E" stroke-width="2"/></svg>';
  }
  function el(tag, cls, html) { var e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; }
  function build() {
    box = el('div', 'lb'); box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.tabIndex = -1;
    var stage = el('div', 'lb-stage');
    img = el('img', 'lb-img'); img.alt = '';
    ghost = el('div', 'lb-goal'); ghost.appendChild(el('img'));
    range = el('input', 'lb-range'); range.type = 'range'; range.min = 0; range.max = 100; range.value = 50; range.setAttribute('aria-label', T.cmp);
    stage.appendChild(img); stage.appendChild(ghost); stage.appendChild(el('span', 'lb-line', '<i></i>')); stage.appendChild(range);
    chipL = el('span', 'lb-chip l', T.today); chipR = el('span', 'lb-chip r', T.goal);
    stage.appendChild(chipL); stage.appendChild(chipR);
    var top = el('div', 'lb-top');
    count = el('span', 'lb-count');
    var x = el('button', 'lb-x', '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>');
    x.type = 'button'; x.setAttribute('aria-label', T.close);
    top.appendChild(count); top.appendChild(x);
    var bot = el('div', 'lb-bot');
    cap = el('b', 'lb-cap'); meta = el('small', 'lb-meta');
    cmpBtn = el('button', 'lb-cmp', T.cmp); cmpBtn.type = 'button';
    var txt = el('div', 'lb-txt'); txt.appendChild(cap); txt.appendChild(meta);
    bot.appendChild(txt); bot.appendChild(cmpBtn);
    trustEl = el('div', 'lb-trust'); strip = el('div', 'lb-strip');
    valBtn = el('button', 'lb-val', '<span aria-hidden="true">→</span>' + esc(T.validate || 'Valider')); valBtn.type = 'button';
    bot.appendChild(trustEl); bot.appendChild(strip); bot.appendChild(valBtn);
    valBtn.addEventListener('click', function () {
      var t = document.querySelector(valBtn.dataset.to || '#decision'); close();
      if (t) { t.scrollIntoView({ behavior: 'smooth', block: 'start' }); var k = t.matches('button') ? t : t.querySelector('button'); if (k && k.focus) setTimeout(function () { k.focus(); }, 400); }
    });
    trustEl.addEventListener('click', function (e) { var p = e.target.closest('.lb-ai'); if (p) p.classList.toggle('open'); });
    strip.addEventListener('click', function (e) { var b = e.target.closest('button[data-i]'); if (b) go(+b.dataset.i); });
    var pv = el('button', 'lb-nav lb-prev', '‹'), nx = el('button', 'lb-nav lb-next', '›');
    pv.type = nx.type = 'button'; pv.setAttribute('aria-label', T.prev); nx.setAttribute('aria-label', T.next);
    box.appendChild(stage); box.appendChild(top); box.appendChild(bot); box.appendChild(pv); box.appendChild(nx);
    document.body.appendChild(box);
    x.addEventListener('click', close);
    pv.addEventListener('click', function () { go(idx - 1); });
    nx.addEventListener('click', function () { go(idx + 1); });
    cmpBtn.addEventListener('click', function () { cmpOn = !cmpOn; paint(); });
    range.addEventListener('input', function () { box.style.setProperty('--x', range.value + '%'); });
    box.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); if (e.key === 'ArrowLeft') go(idx - 1); if (e.key === 'ArrowRight') go(idx + 1); });
    var sx = null, sy = 0;
    stage.addEventListener('touchstart', function (e) { if (cmpOn || e.touches.length > 1) { sx = null; return; } sx = e.touches[0].clientX; sy = e.touches[0].clientY; }, { passive: true });
    stage.addEventListener('touchend', function (e) {
      if (sx === null) return; var dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy; sx = null;
      if (Math.abs(dy) > 90 && Math.abs(dy) > Math.abs(dx)) { close(); return; }      // glisser vers le bas : fermer
      if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) go(idx + (dx < 0 ? 1 : -1));
    }, { passive: true });
  }
  function paint() {
    var a = list[idx]; if (!a) return;
    img.src = a.href; count.textContent = (idx + 1) + ' / ' + list.length;
    cap.textContent = a.dataset.cap || ''; meta.textContent = a.dataset.meta || '';
    var tr = trustOf(a), g = tr.prev || a.dataset.goal;
    cmpBtn.hidden = !g;
    cmpBtn.textContent = tr.prev ? (T.compare || T.cmp) : T.cmp;
    chipL.textContent = tr.prev ? (T.now || T.today) : T.today;
    chipR.textContent = tr.prev ? ((T.before || 'Avant') + (tr.prev_at ? ' · ' + tr.prev_at : '')) : T.goal;
    box.classList.toggle('lb-cmp-on', !!(g && cmpOn));
    cmpBtn.setAttribute('aria-pressed', cmpOn ? 'true' : 'false');
    if (g) ghost.firstChild.src = g;
    box.style.setProperty('--x', range.value + '%');
    box.classList.toggle('lb-one', list.length < 2);
    // Preuves de lieu : où, avec quelle précision, avec quelle caméra
    var li = [];
    if (tr.dt) li.push([tr.in || tr.edge, fmt(tr.in ? T.inside : tr.edge ? (T.edge || T.inside) : T.outside, { d: tr.dt })]);
    if (tr.acc != null) li.push([tr.acc <= 15, fmt(T.acc, { a: tr.acc })]);
    if (tr.app != null) li.push([tr.app, tr.app ? T.app : T.gallery]);
    if (tr.at) li.push([true, tr.at]);
    if (tr.prev) li.push([true, T.same]);
    if (li.length) {
      if (tr.map) tr.map.bad = tr.ok === false;
      trustEl.innerHTML = (tr.map ? miniMap(tr.map) : '') + '<ul>' + li.map(function (x) {
        return '<li class="' + (x[0] ? 'ok' : 'no') + '"><i aria-hidden="true">' + (x[0] ? '✓' : '!') + '</i>' + esc(x[1]) + '</li>'; }).join('') + '</ul>' +
        (tr.ai ? '<p class="lb-ai"><span class="lb-ai-t"><b>' + esc(T.ai) + '</b> ' + esc(tr.ai) + '</span></p>' : '') +
        (tr.contested != null ? '<p class="lb-contested"><b>' + esc(L('Contestée par le propriétaire')) + '</b> ' + esc(tr.contested) + '</p>' : '') +
        (tr.contest ? '<a class="lb-contest" href="' + esc(tr.contest) + '">' + esc(L('Contester cette photo')) + '</a>' : '');
      trustEl.hidden = false; trustEl.classList.toggle('nomap', !tr.map);
    } else trustEl.hidden = true;
    if (list.length > 1) {
      strip.innerHTML = list.map(function (b, i) {
        var bg = b.style.backgroundImage || ('url(' + b.href + ')');
        return '<button type="button" data-i="' + i + '" class="' + (i === idx ? 'on' : '') + '" style="background-image:' + bg.replace(/"/g, "'") + '" aria-label="' + (i + 1) + '"></button>'; }).join('');
      strip.hidden = false;
    } else strip.hidden = true;
    valBtn.hidden = !a.dataset.validate;
    if (a.dataset.validate) { valBtn.dataset.to = a.dataset.validate; }
    box.classList.toggle('lb-rich', !trustEl.hidden);
    [idx - 1, idx + 1].forEach(function (j) { if (list[j]) { var pre = new Image(); pre.src = list[j].href; } });
  }
  function go(i) { if (!list.length) return; idx = (i + list.length) % list.length; paint(); }
  var opener = null;
  function open(a) {
    if (!box) build();
    opener = a;
    list = [].slice.call(document.querySelectorAll('a[data-lb="' + a.dataset.lb + '"]'));
    idx = Math.max(0, list.indexOf(a)); cmpOn = false;
    paint(); box.classList.add('on'); document.documentElement.classList.add('lb-lock'); box.focus();
    if (navigator.vibrate) navigator.vibrate(6);
  }
  function close() { box.classList.remove('on'); document.documentElement.classList.remove('lb-lock'); if (opener) opener.focus(); }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[data-lb]');
    if (!a || e.metaKey || e.ctrlKey) return;
    e.preventDefault(); open(a);
  });
})();
