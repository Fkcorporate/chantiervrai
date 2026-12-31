/* Pile « À décider » : glisser à droite = c'est bon (5 s pour annuler), à gauche = contester avec un motif.
   Boutons et flèches du clavier font la même chose. Rien n'est envoyé avant la fin du délai d'annulation. */
(function () {
  'use strict';
  var deck = document.getElementById('dz-deck');
  if (!deck) return;
  var RM = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var csrf = deck.dataset.csrf, toast = document.getElementById('dz-toast'), sheet = document.getElementById('dz-why');
  var acts = document.getElementById('dz-acts'), nEl = document.getElementById('dz-sw-n');
  var pending = null, tTimer = null;

  function live() { return Array.prototype.filter.call(deck.querySelectorAll('.dz-card'), function (c) { return !c.classList.contains('gone'); }); }
  function restack() {
    var l = live();
    l.forEach(function (c, i) { c.style.setProperty('--i', i); c.classList.toggle('top', i === 0); c.setAttribute('aria-hidden', i === 0 ? 'false' : 'true'); });
    deck.classList.toggle('empty', !l.length);
    if (acts) acts.hidden = !l.length;
    if (nEl) nEl.textContent = l.length;
    var badge = document.querySelector('[data-ob="decide"] .tab-badge');
    var total = l.length + document.querySelectorAll('.dz-pay, .dz-link').length;
    if (badge) { if (total) badge.textContent = total < 10 ? total : '9+'; else badge.remove(); }
    var cnt = document.getElementById('dz-count');
    if (cnt && !total) cnt.textContent = cnt.dataset.zero;
  }
  function post(url, extra) {
    var fd = new FormData(); fd.append('csrf', csrf);
    if (extra) Object.keys(extra).forEach(function (k) { fd.append(k, extra[k]); });
    return fetch(url, { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } })
      .then(function (r) { if (!r.ok && r.status !== 302) throw new Error(r.status); return r; });
  }
  function say(msg, undo) {
    clearTimeout(tTimer);
    toast.querySelector('span').textContent = msg;
    var b = toast.querySelector('button'); b.hidden = !undo; b.onclick = undo || null;
    toast.hidden = false; toast.classList.remove('out'); void toast.offsetWidth; toast.classList.add('in');
    tTimer = setTimeout(function () { toast.classList.remove('in'); toast.classList.add('out'); setTimeout(function () { toast.hidden = true; }, 260); }, undo ? 5000 : 2600);
  }
  function haptic(ms) { try { if (navigator.vibrate) navigator.vibrate(ms); } catch (e) {} }
  function flush() {            // envoie la décision en attente tout de suite
    if (!pending) return;
    var p = pending; pending = null; clearTimeout(p.timer);
    post(p.card.dataset.ok).catch(function () { back(p.card); say(deck.dataset.err); });
  }
  function fly(card, dir) {
    card.classList.add('gone', dir > 0 ? 'to-ok' : 'to-no');
    card.style.transform = ''; card.style.transition = '';
    restack();
  }
  function back(card) {
    var ref = Array.prototype.find.call(deck.querySelectorAll('.dz-card:not(.gone)'), function (c) { return c !== card; }) || deck.querySelector('.dz-deck-end');
    card.classList.remove('gone', 'to-ok', 'to-no');
    if (ref !== card) deck.insertBefore(card, ref);
    restack();
  }
  function approve(card) {
    flush();
    if (!RM && !card.classList.contains('stamp-ok')) {      // le tampon « C'est bon » se pose, puis la carte s'envole
      card.classList.add('stamp-ok'); haptic(10);
      setTimeout(function () { card.classList.remove('stamp-ok'); approve(card); }, 420); return;
    }
    fly(card, 1); haptic(12);
    var p = { card: card };
    p.timer = setTimeout(function () { if (pending === p) flush(); }, 5000);
    pending = p;
    say(deck.dataset.okmsg, function () { if (pending === p) { clearTimeout(p.timer); pending = null; back(card); toast.hidden = true; } });
  }
  function contest(card) {
    flush();
    if (!sheet || !sheet.showModal) { location.href = card.dataset.contest; return; }
    var f = sheet.querySelector('form'), t = sheet.querySelector('textarea'), go = sheet.querySelector('#dz-why-go');
    t.value = ''; go.disabled = true;
    sheet.querySelectorAll('[data-r]').forEach(function (b) { b.setAttribute('aria-pressed', 'false'); });
    card.classList.add('leaning-no');
    sheet.showModal();
    f.onsubmit = function (e) {
      e.preventDefault();
      var picked = sheet.querySelector('[data-r][aria-pressed="true"]');
      var why = [picked ? picked.dataset.r : '', t.value.trim()].filter(Boolean).join(' : ');
      if (!why) return;
      sheet.close(); card.classList.remove('leaning-no');
      fly(card, -1); haptic([8, 40, 8]);
      post(card.dataset.contest, { reason: why }).then(function () { say(deck.dataset.contested); })
        .catch(function () { back(card); say(deck.dataset.err); });
    };
    sheet.querySelector('[data-cancel]').onclick = function () { sheet.close(); };
    sheet.onclose = function () { card.classList.remove('leaning-no'); };
  }
  if (sheet) {
    sheet.addEventListener('click', function (e) {
      var b = e.target.closest('[data-r]');
      if (b) { sheet.querySelectorAll('[data-r]').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); }); }
      sheet.querySelector('#dz-why-go').disabled = !(sheet.querySelector('[data-r][aria-pressed="true"]') || sheet.querySelector('textarea').value.trim());
    });
    sheet.querySelector('textarea').addEventListener('input', function () {
      sheet.querySelector('#dz-why-go').disabled = !(sheet.querySelector('[data-r][aria-pressed="true"]') || this.value.trim());
    });
  }

  /* Glisser */
  var drag = null;
  deck.addEventListener('pointerdown', function (e) {
    var card = e.target.closest('.dz-card.top'); if (!card || e.button > 0) return;
    drag = { card: card, x: e.clientX, y: e.clientY, dx: 0, id: e.pointerId, t: performance.now(), lock: null };
    card.style.transition = 'none';
  });
  deck.addEventListener('pointermove', function (e) {
    if (!drag || e.pointerId !== drag.id) return;
    var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (drag.lock === null && (Math.abs(dx) > 8 || Math.abs(dy) > 8)) {
      drag.lock = Math.abs(dx) > Math.abs(dy) ? 'x' : 'y';
      if (drag.lock === 'x') try { drag.card.setPointerCapture(e.pointerId); } catch (er) {}
    }
    if (drag.lock !== 'x') return;
    e.preventDefault();
    drag.dx = dx;
    var w = deck.clientWidth || 340, k = Math.max(-1, Math.min(1, dx / (w * 0.42)));
    drag.card.style.transform = 'translate3d(' + dx + 'px,' + (Math.abs(dx) * 0.04) + 'px,0) rotate(' + (dx / w * 14) + 'deg)';
    drag.card.style.setProperty('--ok', Math.max(0, k)); drag.card.style.setProperty('--no', Math.max(0, -k));
  });
  function end(e) {
    if (!drag || (e && e.pointerId !== drag.id)) return;
    var d = drag; drag = null;
    var v = Math.abs(d.dx) / Math.max(1, performance.now() - d.t), w = deck.clientWidth || 340;
    d.card.style.transition = ''; d.card.style.removeProperty('--ok'); d.card.style.removeProperty('--no');
    if (d.lock === 'x' && (Math.abs(d.dx) > w * 0.3 || (v > 0.6 && Math.abs(d.dx) > 40))) {
      if (d.dx > 0) approve(d.card); else { d.card.style.transform = ''; contest(d.card); }
    } else d.card.style.transform = '';
  }
  deck.addEventListener('pointerup', end);
  deck.addEventListener('pointercancel', end);

  if (acts) acts.addEventListener('click', function (e) {
    var b = e.target.closest('[data-act]'), top = deck.querySelector('.dz-card.top'); if (!b || !top) return;
    b.classList.remove('rip'); void b.offsetWidth; b.classList.add('rip');
    if (b.dataset.act === 'ok') approve(top); else contest(top);
  });
  document.addEventListener('keydown', function (e) {
    if (sheet && sheet.open) return;
    var top = deck.querySelector('.dz-card.top'); if (!top || /input|textarea|select/i.test((e.target.tagName || ''))) return;
    if (e.key === 'ArrowRight') { e.preventDefault(); approve(top); }
    if (e.key === 'ArrowLeft') { e.preventDefault(); contest(top); }
  });
  window.addEventListener('pagehide', function () {
    if (!pending) return;
    var fd = new FormData(); fd.append('csrf', csrf);
    try { navigator.sendBeacon(pending.card.dataset.ok, fd); } catch (e) {}
    pending = null;
  });
  if (RM) deck.classList.add('rm');
  restack();
})();
