/* Parcours du chantier : glisser la photo vers la maison finie, changer d'étape sur le plan du terrain,
   revoir le chantier en accéléré. */
(function () {
  'use strict';
  if (window.__cvParcours) return; window.__cvParcours = true;
  var T = {}; try { T = JSON.parse((document.getElementById('lb-t') || {}).textContent || '{}'); } catch (e) {}

  // 1. Photo d'aujourd'hui ↔ maison finie
  document.querySelectorAll('.fp-hero[data-pc]').forEach(function (h) {
    var r = h.querySelector('.pc-range'); if (!r) return;
    function set() { h.style.setProperty('--pc', r.value + '%'); }
    r.addEventListener('input', set); set();
  });

  // 2. Plan du terrain : une étape à la fois
  document.querySelectorAll('.tz').forEach(function (tz) {
    function show(id) {
      tz.querySelectorAll('[data-step]').forEach(function (e) {
        if (e.matches('.tz-seg button')) { e.setAttribute('aria-selected', e.dataset.step === id ? 'true' : 'false'); return; }
        e.hidden = e.dataset.step !== id;
      });
    }
    tz.querySelectorAll('.tz-seg button').forEach(function (b) {
      b.addEventListener('click', function () { show(b.dataset.step); if (navigator.vibrate) navigator.vibrate(5); });
    });
    var on = tz.querySelector('.tz-seg button[aria-selected=true]');
    if (on && on.scrollIntoView) on.parentNode.scrollLeft = on.offsetLeft - 16;
  });

  // 3. Le chantier en accéléré : toutes les photos vérifiées, de la première à aujourd'hui
  document.querySelectorAll('[data-lapse]').forEach(function (b) {
    b.addEventListener('click', function () {
      var urls = []; try { urls = JSON.parse(b.dataset.lapse); } catch (e) {}
      if (!urls.length) return;
      var box = document.createElement('div'); box.className = 'tl-box'; box.setAttribute('role', 'dialog');
      box.innerHTML = '<img alt=""><div class="tl-top"><b></b><button type="button" aria-label="' + (T.close || 'Fermer') + '">✕</button></div><div class="tl-bar"><i></i></div>';
      document.body.appendChild(box); document.documentElement.classList.add('lb-lock');
      var im = box.querySelector('img'), bar = box.querySelector('.tl-bar i'), lab = box.querySelector('.tl-top b'), i = 0, t;
      lab.textContent = T.lapse || '';
      urls.forEach(function (u) { var p = new Image(); p.src = u; });
      function step() {
        im.src = urls[i]; bar.style.width = ((i + 1) / urls.length * 100) + '%';
        i += 1; if (i < urls.length) t = setTimeout(step, 700); else t = setTimeout(stop, 1600);
      }
      function stop() { clearTimeout(t); box.remove(); document.documentElement.classList.remove('lb-lock'); }
      box.querySelector('button').addEventListener('click', stop);
      box.addEventListener('click', function (e) { if (e.target === box || e.target === im) stop(); });
      step();
    });
  });
})();

/* Accueil en direct : la frise des dernières photos, du doigt, pour remonter le temps */
(function () {
  document.querySelectorAll('.lv-strip').forEach(function (strip) {
    var hero = strip.closest('.fp-hero'), img = hero && hero.querySelector(':scope > img');
    if (!img) return;
    var when = hero.querySelector('.lv-when'), dist = hero.querySelector('.lv-dist'), tag = hero.querySelector('.pc-tag.l'), tag0 = tag && tag.textContent;
    var ths = [].slice.call(strip.querySelectorAll('.lv-th')), cur = ths.length - 1, w0 = when && when.textContent;
    function pick(i) {
      if (i === cur || i < 0 || i >= ths.length) return;
      cur = i; var b = ths[i], last = i === ths.length - 1;
      ths.forEach(function (x) { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      var pre = new Image(); pre.onload = function () { if (cur === i) img.src = b.dataset.full; }; pre.src = b.dataset.full;
      if (when) when.textContent = last ? w0 : b.dataset.ago;
      if (dist) dist.hidden = !last;
      if (tag) tag.textContent = last ? tag0 : b.dataset.at;
      if (navigator.vibrate) navigator.vibrate(6);
    }
    ths.forEach(function (b, i) { b.addEventListener('click', function () { pick(i); }); });
    var down = false;
    strip.addEventListener('pointerdown', function () { down = true; });
    window.addEventListener('pointerup', function () { down = false; });
    strip.addEventListener('pointermove', function (e) {
      if (!down && e.pointerType !== 'mouse') return;
      if (e.pointerType === 'mouse' && !down) return;
      var el = document.elementFromPoint(e.clientX, e.clientY), b = el && el.closest && el.closest('.lv-th');
      if (b) pick(ths.indexOf(b));
    });
    strip.style.touchAction = 'pan-y';
  });
})();
