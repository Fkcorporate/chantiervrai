/* Paiements : filtre par type, partage du bon à payer. */
(function () {
  'use strict';
  var list = document.getElementById('rc-list');
  document.querySelectorAll('.ag-flt button').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('.ag-flt button').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      var f = b.dataset.f;
      list.querySelectorAll('.rc').forEach(function (r) { r.hidden = !!f && r.dataset.kind !== f; });
      list.querySelectorAll('.rc-month').forEach(function (h) {     // un mois sans ligne visible disparaît aussi
        var n = h.nextElementSibling, any = false;
        while (n && !n.classList.contains('rc-month')) { if (n.classList.contains('rc') && !n.hidden) any = true; n = n.nextElementSibling; }
        h.hidden = !any;
      });
    });
  });
  if (navigator.share) document.querySelectorAll('[data-share]').forEach(function (b) {
    b.hidden = false;
    b.addEventListener('click', function () { navigator.share({ title: b.dataset.title, url: new URL(b.dataset.share, location.href).href }).catch(function () {}); });
  });
})();
