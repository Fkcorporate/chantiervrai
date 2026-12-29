/* Page d'accueil Fondarox : vidéo d'ouverture, en-tête qui se pose au défilement, maquette 3D à rejouer, apparitions douces. */
(function () {
  'use strict';
  var RM = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  var small = window.matchMedia && matchMedia('(max-width: 760px)').matches;

  /* Vidéo d'ouverture : version portrait sur téléphone, rien si l'économie de données est demandée */
  var v = document.getElementById('hv-video'), pb = document.getElementById('hv-pause');
  var saver = navigator.connection && navigator.connection.saveData;
  if (v) {
    if (small) v.poster = v.dataset.posterM;
    if (!RM && !saver) {
      v.src = small ? v.dataset.srcM : v.dataset.src;
      v.preload = 'auto';
      var p = v.play(); if (p && p.catch) p.catch(function () {});
      v.addEventListener('playing', function () { v.classList.add('on'); if (pb) pb.hidden = false; }, { once: true });
    }
    if (pb) pb.addEventListener('click', function () {
      var on = !v.paused;
      if (on) v.pause(); else v.play();
      pb.setAttribute('aria-pressed', on ? 'true' : 'false');
      pb.setAttribute('aria-label', on ? pb.dataset.off : pb.dataset.on);
    });
    // Hors écran, la vidéo s'arrête (batterie)
    if ('IntersectionObserver' in window) new IntersectionObserver(function (en) {
      if (!v.src || (pb && pb.getAttribute('aria-pressed') === 'true')) return;
      if (en[0].isIntersecting) { var q = v.play(); if (q && q.catch) q.catch(function () {}); } else v.pause();
    }).observe(v);
  }

  /* En-tête transparent sur la vidéo, plein une fois qu'on descend */
  var bar = document.getElementById('bar');
  function onScroll() { if (bar) bar.classList.toggle('bar-solid', window.scrollY > 40); }
  window.addEventListener('scroll', onScroll, { passive: true }); onScroll();

  /* Apparitions au défilement */
  var reveal = document.querySelectorAll('main section:not(.hv):not(.final) .in > *, .steps li, .trio > div, .rules > div, .w2');
  if (!RM && 'IntersectionObserver' in window) {
    var io = new IntersectionObserver(function (en) {
      en.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add('rv-on'); io.unobserve(e.target); } });
    }, { rootMargin: '0px 0px -8% 0px' });
    reveal.forEach(function (el, i) { el.classList.add('rv'); el.style.transitionDelay = (i % 4) * 70 + 'ms'; io.observe(el); });
  }

  /* Aujourd'hui / Demain : glisser entre le chantier et la maison finie ; une invitation à glisser à la première vue */
  var ba = document.getElementById('dm-ba');
  if (ba) {
    var r = ba.querySelector('input'), touched = false;
    var set = function (x) { ba.style.setProperty('--x', x + '%'); };
    r.addEventListener('input', function () { touched = true; set(r.value); });
    r.addEventListener('pointerdown', function () { touched = true; });
    if (!RM && 'IntersectionObserver' in window) {
      var seen = new IntersectionObserver(function (en) {
        if (!en[0].isIntersecting) return; seen.disconnect();
        var t0 = null;
        (function step(ts) { if (t0 === null) t0 = ts; var k = (ts - t0) / 2200; if (touched || k >= 1) { if (!touched) set(50); return; }
          set(50 - 34 * Math.sin(k * Math.PI * 2) * (1 - k * 0.6)); requestAnimationFrame(step); })(performance.now());
      }, { threshold: 0.55 });
      seen.observe(ba);
    }
  }

  /* Maquette 3D à rejouer */
  var box = document.getElementById('live-3d');
  function boot3d() {
    if (!box || !window.Maison3D) return;
    var m; try { m = JSON.parse(box.dataset.m3dLive); } catch (e) { return; }
    var names = []; try { names = JSON.parse(document.getElementById('live-names').textContent); } catch (e) {}
    var SEQ = ['site', 'fouilles', 'fond', 'soub', 'dalle0', 'murs0', 'dalle1', 'murs1', 'toit', 'menext', 'enduit', 'peinture', 'ext', 'piscine'];
    var view = window.Maison3D.View(box, m);
    var range = document.getElementById('live-range'), nm = document.getElementById('live-name'), nn = document.getElementById('live-n');
    var play = document.getElementById('live-play'), timer = 0;
    function show(n, cur) {
      // n étapes faites ; « cur » : l'étape n est en cours (dorée) plutôt que finie
      var st = {};
      SEQ.forEach(function (k, i) { st[k] = i < n - 1 ? 'done' : i === n - 1 ? (cur ? 'cur' : 'done') : 'todo'; });
      view.setState(st);
      range.value = n;
      nn.textContent = n + ' / ' + SEQ.length;
      nm.textContent = names[n - 1] || '';
    }
    function stop() { clearTimeout(timer); timer = 0; play.classList.remove('is-on'); }
    function run(n) {
      show(n, true);
      timer = setTimeout(function () {
        show(n, false);
        if (n < SEQ.length) timer = setTimeout(function () { run(n + 1); }, 260); else stop();
      }, 620);
    }
    range.addEventListener('input', function () { stop(); show(+range.value, +range.value < SEQ.length); });
    play.addEventListener('click', function () { stop(); play.classList.add('is-on'); run(1); });
    show(SEQ.length, false);
    // Première fois à l'écran : la maison se construit toute seule
    if (!RM && 'IntersectionObserver' in window) {
      var once = new IntersectionObserver(function (en) {
        if (en[0].isIntersecting) { once.disconnect(); play.classList.add('is-on'); run(1); }
      }, { threshold: 0.45 });
      once.observe(box);
    }
  }
  if (window.Maison3D) boot3d(); else window.addEventListener('load', boot3d);
})();
