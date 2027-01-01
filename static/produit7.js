/* Page d'accueil Fondarox v7 : vidéo d'ouverture, en-tête qui se pose au défilement, maquette 3D à rejouer, apparitions douces. */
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

  /* Barre : transparente sur la vidéo, en verre dépoli dès qu'on descend ; barre d'action en bas sur téléphone */
  var bar = document.getElementById('nv'), st7 = document.getElementById('sticky7');
  function onScroll() {
    var y = window.scrollY;
    if (bar) bar.classList.toggle('solid', y > 30 || document.body.classList.contains('nv-open'));
    if (st7) st7.classList.toggle('on', y > window.innerHeight * 0.7 && (window.innerHeight + y) < document.body.scrollHeight - 260);
  }
  window.addEventListener('scroll', onScroll, { passive: true }); onScroll();

  /* Menu du téléphone */
  var bg = document.getElementById('nv-burger'), sh = document.getElementById('nv-sheet');
  function menu(on) {
    if (!bg || !sh) return;
    sh.hidden = !on; bg.setAttribute('aria-expanded', on ? 'true' : 'false');
    document.body.classList.toggle('nv-open', on); onScroll();
  }
  if (bg) bg.addEventListener('click', function () { menu(sh.hidden); });
  if (sh) sh.addEventListener('click', function (e) { if (e.target.closest('a')) menu(false); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') menu(false); });

  /* Apparitions au défilement, avec un léger décalage entre voisins */
  var reveal = document.querySelectorAll('[data-rv]');
  if (!RM && 'IntersectionObserver' in window) {
    var io = new IntersectionObserver(function (en) {
      en.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add('rv-on'); io.unobserve(e.target); } });
    }, { rootMargin: '0px 0px -8% 0px' });
    reveal.forEach(function (el) {
      var sib = el.parentElement ? Array.prototype.indexOf.call(el.parentElement.children, el) : 0;
      el.style.transitionDelay = (sib % 4) * 80 + 'ms'; io.observe(el);
    });
  } else reveal.forEach(function (el) { el.classList.add('rv-on'); });

  /* Chiffres qui défilent jusqu'à leur valeur */
  var nums = document.querySelectorAll('[data-count]');
  if (!RM && 'IntersectionObserver' in window) {
    var cio = new IntersectionObserver(function (en) {
      en.forEach(function (e) {
        if (!e.isIntersecting) return; cio.unobserve(e.target);
        var el = e.target, v = +el.dataset.count, t0 = null; if (!v) return;
        (function step(t) { if (t0 === null) t0 = t; var k = Math.min(1, (t - t0) / 1100); el.textContent = Math.round(v * (1 - Math.pow(1 - k, 3))); if (k < 1) requestAnimationFrame(step); })(performance.now());
      });
    }, { threshold: 0.6 });
    nums.forEach(function (n) { if (+n.dataset.count) { n.textContent = '0'; cio.observe(n); } });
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
