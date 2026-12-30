/* La semaine en story, et le film du chantier (assemblé dans le téléphone, partagé sur WhatsApp). */
(function () {
  'use strict';
  // ----- Story -----
  var sty = document.getElementById('sty');
  if (sty && sty.querySelector('.sty-sl')) {
    var sl = [].slice.call(sty.querySelectorAll('.sty-sl')), bars = [].slice.call(sty.querySelectorAll('.sty-bars b'));
    var when = document.getElementById('sty-when'), i = 0, t0 = 0, paused = false, raf = null, DUR = 5200;
    document.documentElement.classList.add('lb-lock');
    function show(n) {
      if (n < 0) n = 0;
      if (n >= sl.length) { location.href = sty.dataset.close; return; }
      i = n; t0 = performance.now();
      sl.forEach(function (s, k) { s.hidden = k !== i; });
      bars.forEach(function (b, k) { b.style.width = k < i ? '100%' : '0'; });
      if (when) when.textContent = sl[i].dataset.when || '';
      var im = sl[i + 1] && sl[i + 1].querySelector('img'); if (im) im.loading = 'eager';
    }
    function tick(now) {
      if (!paused) {
        var p = Math.min(1, (now - t0) / DUR);
        if (bars[i]) bars[i].style.width = (p * 100) + '%';
        if (p >= 1 && !sl[i].classList.contains('sty-end')) show(i + 1);
      } else t0 = now - (parseFloat(bars[i] && bars[i].style.width) || 0) / 100 * DUR;
      raf = requestAnimationFrame(tick);
    }
    var down = 0;
    sty.querySelectorAll('.sty-tap span').forEach(function (z) {
      z.addEventListener('pointerdown', function () { down = Date.now(); paused = true; });
      z.addEventListener('pointerup', function () { paused = false; if (Date.now() - down < 280) show(i + (+z.dataset.d)); });
      z.addEventListener('pointerleave', function () { paused = false; });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowRight') show(i + 1); else if (e.key === 'ArrowLeft') show(i - 1); else if (e.key === 'Escape') location.href = sty.dataset.close;
    });
    show(0); raf = requestAnimationFrame(tick);
  }

  // ----- Film -----
  var fm = document.getElementById('fm');
  if (!fm) return;
  var T = {}; try { T = JSON.parse(document.getElementById('fm-t').textContent); } catch (e) {}
  var frames = JSON.parse(fm.dataset.frames || '[]');
  var img = document.getElementById('fm-img'), tag = document.getElementById('fm-tag'), num = document.getElementById('fm-n');
  var rg = document.getElementById('fm-range'), playB = document.getElementById('fm-play'), makeB = document.getElementById('fm-make');
  var state = document.getElementById('fm-state'), dl = document.getElementById('fm-dl');
  frames.forEach(function (f) { var p = new Image(); p.src = f.src; });
  function go(n) { var f = frames[n]; if (!f) return; img.src = f.src; tag.textContent = f.step + ' · ' + f.date; num.textContent = (n + 1) + ' / ' + frames.length; rg.value = n; }
  rg.addEventListener('input', function () { go(+rg.value); });
  var timer = null;
  playB.addEventListener('click', function () {
    if (timer) { clearInterval(timer); timer = null; return; }
    var n = 0; go(0);
    timer = setInterval(function () { n += 1; if (n >= frames.length) { clearInterval(timer); timer = null; return; } go(n); }, 650);
  });

  function load(src) { return new Promise(function (ok) { var im = new Image(); im.onload = function () { ok(im); }; im.onerror = function () { ok(null); }; im.src = src; }); }
  function pickType() {
    var c = ['video/mp4;codecs=avc1', 'video/mp4', 'video/webm;codecs=vp9', 'video/webm'];
    for (var k = 0; k < c.length; k++) if (window.MediaRecorder && MediaRecorder.isTypeSupported(c[k])) return c[k];
    return null;
  }
  var readyFile = null;
  makeB.addEventListener('click', function () {
    if (readyFile) { navigator.share({ files: [readyFile], title: T.title || '' }).catch(function () {}); return; }
    var type = pickType(), cv = document.createElement('canvas');
    if (!type || !cv.captureStream) { state.textContent = T.nosup; return; }
    makeB.disabled = true;
    Promise.all(frames.map(function (f) { return load(f.src); })).then(function (ims) {
      ims = ims.filter(Boolean);
      var W = 720, H = 960; cv.width = W; cv.height = H;
      var cx = cv.getContext('2d'), st = cv.captureStream(30), rec = new MediaRecorder(st, { mimeType: type, videoBitsPerSecond: 2500000 }), chunks = [];
      rec.ondataavailable = function (e) { if (e.data.size) chunks.push(e.data); };
      var per = Math.max(450, Math.min(1400, 18000 / ims.length)), fade = Math.min(380, per * 0.45), total = per * ims.length + 900, t0 = null;
      function cover(im, a) {
        var r = Math.max(W / im.width, H / im.height), w = im.width * r, h = im.height * r;
        cx.globalAlpha = a; cx.drawImage(im, (W - w) / 2, (H - h) / 2, w, h); cx.globalAlpha = 1;
      }
      function draw(now) {
        if (t0 === null) t0 = now;
        var el = now - t0, k = Math.min(ims.length - 1, Math.floor(el / per)), within = el - k * per;
        cx.fillStyle = '#000'; cx.fillRect(0, 0, W, H);
        cover(ims[k], 1);
        if (k + 1 < ims.length && within > per - fade) cover(ims[k + 1], (within - (per - fade)) / fade);
        var f = frames[Math.min(k, frames.length - 1)];
        var g = cx.createLinearGradient(0, H - 220, 0, H); g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(1, 'rgba(0,0,0,.75)');
        cx.fillStyle = g; cx.fillRect(0, H - 220, W, 220);
        cx.fillStyle = '#F3E6C8'; cx.font = '700 22px Inter, sans-serif'; cx.fillText(f.date, 36, H - 92);
        cx.fillStyle = '#fff'; cx.font = '800 40px Inter, sans-serif'; cx.fillText(f.step, 36, H - 44);
        cx.fillStyle = 'rgba(255,255,255,.75)'; cx.font = '700 18px Inter, sans-serif'; cx.fillText('Fondarox', W - 130, 50);
        cx.fillStyle = 'rgba(255,255,255,.25)'; cx.fillRect(36, H - 24, W - 72, 4);
        cx.fillStyle = '#5FD39A'; cx.fillRect(36, H - 24, (W - 72) * Math.min(1, el / total), 4);
        state.textContent = (T.making || '%(p)s').replace('%(p)s', Math.round(Math.min(1, el / total) * 100));
        if (el < total) requestAnimationFrame(draw); else rec.stop();
      }
      rec.onstop = function () {
        var ext = type.indexOf('mp4') >= 0 ? 'mp4' : 'webm', blob = new Blob(chunks, { type: type.split(';')[0] });
        var file = new File([blob], 'chantier.' + ext, { type: blob.type });
        dl.href = URL.createObjectURL(blob); dl.setAttribute('download', (dl.getAttribute('download') || 'film') + '.' + ext); dl.hidden = false;
        state.textContent = T.ready || ''; makeB.disabled = false;
        if (navigator.canShare && navigator.canShare({ files: [file] })) {
          makeB.textContent = T.share || makeB.textContent; readyFile = file;
        }
      };
      rec.start(250); requestAnimationFrame(draw);
    });
  });
})();
