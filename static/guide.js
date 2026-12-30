/* Photo guidée : dans la caméra du chef, sa position sur le mini-plan de la parcelle, la précision du GPS,
   et où se placer pour reprendre le même angle que la dernière fois. La boussole note la direction de prise. */
(function () {
  'use strict';
  var cam = document.getElementById('camera'); if (!cam || !cam.dataset.site) return;
  var S; try { S = JSON.parse(cam.dataset.site); } catch (e) { return; }
  var g = document.getElementById('cam-guide'), acc = document.getElementById('cam-acc'), head = document.getElementById('f-head');
  var modes = document.getElementById('cam-modes');
  var T = window.CV_T || {};
  function t(s, o) { s = T[s] || s; return o ? s.replace(/%\((\w+)\)s/g, function (_, k) { return o[k]; }) : s; }
  var K = 111320, lat0 = S.c[0], lng0 = S.c[1], cosl = Math.cos(lat0 * Math.PI / 180);
  function xy(la, ln) { return [(ln - lng0) * K * cosl, (la - lat0) * K]; }
  var poly = S.poly.map(function (p) { return xy(p[0], p[1]); });
  var span = 20; poly.forEach(function (p) { span = Math.max(span, Math.abs(p[0]) * 2, Math.abs(p[1]) * 2); });
  var k = 50 / span;
  function v(p) { return [Math.max(5, Math.min(69, 37 + p[0] * k)), Math.max(5, Math.min(69, 37 - p[1] * k))]; }
  function inside(x, y) {
    var ins = false;
    for (var i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      var a = poly[i], b = poly[j];
      if ((a[1] > y) !== (b[1] > y) && x < (b[0] - a[0]) * (y - a[1]) / ((b[1] - a[1]) || 1e-9) + a[0]) ins = !ins;
    }
    return ins;
  }
  var DIRS = ['vers le nord', 'vers le nord-est', "vers l'est", 'vers le sud-est', 'vers le sud', 'vers le sud-ouest', "vers l'ouest", 'vers le nord-ouest'];
  function dir(deg) { return t(DIRS[Math.round(((deg % 360) + 360) % 360 / 45) % 8]); }
  var openedAt = 0, me = null, compass = null, watch = null, tilt = null, auto = null, autoT = null, armedAt = 0;
  var AUTO_KEY = 'cv_auto_shot';
  var autoOn = (function () { try { return localStorage.getItem(AUTO_KEY) !== '0'; } catch (e) { return true; } })();
  var chk = document.getElementById('cam-checks'), autoBtn = document.getElementById('cam-auto');
  function setAuto(v) { autoOn = v; try { localStorage.setItem(AUTO_KEY, v ? '1' : '0'); } catch (e) {} if (autoBtn) autoBtn.setAttribute('aria-pressed', v ? 'true' : 'false'); }
  if (autoBtn) { setAuto(autoOn); autoBtn.addEventListener('click', function () { setAuto(!autoOn); armedAt = 0; checks(); }); }
  /* Téléphone droit : tenu à la verticale (beta proche de 90°) et pas penché sur le côté (gamma proche de 0°). */
  window.addEventListener('deviceorientation', function (e) {
    if (e.beta == null) return;
    tilt = { beta: e.beta, gamma: e.gamma || 0 };
    var lv = document.getElementById('cam-level');
    if (lv) { lv.style.transform = 'rotate(' + (-tilt.gamma).toFixed(1) + 'deg)'; lv.classList.toggle('ok', upright()); }
    checks();
  });
  function upright() { return tilt && Math.abs(tilt.beta - 90) < 12 && Math.abs(tilt.gamma) < 4; }
  function atSpot() {
    var tg = target(); if (!tg || !tg.t || !me) return null;     // pas de position de référence : ce voyant ne compte pas
    var p = xy(tg.t.lat, tg.t.lng), dx = p[0] - me.p[0], dy = p[1] - me.p[1];
    return Math.sqrt(dx * dx + dy * dy) <= Math.max(3, me.acc / 2);
  }
  /* Les voyants, et la photo prise toute seule quand ils sont tous verts pendant 1,5 s. */
  function checks() {
    if (!chk) return;
    var gpsOk = !!(me && me.acc <= S.acc_max && inside(me.p[0], me.p[1]));
    var spot = atSpot(), up = tilt ? upright() : null;
    var items = [[spot, t('Même endroit que la dernière fois')], [up, t('Téléphone droit')]];   // la parcelle et le GPS : la pastille juste au-dessus
    chk.innerHTML = items.filter(function (x) { return x[0] !== null; }).map(function (x) {
      return '<span class="' + (x[0] ? 'on' : '') + '"><i aria-hidden="true">' + (x[0] ? '✓' : '') + '</i>' + x[1] + '</span>'; }).join('');
    var mode = !cam.classList.contains('is-video') && !cam.classList.contains('hidden');
    // Sans capteur d'inclinaison (ordinateur, vieux téléphone) : pas de déclenchement tout seul, le chef appuie lui-même.
    var all = mode && gpsOk && spot !== false && up === true && Date.now() - openedAt > 1000;
    cam.classList.toggle('auto-ready', !!(all && autoOn));
    if (all && autoOn) {
      if (!armedAt) { armedAt = Date.now(); clearTimeout(autoT); autoT = setTimeout(fire, 1500); }
    } else { armedAt = 0; clearTimeout(autoT); }
  }
  function fire() {
    if (!armedAt || cam.classList.contains('hidden')) return;
    armedAt = 0;
    var b = document.getElementById('cam-snap'); if (b) b.click();
    var tt = document.getElementById('cam-toast');
    if (tt) { tt.textContent = t('Photo prise automatiquement'); tt.classList.remove('on'); void tt.offsetWidth; tt.classList.add('on'); }
  }

  function target() {
    var on = modes && modes.querySelector('button[aria-checked=true]');
    if (!on) return null;
    var tg = null; try { tg = on.dataset.target ? JSON.parse(on.dataset.target) : null; } catch (e) {}
    return { label: on.dataset.label || on.textContent.trim(), hint: on.dataset.hint || '', t: tg };
  }
  function paint() {
    var tg = target();
    if (!tg) { g.hidden = true; return; }
    g.hidden = false;
    var svg = '<rect width="74" height="74" rx="16" fill="#4C5A38"/><polygon points="' + poly.map(function (p) { return v(p).join(','); }).join(' ') +
      '" fill="#F3E6C822" stroke="#F3E6C8" stroke-width="1.5" stroke-dasharray="4 3"/>';
    var line = '', txt = '', sub = tg.hint;
    if (tg.t) {
      var tp = v(xy(tg.t.lat, tg.t.lng));
      svg += '<circle cx="' + tp[0] + '" cy="' + tp[1] + '" r="6" fill="none" stroke="#5FD39A" stroke-width="2.5"/>';
      if (me) {
        var mp = v(me.p), dx = xy(tg.t.lat, tg.t.lng)[0] - me.p[0], dy = xy(tg.t.lat, tg.t.lng)[1] - me.p[1], d = Math.sqrt(dx * dx + dy * dy);
        svg += '<path d="M' + mp[0] + ' ' + mp[1] + ' L' + tp[0] + ' ' + tp[1] + '" stroke="#fff" stroke-width="1.6" stroke-dasharray="2 2"/>';
        if (d <= Math.max(3, me.acc / 2)) { txt = t('Vous êtes au bon endroit'); sub = tg.t.h != null ? t('Tournez-vous %(d)s, comme la dernière fois', { d: dir(tg.t.h) }) : tg.hint; }
        else { txt = t('Avancez de %(n)s m %(d)s', { n: Math.round(d), d: dir(Math.atan2(dx, dy) * 180 / Math.PI) }); sub = t('pour reprendre le même angle que la dernière fois'); }
      } else { txt = t('Le cercle vert : là où la photo a été prise la dernière fois'); }
    }
    if (me) {
      var m = v(me.p);
      if (compass != null) {
        var a = compass * Math.PI / 180, r = 14;
        svg += '<path d="M' + m[0] + ' ' + m[1] + ' L' + (m[0] + r * Math.sin(a - 0.5)).toFixed(1) + ' ' + (m[1] - r * Math.cos(a - 0.5)).toFixed(1) +
          ' L' + (m[0] + r * Math.sin(a + 0.5)).toFixed(1) + ' ' + (m[1] - r * Math.cos(a + 0.5)).toFixed(1) + ' Z" fill="#fff" fill-opacity=".5"/>';
      }
      svg += '<circle cx="' + m[0] + '" cy="' + m[1] + '" r="5" fill="#fff" stroke="#06140E" stroke-width="2"/>';
    }
    g.querySelector('.cg-map').innerHTML = svg;
    g.querySelector('.cg-k').textContent = t('Prochaine photo') + ' · ' + tg.label;
    g.querySelector('.cg-t').textContent = txt || tg.label;
    g.querySelector('.cg-s').textContent = sub || '';
  }
  function pill() {
    if (!me) { acc.hidden = true; return; }
    acc.hidden = false;
    var bad = me.acc > S.acc_max, ins = inside(me.p[0], me.p[1]);
    acc.className = 'cam-acc ' + (bad ? 'bad' : !ins ? 'warn' : me.acc <= S.acc_good ? 'ok' : 'mid');
    acc.querySelector('span').textContent = bad ? t('GPS imprécis (%(a)s m) : attendez à découvert', { a: Math.round(me.acc) })
      : !ins ? t('Hors de la parcelle · GPS précis à %(a)s m', { a: Math.round(me.acc) })
      : t('Sur la parcelle · GPS précis à %(a)s m', { a: Math.round(me.acc) });
  }
  function start() {
    if (watch !== null || !navigator.geolocation) return;
    watch = navigator.geolocation.watchPosition(function (p) {
      me = { p: xy(p.coords.latitude, p.coords.longitude), acc: p.coords.accuracy };
      ['f-lat', 'f-lng', 'f-acc'].forEach(function (id, i) {        // la position la plus récente part avec la photo
        var f = document.getElementById(id); if (f) f.value = [p.coords.latitude, p.coords.longitude, Math.round(p.coords.accuracy)][i];
      });
      pill(); paint(); checks();
    }, function () {}, { enableHighAccuracy: true, maximumAge: 2000, timeout: 20000 });
    try {
      var ask = window.DeviceOrientationEvent && DeviceOrientationEvent.requestPermission;
      var on = function () {
        var ev = 'ondeviceorientationabsolute' in window ? 'deviceorientationabsolute' : 'deviceorientation';
        window.addEventListener(ev, function (e) {
          var h = e.webkitCompassHeading != null ? e.webkitCompassHeading : (e.absolute || ev === 'deviceorientationabsolute') && e.alpha != null ? 360 - e.alpha : null;
          if (h == null) return;
          compass = Math.round(h) % 360; if (head) head.value = compass;
        });
      };
      if (ask) DeviceOrientationEvent.requestPermission().then(function (r) { if (r === 'granted') on(); }).catch(function () {}); else on();
    } catch (e) {}
  }
  function stop() { if (watch !== null && navigator.geolocation) navigator.geolocation.clearWatch(watch); watch = null; armedAt = 0; clearTimeout(autoT); }
  new MutationObserver(function () { if (cam.classList.contains('hidden')) stop(); else { if (watch === null) openedAt = Date.now(); start(); paint(); pill(); } })
    .observe(cam, { attributes: true, attributeFilter: ['class'] });
  if (modes) new MutationObserver(function () { paint(); armedAt = 0; checks(); }).observe(modes, { attributes: true, subtree: true, attributeFilter: ['aria-checked'] });
  paint();
})();
