/* Visionneuse plein écran des preuves : glisser pour passer d'une photo à l'autre, pincer pour zoomer,
   et un curseur pour comparer à l'image du projet. Sur tout lien a[data-lb] (groupé par la valeur de data-lb). */
(function () {
  'use strict';
  var T = { close: 'Fermer', cmp: "Comparer à l'image du projet", prev: 'Précédente', next: 'Suivante', today: "Aujourd'hui", goal: 'Demain' };
  try { var t = document.getElementById('lb-t'); if (t) { var o = JSON.parse(t.textContent); for (var k in o) T[k] = o[k]; } } catch (e) {}
  var box, img, ghost, cap, meta, count, cmpBtn, range, list = [], idx = 0, cmpOn = false, trustEl, strip, valBtn, chipL, chipR;
  var stage, markBtn, okBtn, sheetHint, marking = false;
  function csrf() { var i = document.querySelector('input[name=csrf]'); return i ? i.value : ''; }
  function post(url, fd) { fd = fd || new FormData(); fd.append('csrf', csrf()); return fetch(url, { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } }); }
  function toast(msg, ok) {
    var t = el('div', 'lb-toast' + (ok ? ' ok' : ''), esc(msg)); box.appendChild(t);
    requestAnimationFrame(function () { t.classList.add('in'); }); setTimeout(function () { t.classList.remove('in'); setTimeout(function () { t.remove(); }, 300); }, 2600);
  }
  /* Double toucher : une coche dorée éclate et la photo est approuvée */
  function dbl(x, y) {
    var a = list[idx]; if (!a) return; var tr = trustOf(a);
    if (!tr.ok_url && !tr.okd) return;
    var r = stage.getBoundingClientRect(), b = el('span', 'lb-burst', '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7"/></svg>');
    b.style.left = (x - r.left) + 'px'; b.style.top = (y - r.top) + 'px';
    for (var k = 0; k < 8; k++) { var sp = el('i'); sp.style.setProperty('--a', (k * 45) + 'deg'); b.appendChild(sp); }
    stage.appendChild(b); setTimeout(function () { b.remove(); }, 1100);
    if (navigator.vibrate) navigator.vibrate([10, 30, 14]);
    if (tr.okd) return;
    post(tr.ok_url).then(function (res) {
      if (!res.ok) throw 0;
      tr.okd = true; delete tr.ok_url; a.dataset.trust = JSON.stringify(tr); paint(); toast(L('Approuvée'), true);
    }).catch(function () { toast(L('Pas de réseau : réessayez')); });
  }
  /* Entourer le défaut : on dessine sur la photo, on écrit un mot, le chef reçoit l'image */
  function startMark() {
    var a = list[idx]; if (!a) return; var tr = trustOf(a); if (!tr.mark_to) return;
    marking = true; box.classList.add('lb-marking'); box.classList.remove('lb-sheet');
    var r = img.getBoundingClientRect(), sr = stage.getBoundingClientRect();
    var ov = el('div', 'lb-draw'); ov.style.left = (r.left - sr.left) + 'px'; ov.style.top = (r.top - sr.top) + 'px'; ov.style.width = r.width + 'px'; ov.style.height = r.height + 'px';
    var cv = el('canvas'); var dpr = Math.min(2, window.devicePixelRatio || 1); cv.width = r.width * dpr; cv.height = r.height * dpr; ov.appendChild(cv); stage.appendChild(ov);
    var c = cv.getContext('2d'); c.scale(dpr, dpr); c.lineCap = c.lineJoin = 'round';
    var color = '#EF4444', strokes = [], curS = null;
    var bar = el('div', 'lb-mbar',
      '<div class="lb-mrow"><button type="button" data-c="#EF4444" class="on" style="--c:#EF4444" aria-label="Rouge"></button><button type="button" data-c="#F59E0B" style="--c:#F59E0B" aria-label="Orange"></button><button type="button" data-c="#FFFFFF" style="--c:#FFFFFF" aria-label="Blanc"></button>' +
      '<button type="button" class="lb-mundo" aria-label="' + esc(L('Effacer')) + '"><svg viewBox="0 0 24 24"><path d="M9 14L4 9l5-5M4 9h10a6 6 0 010 12h-3"/></svg></button>' +
      '<input type="text" maxlength="120" placeholder="' + esc(L('Un mot pour le chef (facultatif)')) + '"></div>' +
      '<div class="lb-mrow"><button type="button" class="lb-mno">' + esc(L('Annuler')) + '</button><button type="button" class="lb-mgo">' + esc(L('Envoyer au chef')) + '</button></div>');
    box.appendChild(bar);
    var hint = el('div', 'lb-mhint', esc(L('Entourez ce qui ne va pas'))); stage.appendChild(hint);
    function redraw() { c.clearRect(0, 0, r.width, r.height); strokes.forEach(function (s) { c.strokeStyle = s.c; c.lineWidth = 5; c.shadowColor = 'rgba(0,0,0,.45)'; c.shadowBlur = 4; c.beginPath(); s.p.forEach(function (q, i) { if (i) c.lineTo(q[0], q[1]); else c.moveTo(q[0], q[1]); }); c.stroke(); }); }
    cv.addEventListener('pointerdown', function (e) { e.preventDefault(); cv.setPointerCapture(e.pointerId); hint.remove(); var b = cv.getBoundingClientRect(); curS = { c: color, p: [[e.clientX - b.left, e.clientY - b.top]] }; strokes.push(curS); });
    cv.addEventListener('pointermove', function (e) { if (!curS) return; var b = cv.getBoundingClientRect(); curS.p.push([e.clientX - b.left, e.clientY - b.top]); redraw(); });
    cv.addEventListener('pointerup', function () { curS = null; });
    bar.addEventListener('click', function (e) {
      var b = e.target.closest('button'); if (!b) return;
      if (b.dataset.c) { color = b.dataset.c; bar.querySelectorAll('[data-c]').forEach(function (x) { x.classList.toggle('on', x === b); }); }
      if (b.classList.contains('lb-mundo')) { strokes.pop(); redraw(); }
      if (b.classList.contains('lb-mno')) end();
      if (b.classList.contains('lb-mgo')) send();
    });
    function end() { marking = false; box.classList.remove('lb-marking'); ov.remove(); bar.remove(); if (hint.parentNode) hint.remove(); }
    function send() {
      if (!strokes.length) { toast(L('Dessinez sur la photo pour montrer le défaut.')); return; }
      var go = bar.querySelector('.lb-mgo'); go.disabled = true; go.classList.add('busy');
      var out = document.createElement('canvas'), W = img.naturalWidth || r.width, H = img.naturalHeight || r.height, k = W / r.width;
      out.width = W; out.height = H; var o = out.getContext('2d'); o.drawImage(img, 0, 0, W, H); o.lineCap = o.lineJoin = 'round';
      strokes.forEach(function (s) { o.strokeStyle = s.c; o.lineWidth = 5 * k; o.shadowColor = 'rgba(0,0,0,.45)'; o.shadowBlur = 4 * k; o.beginPath(); s.p.forEach(function (q, i) { if (i) o.lineTo(q[0] * k, q[1] * k); else o.moveTo(q[0] * k, q[1] * k); }); o.stroke(); });
      out.toBlob(function (blob) {
        var fd = new FormData(); fd.append('image', blob, 'defaut.jpg'); fd.append('note', bar.querySelector('input').value);
        post(tr.mark_to, fd).then(function (res) { return res.json().then(function (j) { return [res.ok, j]; }); }).then(function (x) {
          if (!x[0]) { toast(x[1].error || L('Pas de réseau : réessayez')); go.disabled = false; go.classList.remove('busy'); return; }
          tr.contested = bar.querySelector('input').value || L('Défaut entouré sur la photo'); tr.mark = x[1].mark; delete tr.mark_to; delete tr.ok_url; delete tr.contest;
          a.dataset.trust = JSON.stringify(tr); end(); paint(); toast(x[1].msg, true); if (navigator.vibrate) navigator.vibrate([10, 40, 10]);
        }).catch(function () { toast(L('Pas de réseau : réessayez')); go.disabled = false; go.classList.remove('busy'); });
      }, 'image/jpeg', 0.86);
    }
  }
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
    stage = el('div', 'lb-stage');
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
    markBtn = el('button', 'lb-mark', '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>' + esc(L('Entourer un défaut'))); markBtn.type = 'button';
    okBtn = el('button', 'lb-okb', '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7"/></svg>' + esc(L("C'est bon"))); okBtn.type = 'button';
    var acts = el('div', 'lb-acts'); acts.appendChild(markBtn); acts.appendChild(okBtn);
    sheetHint = el('button', 'lb-hint', '<i aria-hidden="true"></i>' + esc(L('Glissez vers le haut pour la fiche'))); sheetHint.type = 'button';
    sheetHint.addEventListener('click', function () { box.classList.toggle('lb-sheet'); });
    bot.appendChild(sheetHint); bot.appendChild(acts);
    bot.appendChild(trustEl); bot.appendChild(strip); bot.appendChild(valBtn);
    markBtn.addEventListener('click', startMark);
    okBtn.addEventListener('click', function () { var r = stage.getBoundingClientRect(); dbl(r.left + r.width / 2, r.top + r.height / 2); });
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
    var lastTap = 0;
    stage.addEventListener('touchend', function (e) {
      if (e.changedTouches.length !== 1 || cmpOn || marking) return;
      var t = Date.now(); if (t - lastTap < 300) { lastTap = 0; dbl(e.changedTouches[0].clientX, e.changedTouches[0].clientY); } else lastTap = t;
    }, { passive: true });
    stage.addEventListener('dblclick', function (e) { if (!cmpOn && !marking) dbl(e.clientX, e.clientY); });
    var sx = null, sy = 0;
    stage.addEventListener('touchstart', function (e) { if (cmpOn || e.touches.length > 1) { sx = null; return; } sx = e.touches[0].clientX; sy = e.touches[0].clientY; }, { passive: true });
    stage.addEventListener('touchend', function (e) {
      if (sx === null) return; var dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy; sx = null;
      if (Math.abs(dy) > 70 && Math.abs(dy) > Math.abs(dx)) {
        if (dy < 0) { box.classList.add('lb-sheet'); if (navigator.vibrate) navigator.vibrate(5); return; }   // vers le haut : la fiche de la photo
        if (box.classList.contains('lb-sheet')) { box.classList.remove('lb-sheet'); return; }
        close(); return;                                                                               // vers le bas : fermer
      }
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
        (tr.contested != null ? '<p class="lb-contested"><b>' + esc(L('Contestée par le propriétaire')) + '</b> ' + esc(tr.contested) +
          (tr.mark ? ' <a href="' + esc(tr.mark) + '" target="_blank" rel="noopener">' + esc(L('Voir le défaut entouré')) + '</a>' : '') + '</p>' : '') +
        (tr.contest ? '<a class="lb-contest" href="' + esc(tr.contest) + '">' + esc(L('Contester cette photo')) + '</a>' : '');
      trustEl.hidden = false; trustEl.classList.toggle('nomap', !tr.map);
    } else trustEl.hidden = true;
    if (list.length > 1) {
      strip.innerHTML = list.map(function (b, i) {
        var bg = b.style.backgroundImage || ('url(' + b.href + ')');
        return '<button type="button" data-i="' + i + '" class="' + (i === idx ? 'on' : '') + '" style="background-image:' + bg.replace(/"/g, "'") + '" aria-label="' + (i + 1) + '"></button>'; }).join('');
      strip.hidden = false;
    } else strip.hidden = true;
    markBtn.hidden = !tr.mark_to; okBtn.hidden = !(tr.ok_url || tr.okd); okBtn.classList.toggle('done', !!tr.okd);
    okBtn.lastChild.textContent = tr.okd ? L('Approuvée') : L("C'est bon");
    sheetHint.hidden = trustEl.hidden; box.classList.remove('lb-sheet');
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
