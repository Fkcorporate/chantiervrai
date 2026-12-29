/* Visionneuse plein écran des preuves : glisser pour passer d'une photo à l'autre, pincer pour zoomer,
   et un curseur pour comparer à l'image du projet. Sur tout lien a[data-lb] (groupé par la valeur de data-lb). */
(function () {
  'use strict';
  var T = { close: 'Fermer', cmp: "Comparer à l'image du projet", prev: 'Précédente', next: 'Suivante', today: "Aujourd'hui", goal: 'Demain' };
  try { var t = document.getElementById('lb-t'); if (t) { var o = JSON.parse(t.textContent); for (var k in o) T[k] = o[k]; } } catch (e) {}
  var box, img, ghost, cap, meta, count, cmpBtn, range, list = [], idx = 0, cmpOn = false;
  function el(tag, cls, html) { var e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; }
  function build() {
    box = el('div', 'lb'); box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.tabIndex = -1;
    var stage = el('div', 'lb-stage');
    img = el('img', 'lb-img'); img.alt = '';
    ghost = el('div', 'lb-goal'); ghost.appendChild(el('img'));
    range = el('input', 'lb-range'); range.type = 'range'; range.min = 0; range.max = 100; range.value = 50; range.setAttribute('aria-label', T.cmp);
    stage.appendChild(img); stage.appendChild(ghost); stage.appendChild(el('span', 'lb-line', '<i></i>')); stage.appendChild(range);
    stage.appendChild(el('span', 'lb-chip l', T.today)); stage.appendChild(el('span', 'lb-chip r', T.goal));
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
    var g = a.dataset.goal;
    cmpBtn.hidden = !g;
    box.classList.toggle('lb-cmp-on', !!(g && cmpOn));
    cmpBtn.setAttribute('aria-pressed', cmpOn ? 'true' : 'false');
    if (g) ghost.firstChild.src = g;
    box.style.setProperty('--x', range.value + '%');
    box.classList.toggle('lb-one', list.length < 2);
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
