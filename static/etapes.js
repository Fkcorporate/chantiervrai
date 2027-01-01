/* Fondarox — onglet Étapes sur ordinateur : la liste à gauche, le détail à droite, sans recharger la page.
   Sur téléphone, rien ne change : chaque ligne ouvre la page de l'étape. */
(function () {
  var det = document.querySelector('.sx-det');
  if (!det) return;
  var mq = window.matchMedia('(min-width: 1100px)');
  var RM = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var cur = null;

  function rows() { return Array.prototype.slice.call(document.querySelectorAll('.sx-st[data-id], .cst-li[data-id]')); }

  function show(id, focus) {
    var tpl = document.getElementById('sxd-' + id);
    if (!tpl) return;
    rows().forEach(function (li) { li.classList.toggle('sel', li.dataset.id === String(id)); });
    var node = tpl.content.cloneNode(true);
    det.innerHTML = '';
    det.appendChild(node);
    var box = det.firstElementChild;
    if (box && !RM) { box.classList.add('sxd-in'); }
    var big = det.querySelector('.sxd-big');
    det.querySelectorAll('.sxd-th button').forEach(function (b) {
      b.addEventListener('click', function () {
        if (!big) return;
        det.querySelectorAll('.sxd-th button').forEach(function (x) { x.classList.toggle('on', x === b); });
        big.classList.remove('sxd-fade'); void big.offsetWidth; big.classList.add('sxd-fade');
        big.src = b.dataset.src;
      });
    });
    cur = String(id);
    try { history.replaceState(null, '', location.pathname + location.search + '#e' + id); } catch (e) {}
    if (focus) { var h = det.querySelector('h2'); if (h) { h.setAttribute('tabindex', '-1'); h.focus({ preventScroll: true }); } }
  }

  function first() {
    var m = /^#e(\d+)$/.exec(location.hash);
    if (m && document.getElementById('sxd-' + m[1])) return m[1];
    var pick = document.querySelector('.cst-li.st-en_cours[data-id]') || document.querySelector('.sx-st.st-declare[data-id]') || document.querySelector('.sx-st.st-en_cours[data-id]') || document.querySelector('.sx-st[data-id], .cst-li[data-id]');
    return pick && pick.dataset.id;
  }

  document.addEventListener('click', function (e) {
    if (!mq.matches) return;
    var li = e.target.closest('.sx-st[data-id], .cst-li[data-id]');
    if (!li || e.target.closest('.sx-acts a, .sx-after a, form, button')) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey) return;            // ouvrir dans un nouvel onglet reste possible
    e.preventDefault();
    show(li.dataset.id, false);
  });

  document.addEventListener('keydown', function (e) {
    if (!mq.matches || !cur || (e.key !== 'ArrowDown' && e.key !== 'ArrowUp')) return;
    if (e.target.closest('input, select, textarea')) return;
    var vis = rows().filter(function (li) { return !li.hidden && li.offsetParent; });
    var i = vis.findIndex(function (li) { return li.dataset.id === cur; });
    var nx = vis[i + (e.key === 'ArrowDown' ? 1 : -1)];
    if (nx) { e.preventDefault(); show(nx.dataset.id, false); nx.scrollIntoView({ block: 'nearest', behavior: RM ? 'auto' : 'smooth' }); }
  });

  function init() { if (mq.matches && !cur) { var id = first(); if (id) show(id, false); } }
  init();
  if (mq.addEventListener) mq.addEventListener('change', init);
})();
