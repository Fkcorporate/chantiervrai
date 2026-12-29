/* Aujourd'hui / Demain : un curseur qui fait glisser l'image du projet sur la vraie photo du chantier. */
(function () {
  'use strict';
  function wire(box) {
    var r = box.querySelector('.adn-range'); if (!r || box._adn) return; box._adn = 1;
    function set(v) { box.style.setProperty('--x', v + '%'); }
    r.addEventListener('input', function () { set(r.value); });
    set(r.value);
    if (!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) && box.dataset.hint !== '0') {
      // une petite invitation à glisser, une seule fois
      var t0 = null;
      function step(ts) { if (t0 === null) t0 = ts; var k = (ts - t0) / 1400; if (k >= 1 || box._touched) { set(r.value); return; }
        set(50 + 18 * Math.sin(k * Math.PI * 2) * (1 - k)); requestAnimationFrame(step); }
      var io = 'IntersectionObserver' in window ? new IntersectionObserver(function (es) { if (es[0].isIntersecting) { io.disconnect(); requestAnimationFrame(step); } }, { threshold: 0.6 }) : null;
      if (io) io.observe(box);
      r.addEventListener('pointerdown', function () { box._touched = 1; });
    }
  }
  function boot() { document.querySelectorAll('.adn-ba').forEach(wire); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
