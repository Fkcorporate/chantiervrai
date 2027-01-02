/* Fondarox : confort d'utilisation, sur toutes les pages.
   - Mots techniques expliqués au toucher (glossaire fourni par le serveur, dans la langue de la page).
   - Formulaires : le bouton indique l'envoi en cours et empêche le double envoi.
   - Messages de confirmation qui s'effacent seuls ; messages d'erreur gardés jusqu'à fermeture.
   - Bandeau discret quand le téléphone perd le réseau.
   - Images qui apparaissent en fondu une fois chargées. */
(function () {
  var T = function (m) { return (window.CV_T && window.CV_T[m]) || m; };
  var main = document.querySelector('main');

  /* ---------- Glossaire ---------- */
  var gloss = window.CV_GLOSS || [];
  var SKIP = /^(A|BUTTON|LABEL|INPUT|SELECT|TEXTAREA|OPTION|SCRIPT|STYLE|H1|H2|H3|H4|TH|DT|NAV|CODE|SUMMARY)$/;
  function esc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  var bubble = null, opened = null;
  function closeBubble() {
    if (bubble) { bubble.remove(); bubble = null; }
    if (opened) { opened.setAttribute('aria-expanded', 'false'); opened = null; }
  }
  function openBubble(btn) {
    if (opened === btn) { closeBubble(); return; }
    closeBubble();
    bubble = document.createElement('div');
    bubble.className = 'gloss-bubble'; bubble.setAttribute('role', 'tooltip'); bubble.id = 'gloss-bubble';
    bubble.innerHTML = '<b></b><span></span>';
    bubble.querySelector('b').textContent = btn.textContent;
    bubble.querySelector('span').textContent = btn.dataset.def;
    document.body.appendChild(bubble);
    var r = btn.getBoundingClientRect(), w = Math.min(320, window.innerWidth - 24);
    bubble.style.width = w + 'px';
    var left = Math.max(12, Math.min(r.left + window.scrollX, window.scrollX + window.innerWidth - w - 12));
    var top = r.bottom + window.scrollY + 8;
    if (r.bottom + bubble.offsetHeight + 16 > window.innerHeight && r.top > bubble.offsetHeight + 16) top = r.top + window.scrollY - bubble.offsetHeight - 8;
    bubble.style.left = left + 'px'; bubble.style.top = top + 'px';
    btn.setAttribute('aria-expanded', 'true'); btn.setAttribute('aria-describedby', 'gloss-bubble');
    opened = btn;
  }
  if (main && gloss.length) {
    var done = {};
    var entries = gloss.map(function (e) {
      return { forms: e[0], def: e[1], re: new RegExp('(^|[^\\wÀ-ÿ])(' + e[0].map(esc).join('|') + ')(?![\\wÀ-ÿ])', 'i') };
    });
    var walker = document.createTreeWalker(main, NodeFilter.SHOW_TEXT, {
      acceptNode: function (n) {
        if (!n.nodeValue || n.nodeValue.length < 3) return NodeFilter.FILTER_REJECT;
        for (var p = n.parentNode; p && p !== main; p = p.parentNode) {
          if (SKIP.test(p.tagName) || (p.classList && (p.classList.contains('term') || p.classList.contains('no-gloss')))) return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    var nodes = []; while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach(function (node) {
      entries.forEach(function (e, i) {
        if (done[i] || !node.parentNode) return;
        var m = e.re.exec(node.nodeValue);
        if (!m) return;
        done[i] = true;
        var start = m.index + m[1].length, word = m[2];
        var after = node.splitText(start); after.nodeValue = after.nodeValue.slice(word.length);
        var b = document.createElement('button');
        b.type = 'button'; b.className = 'term'; b.textContent = word; b.dataset.def = e.def;
        b.setAttribute('aria-expanded', 'false'); b.title = T("Qu'est-ce que c'est ?");
        after.parentNode.insertBefore(b, after);
        node = after;   // la suite du texte peut contenir d'autres mots
      });
    });
    document.addEventListener('click', function (ev) {
      var t = ev.target.closest && ev.target.closest('.term');
      if (t) { ev.preventDefault(); ev.stopPropagation(); openBubble(t); return; }
      if (bubble && !bubble.contains(ev.target)) closeBubble();
    });
    document.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') closeBubble(); });
    window.addEventListener('resize', closeBubble);
  }

  /* ---------- Formulaires : envoi en cours, pas de double envoi ---------- */
  document.addEventListener('submit', function (ev) {
    var f = ev.target;
    if (ev.defaultPrevented || f.method.toLowerCase() !== 'post' || f.target || f.dataset.nolock !== undefined || f.id === 'proof-form') return;
    if (f.dataset.busy === '1') { ev.preventDefault(); return; }
    f.dataset.busy = '1'; f.setAttribute('aria-busy', 'true');
    var btn = ev.submitter || f.querySelector('button[type=submit], button:not([type])');
    // désactivé juste après le départ du formulaire, pour garder la valeur du bouton cliqué
    setTimeout(function () {
      f.querySelectorAll('button').forEach(function (b) { b.disabled = true; });
      if (btn) { btn.dataset.label = btn.innerHTML; btn.classList.add('is-busy'); }
    }, 0);
    setTimeout(function () { unlock(f); }, 15000);   // réseau lent : on rend la main
  }, false);
  function unlock(f) {
    delete f.dataset.busy; f.removeAttribute('aria-busy');
    f.querySelectorAll('button').forEach(function (b) { b.disabled = false; b.classList.remove('is-busy'); });
  }
  window.addEventListener('pageshow', function (e) { if (e.persisted) document.querySelectorAll('form[data-busy]').forEach(unlock); });

  /* ---------- Messages ---------- */
  document.querySelectorAll('.flash').forEach(function (fl) {
    var x = document.createElement('button');
    x.type = 'button'; x.className = 'flash-close'; x.setAttribute('aria-label', T('Fermer')); x.textContent = '×';
    x.addEventListener('click', function () { hide(fl); });
    fl.appendChild(x);
    if (fl.classList.contains('ok')) setTimeout(function () { hide(fl); }, 6000);
  });
  function hide(fl) { fl.classList.add('is-leaving'); setTimeout(function () { fl.remove(); }, 260); }

  /* ---------- Réseau ---------- */
  var bar = null;
  function net() {
    if (!navigator.onLine) {
      if (!bar) {
        bar = document.createElement('div'); bar.className = 'netbar'; bar.setAttribute('role', 'status');
        document.body.appendChild(bar);
      }
      bar.classList.remove('back'); bar.textContent = T("Hors ligne : vos photos prises dans l'application sont gardées et partiront au retour du réseau.");
    } else if (bar) {
      bar.classList.add('back'); bar.textContent = T('Connexion rétablie.');
      var b = bar; bar = null; setTimeout(function () { b.remove(); }, 2500);
    }
  }
  window.addEventListener('online', net); window.addEventListener('offline', net); net();

  /* ---------- Images en fondu ---------- */
  document.querySelectorAll('main img').forEach(function (im) {
    if (im.complete) return;
    im.classList.add('fade-img');
    im.addEventListener('load', function () { im.classList.add('is-loaded'); }, { once: true });
    im.addEventListener('error', function () { im.classList.add('is-loaded'); }, { once: true });
  });
})();

/* Panneau « Plus » (menu de l'application sur téléphone) */
(function () {
  document.addEventListener('click', function (ev) {
    var open = ev.target.closest && ev.target.closest('[data-sheet]');
    if (open) {
      var d = document.getElementById(open.dataset.sheet);
      if (d && d.showModal) { d.showModal(); d.classList.add('is-open'); open.setAttribute('aria-expanded', 'true'); }
      return;
    }
    var dlg = ev.target.closest && ev.target.closest('dialog.sheet');
    if (ev.target.matches && ev.target.matches('dialog.sheet')) dlg = ev.target;   // clic sur le fond
    if (dlg && (ev.target === dlg || ev.target.closest('[data-close]'))) closeSheet(dlg);
  });
  function closeSheet(d) {
    d.classList.remove('is-open'); d.classList.add('is-closing');
    setTimeout(function () { d.classList.remove('is-closing'); if (d.open) d.close(); }, 200);
    document.querySelectorAll('[data-sheet="' + d.id + '"]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
  }
  document.querySelectorAll('dialog.sheet').forEach(function (d) {
    d.addEventListener('cancel', function (e) { e.preventDefault(); closeSheet(d); });
  });
})();

/* Barre du haut : un fin trait apparaît dès qu'on fait défiler */
(function () {
  var bar = document.querySelector('.appbar');
  if (!bar) return;
  var on = false;
  function tick() { var s = window.scrollY > 4; if (s !== on) { on = s; bar.classList.toggle('scrolled', s); } }
  window.addEventListener('scroll', tick, { passive: true }); tick();
})();

/* Titre compact de la barre du haut : il apparaît quand le grand titre de la page sort de l'écran */
(function () {
  var title = document.getElementById('ab-title'),
      h1 = [].slice.call(document.querySelectorAll('main h1')).filter(function (h) { return h.offsetParent; })[0];   // le premier titre visible (la version ordinateur est masquée)
  if (!title || !h1 || !('IntersectionObserver' in window) || window.innerWidth >= 1000) return;
  if (h1.getBoundingClientRect().top > 520) return;          // grand titre loin du haut : barre toujours titrée
  title.style.transition = 'none'; title.classList.add('is-hidden');
  void title.offsetHeight; title.style.transition = '';          // masqué d'emblée, sans animation au chargement
  new IntersectionObserver(function (es) { title.classList.toggle('is-hidden', es[0].isIntersecting); },
    { rootMargin: '-60px 0px 0px 0px' }).observe(h1);
})();

/* Flèche de retour de la barre du haut : elle suit le lien « ← … » de la page quand il existe (parent exact) */
(function () {
  var back = document.querySelector('.appbar .ab-back');
  var link = document.querySelector('main .backlink[href]');
  if (back && link) {
    back.setAttribute('href', link.getAttribute('href'));
    back.removeAttribute('onclick');
  }
})();

/* Envoi de fichiers : une zone claire, dans la langue de la page, au lieu du « Choose Files / No file chosen » du navigateur.
   Le vrai champ reste en place (transparent, par-dessus la zone) : clic, clavier, glisser-déposer et validation restent ceux du navigateur. */
(function () {
  var T = function (m, n) { var s = (window.CV_T && window.CV_T[m]) || m; return n == null ? s : s.replace('%(n)s', n); };
  var ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></svg>';
  function enhance(inp) {
    if (inp.dataset.fz || inp.classList.contains('hidden') || inp.closest('.camera, .filezone, .by-quote')) return;
    if (getComputedStyle(inp).display === 'none') return;
    inp.dataset.fz = '1';
    var zone = document.createElement('span');
    zone.className = 'filezone';
    var multi = inp.multiple;
    zone.innerHTML = '<span class="fz-ico">' + ICON + '</span><span class="fz-txt"><b></b><span class="fz-name"></span></span>';
    var title = zone.querySelector('b'), name = zone.querySelector('.fz-name');
    function update() {
      var f = inp.files || [];
      zone.classList.toggle('has-file', f.length > 0);
      title.textContent = f.length ? T('Changer') : T(multi ? 'Choisir des fichiers' : 'Choisir un fichier');
      name.textContent = !f.length ? T('Aucun fichier choisi') : f.length === 1 ? f[0].name : T('%(n)s fichiers choisis', f.length);
    }
    inp.parentNode.insertBefore(zone, inp);
    zone.appendChild(inp);
    inp.addEventListener('change', update);
    ['dragenter', 'dragover'].forEach(function (e) { inp.addEventListener(e, function () { zone.classList.add('is-drag'); }); });
    ['dragleave', 'drop'].forEach(function (e) { inp.addEventListener(e, function () { zone.classList.remove('is-drag'); }); });
    var form = inp.form;
    if (form) form.addEventListener('reset', function () { setTimeout(update, 0); });
    update();
  }
  document.querySelectorAll('main input[type=file]').forEach(enhance);

  /* Mot de passe : un œil pour vérifier ce qu'on a tapé (utile sur téléphone) */
  var EYE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  var EYE_OFF = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 3l18 18"/><path d="M10.6 5.1A10.9 10.9 0 0 1 12 5c6.4 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.1M6.6 6.6C3.9 8.4 2 12 2 12s3.6 7 10 7a9.7 9.7 0 0 0 4.3-1"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>';
  document.querySelectorAll('main input[type=password]').forEach(function (inp) {
    if (inp.closest('.pw-wrap')) return;
    var wrap = document.createElement('span');
    wrap.className = 'pw-wrap';
    inp.parentNode.insertBefore(wrap, inp);
    wrap.appendChild(inp);
    var b = document.createElement('button');
    b.type = 'button'; b.className = 'pw-eye'; b.innerHTML = EYE;
    b.setAttribute('aria-label', T('Afficher le mot de passe'));
    b.addEventListener('click', function () {
      var show = inp.type === 'password';
      inp.type = show ? 'text' : 'password';
      b.innerHTML = show ? EYE_OFF : EYE;
      b.setAttribute('aria-label', T(show ? 'Masquer le mot de passe' : 'Afficher le mot de passe'));
      b.setAttribute('aria-pressed', show ? 'true' : 'false');
      inp.focus();
    });
    wrap.appendChild(b);
  });
})();

/* Glisser pour payer : un geste volontaire avant de verser de l'argent, comme dans une application bancaire.
   Le vrai bouton reste dans le formulaire (masqué visuellement) : au clavier, Tab puis Entrée valide comme avant. */
(function () {
  var ARROW = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14"/><path d="M13 6l6 6-6 6"/></svg>';
  var CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12l5 5L19 7"/></svg>';
  document.querySelectorAll('main button[data-slide]').forEach(function (btn) {
    var form = btn.form; if (!form) return;
    var track = document.createElement('div');
    track.className = 'slide-pay' + (btn.disabled ? ' is-disabled' : '') + (btn.classList.contains('pv-anyway') ? ' is-anyway' : '');
    track.setAttribute('aria-hidden', 'true');
    track.innerHTML = '<span class="sp-fill"></span><span class="sp-label"></span><span class="sp-knob">' + ARROW + '</span>';
    track.querySelector('.sp-label').textContent = btn.dataset.slide;
    btn.parentNode.insertBefore(track, btn);
    btn.classList.add('sr-pay');
    var knob = track.querySelector('.sp-knob'), fill = track.querySelector('.sp-fill');
    var startX = 0, x = 0, max = 0, dragging = false;
    function place(v) { x = Math.max(0, Math.min(max, v)); knob.style.transform = 'translateX(' + x + 'px)'; fill.style.width = (x + 58) + 'px'; }
    function reset() { knob.style.transition = 'transform .25s ease'; fill.style.transition = 'width .25s ease'; place(0);
      setTimeout(function () { knob.style.transition = ''; fill.style.transition = ''; }, 260); }
    knob.addEventListener('pointerdown', function (e) {
      if (btn.disabled || track.classList.contains('is-done')) return;
      dragging = true; track.classList.add('is-dragging');
      max = track.clientWidth - knob.offsetWidth - 12; startX = e.clientX - x;
      knob.setPointerCapture(e.pointerId); e.preventDefault();
    });
    knob.addEventListener('pointermove', function (e) { if (dragging) place(e.clientX - startX); });
    function end() {
      if (!dragging) return; dragging = false; track.classList.remove('is-dragging');
      if (x >= max * 0.92) {
        place(max); track.classList.add('is-done'); knob.innerHTML = CHECK;
        // Arrivé au bout : la piste devient verte, une coche se dessine, des paillettes dorées éclatent
        var lab = track.querySelector('.sp-label'); lab.textContent = btn.dataset.done || (window.CV_T && CV_T['Paiement envoyé']) || 'Paiement envoyé';
        if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
          var cf = document.createElement('span'); cf.className = 'sp-conf'; cf.setAttribute('aria-hidden', 'true');
          for (var k = 0; k < 14; k++) { var q = document.createElement('i'); q.style.setProperty('--x', (Math.random() * 100) + '%'); q.style.setProperty('--r', (Math.random() * 360) + 'deg');
            q.style.setProperty('--d', (Math.random() * 0.25) + 's'); q.style.background = ['#E8CB97', '#F1DBAE', '#4ADE80', '#FFFFFF'][k % 4]; cf.appendChild(q); }
          track.appendChild(cf);
        }
        if (navigator.vibrate) navigator.vibrate([12, 50, 18]);
        setTimeout(function () { if (form.requestSubmit) form.requestSubmit(btn); else btn.click(); }, 650);
      } else reset();
    }
    knob.addEventListener('pointerup', end);
    knob.addEventListener('pointercancel', end);
    // Un simple appui ne paie pas : il montre le geste attendu
    knob.addEventListener('click', function () {
      if (btn.disabled || track.classList.contains('is-done') || x > 4) return;
      max = track.clientWidth - knob.offsetWidth - 12;
      knob.style.transition = 'transform .3s ease'; place(Math.min(48, max)); setTimeout(reset, 320);
    });
  });
})();

/* Caméra plein écran : la position trouvée s'affiche aussi par-dessus le viseur */
(function () {
  var src = document.getElementById('gps-status'), dst = document.querySelector('#camera .cam-gps');
  if (!src || !dst) return;
  function sync() {
    var t = (src.textContent || '').trim();
    dst.textContent = t;
    dst.classList.toggle('is-ok', /(trouvée|found|précision|accuracy)/i.test(t) && !/(refus|denied)/i.test(t));
  }
  sync();
  new MutationObserver(sync).observe(src, { childList: true, characterData: true, subtree: true });
  // Échap ferme la caméra comme le bouton Annuler
  document.addEventListener('keydown', function (e) {
    var cam = document.getElementById('camera'), close = document.getElementById('cam-close');
    if (e.key === 'Escape' && cam && !cam.classList.contains('hidden') && close) close.click();
  });
})();

/* Panneau « Toutes les fonctions » : recherche instantanée, et la recherche reprend la main à l'ouverture */
(function () {
  var dr = document.getElementById('fn-drawer'), q = document.getElementById('fn-q');
  if (!dr || !q) return;
  var norm = function (s) { return (s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); };
  var items = [].slice.call(dr.querySelectorAll('.dr-item'));
  items.forEach(function (a) { a.dataset.n = norm(a.dataset.q); });
  var empty = dr.querySelector('.dr-empty');
  // Mode simple : « Autres fonctions » est replié ; un toucher le déplie, la recherche y cherche aussi
  var more = dr.querySelector('[data-collapsed]'), moreBtn = more && more.querySelector('.dr-more-btn'),
      moreList = more && more.querySelector('ul'), opened = false;
  var setMore = function (open) {
    if (!more) return;
    moreList.hidden = !open; moreBtn.setAttribute('aria-expanded', open ? 'true' : 'false'); more.classList.toggle('is-open', open);
  };
  if (moreBtn) moreBtn.addEventListener('click', function () {
    opened = moreList.hidden; setMore(opened);
    if (opened) setTimeout(function () { moreBtn.scrollIntoView({block: 'start', behavior: 'smooth'}); }, 30);
  });
  q.addEventListener('input', function () {
    var words = norm(q.value).split(/\s+/).filter(Boolean), shown = 0;
    items.forEach(function (a) {
      var ok = words.every(function (w) { return a.dataset.n.indexOf(w) > -1; });
      a.parentNode.hidden = !ok; if (ok) shown++;
    });
    dr.querySelectorAll('[data-group]').forEach(function (g) { g.hidden = !g.querySelector('li:not([hidden])'); });
    if (more) setMore(words.length ? !more.hidden : opened);
    empty.hidden = shown > 0;
  });
  // Entrée ouvre le premier résultat
  q.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter') return;
    var first = dr.querySelector('li:not([hidden]) .dr-item'); if (first) { e.preventDefault(); first.click(); }
  });
  // Sur ordinateur, le curseur va directement dans la recherche ; sur téléphone on évite d'ouvrir le clavier
  new MutationObserver(function () {
    if (dr.open && window.matchMedia('(min-width: 1000px)').matches) setTimeout(function () { q.focus(); }, 60);
    if (!dr.open) { q.value = ''; q.dispatchEvent(new Event('input')); }
  }).observe(dr, { attributes: true, attributeFilter: ['open'] });
  // Raccourci clavier : « / » ouvre le panneau
  document.addEventListener('keydown', function (e) {
    if (e.key === '/' && !/input|textarea|select/i.test((document.activeElement || {}).tagName || '') && !dr.open) {
      e.preventDefault(); dr.showModal(); dr.classList.add('is-open');
    }
  });
})();

/* Raccourcis de l'accueil : ouvrent « Toutes les fonctions » directement à la bonne famille */
document.addEventListener('click', function (e) {
  var b = e.target.closest && e.target.closest('[data-group-go]');
  if (!b) return;
  setTimeout(function () {
    var g = document.getElementById(b.dataset.groupGo);
    if (!g) return;
    g.scrollIntoView({block: 'start'});
    g.classList.add('dr-flash');
    setTimeout(function () { g.classList.remove('dr-flash'); }, 1400);
  }, 80);
});

/* Montants lisibles pendant la saisie : 1250000 → 1 250 000 */
document.querySelectorAll('input[data-money]').forEach(function (i) {
  i.addEventListener('input', function () {
    var v = parseInt(i.value.replace(/\D/g, ''), 10);
    i.value = v ? v.toLocaleString('fr-FR').replace(/ | /g, ' ') : '';
  });
});

/* « ＋ › Photo » : la page du chantier s'ouvre directement sur l'appareil photo, comme Snapchat */
(function () {
  if (location.hash !== '#photo') return;
  var go = function () {
    var b = document.getElementById('shoot');
    if (!b) return;
    history.replaceState(null, '', location.pathname + location.search);
    b.scrollIntoView({block: 'center'}); b.click();
  };
  if (document.readyState === 'complete') setTimeout(go, 150); else window.addEventListener('load', function () { setTimeout(go, 150); });
})();

/* Ordinateur : palette de commandes (⌘K / Ctrl+K ou « / »), filtrage au clavier */
(function () {
  var dlg = document.getElementById('dk-cmd');
  if (!dlg || !dlg.showModal) return;
  var input = dlg.querySelector('input'), sel = 0;
  function links() { return [].slice.call(dlg.querySelectorAll('li a')).filter(function (a) { return a.parentNode.style.display !== 'none'; }); }
  function mark() { var l = links(); l.forEach(function (a, i) { a.classList.toggle('on', i === sel); }); if (l[sel]) l[sel].scrollIntoView({ block: 'nearest' }); }
  function filter() {
    var q = input.value.trim().toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
    dlg.querySelectorAll('li').forEach(function (li) {
      if (li.classList.contains('dk-cmd-h')) { li.style.display = q ? 'none' : ''; return; }
      var t = li.textContent.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
      li.style.display = !q || t.indexOf(q) > -1 ? '' : 'none';
    });
    sel = 0; mark();
  }
  function open() { input.value = ''; filter(); dlg.showModal(); input.focus(); }
  document.querySelectorAll('[data-cmdk]').forEach(function (b) { b.addEventListener('click', open); });
  document.addEventListener('keydown', function (e) {
    var typing = /INPUT|TEXTAREA|SELECT/.test((document.activeElement || {}).tagName || '');
    if ((e.key === 'k' && (e.metaKey || e.ctrlKey)) || (e.key === '/' && !typing && !dlg.open)) { e.preventDefault(); open(); }
  });
  input.addEventListener('input', filter);
  input.addEventListener('keydown', function (e) {
    var l = links();
    if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(sel + 1, l.length - 1); mark(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(sel - 1, 0); mark(); }
    else if (e.key === 'Enter' && l[sel]) { e.preventDefault(); location.href = l[sel].href; }
  });
  dlg.addEventListener('click', function (e) { if (e.target === dlg) dlg.close(); });
})();
/* Ordinateur : une ligne de tableau entière est cliquable */
document.addEventListener('click', function (e) {
  var tr = e.target.closest && e.target.closest('tr[data-href]');
  if (tr && !e.target.closest('a,button,form')) location.href = tr.dataset.href;
});

/* Page « Plus » du chantier : recherche dans toutes les fonctions, y compris celles masquées */
(function () {
  var box = document.querySelector('[data-px]');
  if (!box) return;
  var q = box.querySelector('[data-px-q]'), empty = box.querySelector('[data-px-empty]');
  var norm = function (t) { return (t || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); };
  var items = [].slice.call(box.querySelectorAll('[data-px-it]'));
  items.forEach(function (a) { a.dataset.n = norm(a.dataset.n); });
  q.addEventListener('input', function () {
    var words = norm(q.value).split(/\s+/).filter(Boolean), shown = 0;
    items.forEach(function (a) {
      var ok = !words.length || words.every(function (w) { return a.dataset.n.indexOf(w) > -1; });
      a.hidden = !ok; if (ok && words.length) shown++;
    });
    box.querySelectorAll('[data-px-grp]').forEach(function (g) {
      if (g.hasAttribute('data-px-keep')) { g.hidden = words.length > 0; return; }
      g.hidden = words.length ? !g.querySelector('[data-px-it]:not([hidden])') : false;
    });
    box.querySelectorAll('[data-px-fold]').forEach(function (d) { if (words.length) { if (!d.open) { d.open = true; d.dataset.auto = '1'; } } else if (d.dataset.auto) { d.open = false; delete d.dataset.auto; } });
    empty.hidden = !words.length || shown > 0;
    box.classList.toggle('px-searching', words.length > 0);
  });
  /* « Voir les N autres » : déplie la famille */
  box.querySelectorAll('[data-px-more]').forEach(function (b) {
    b.addEventListener('click', function () {
      var g = b.closest('[data-px-grp]'), open = !g.classList.contains('px-open');
      g.classList.toggle('px-open', open); b.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (!b.dataset.more) b.dataset.more = b.firstChild.textContent;
      b.firstChild.textContent = open ? (b.dataset.less || '') : b.dataset.more;
    });
    b.dataset.less = box.dataset.less || '';
  });
})();

/* Téléphone : les tableaux deviennent des fiches lisibles (une ligne = une carte, chaque valeur avec son titre),
   et les liens « ← … » en double avec le bouton retour de la barre du haut sont masqués. */
(function () {
  var main = document.querySelector('main');
  if (!main) return;
  main.querySelectorAll('table').forEach(function (t) {
    if (t.classList.contains('no-cards') || t.closest('.no-cards, .dk-only, .dk-card')) return;
    var heads = [].map.call(t.querySelectorAll('thead th'), function (th) { return th.textContent.trim(); });
    if (heads.length < 3) return;
    t.classList.add('rt');
    t.querySelectorAll('tbody tr').forEach(function (tr) {
      [].forEach.call(tr.children, function (td, i) {
        if (td.hasAttribute('colspan')) { td.classList.add('rt-full'); return; }
        if (heads[i]) td.setAttribute('data-label', heads[i]);
      });
    });
  });
  if (document.querySelector('.appbar .ab-back')) {
    [].slice.call(main.children, 0, 4).forEach(function (el) {
      if (el.tagName === 'A' && /^\s*←/.test(el.textContent)) el.classList.add('dup-back');
    });
  }
})();

/* Carte qui ne s'affiche pas (réseau lent, Leaflet bloqué) : un message clair au lieu d'un bloc gris. */
(function () {
  var T = function (m) { return (window.CV_T && window.CV_T[m]) || m; };
  function check() {
    document.querySelectorAll('.map, .sat-map').forEach(function (el) {
      if (el.classList.contains('leaflet-container') || el.classList.contains('map-off')) return;
      el.classList.add('map-off');
      var box = document.createElement('div');
      box.className = 'map-off-msg';
      box.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4l-6 2.5v13L9 17l6 2.5 6-2.5v-13L15 6.5z"/><path d="M9 4v13"/><path d="M15 6.5v13"/></svg><span></span>';
      box.querySelector('span').textContent = T('Carte indisponible pour le moment.');
      if (el.dataset.lat) {
        var a = document.createElement('a');
        a.href = 'https://www.google.com/maps/@' + el.dataset.lat + ',' + el.dataset.lng + ',120m/data=!3m1!1e3';
        a.target = '_blank'; a.rel = 'noopener'; a.textContent = T('Ouvrir dans Google Maps');
        box.appendChild(a);
      }
      el.appendChild(box);
    });
  }
  if (document.readyState === 'complete') setTimeout(check, 2500);
  else window.addEventListener('load', function () { setTimeout(check, 2500); });
})();

/* Fin du reflet de chargement dès que l'image est là */
(function () {
  function done(img) { img.classList.add('is-loaded'); }
  document.querySelectorAll('.proof img, .gallery img, img.sat').forEach(function (img) {
    if (img.complete && img.naturalWidth) done(img);
    else { img.addEventListener('load', function () { done(img); }); img.addEventListener('error', function () { done(img); }); }
  });
})();

/* Tableaux .er-cardify : en fiches sur téléphone, chaque cellule reprend le titre de sa colonne. */
(function () {
  function cardify() {
    [].forEach.call(document.querySelectorAll('table.er-cardify:not([data-carded])'), function (t) {
      var heads = [].map.call(t.querySelectorAll('thead th'), function (th) { return th.textContent.trim(); });
      [].forEach.call(t.querySelectorAll('tbody tr'), function (tr) {
        [].forEach.call(tr.children, function (td, i) { if (heads[i] && !td.hasAttribute('data-label')) td.setAttribute('data-label', heads[i]); });
      });
      t.setAttribute('data-carded', '1');
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', cardify); else cardify();
})();

/* Déconnexion : les pages gardées pour le travail sans réseau sont effacées du téléphone (un autre compte peut s'y connecter).
   Les envois en attente restent : ils sont rattachés à leur compte et partiront à sa prochaine connexion. */
document.addEventListener('submit', function (e) {
  var f = e.target;
  if (f && f.getAttribute && /\/deconnexion$/.test(f.getAttribute('action') || '') && window.caches) { try { caches.delete('fondarox-pages'); } catch (x) {} }
}, true);

/* Accueil propriétaire : le point actif suit la carte de chantier visible */
(function () {
  var row = document.querySelector('.oh-projects:not(.single)'); if (!row) return;
  var dots = document.querySelectorAll('.oh-dots span'); if (!dots.length) return;
  row.addEventListener('scroll', function () {
    var w = row.firstElementChild ? row.firstElementChild.getBoundingClientRect().width + 12 : 1;
    var i = Math.min(dots.length - 1, Math.round(row.scrollLeft / w));
    dots.forEach(function (d, k) { d.classList.toggle('on', k === i); });
  }, { passive: true });
})();

// ===== Fluidité : barre de chargement en haut, et bandeau quand la page vient du téléphone (sans réseau) =====
(function () {
  var bar = document.createElement('div'); bar.id = 'cv-load'; bar.setAttribute('aria-hidden', 'true');
  document.body.appendChild(bar);
  var t = null;
  function start() { clearTimeout(t); t = setTimeout(function () { bar.className = 'go'; }, 120); }   // rien pour une page qui s'ouvre tout de suite
  function stop() { clearTimeout(t); bar.className = ''; }
  document.addEventListener('click', function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target.closest && e.target.closest('a[href]'); if (!a) return;
    if (a.target && a.target !== '_self') return;
    if (a.hasAttribute('download') || a.dataset.lb !== undefined) return;
    var u; try { u = new URL(a.href, location.href); } catch (x) { return; }
    if (u.origin !== location.origin) return;
    if (u.pathname === location.pathname && u.search === location.search && u.hash) return;   // simple ancre
    if (/\.(pdf|zip|dxf|ifc|csv|xlsx|jpg|png)$/i.test(u.pathname)) return;
    start();
  });
  document.addEventListener('submit', function (e) {
    var f = e.target; if (e.defaultPrevented || (f.target && f.target !== '_self')) return;
    if ((f.getAttribute('method') || 'get').toLowerCase() === 'get' && f.dataset.live !== undefined) return;
    start();
  });
  window.addEventListener('pageshow', stop);
  window.addEventListener('pagehide', function () { setTimeout(stop, 50); });

  var at = document.documentElement.getAttribute('data-cv-cached');
  if (at !== null) {
    var T = window.CV_T || {}, d = at ? new Date(at) : null;
    var b = document.createElement('div'); b.className = 'cv-cached';
    b.textContent = (T['Sans réseau : version gardée sur le téléphone'] || 'Sans réseau : version gardée sur le téléphone') +
      (d && !isNaN(d) ? ' · ' + d.toLocaleString(document.documentElement.lang || 'fr', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'}) : '');
    document.body.insertBefore(b, document.body.firstChild);
    window.addEventListener('online', function () { location.reload(); });
  }
})();

// ===== Finitions : filtres de la frise des étapes, chiffres qui défilent, cartes qui suivent le doigt =====
(function () {
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  // Frise des étapes : Toutes / À valider / En cours / Payées
  document.querySelectorAll('.tl-flt').forEach(function (nav) {
    var list = nav.nextElementSibling;
    nav.querySelectorAll('button').forEach(function (b) {
      b.addEventListener('click', function () {
        nav.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
        var f = b.dataset.f;
        list.querySelectorAll('.tl-st').forEach(function (r) {
          var st = r.dataset.st, show = !f || st === f || (f === 'paye' && st === 'versement');
          r.hidden = !show;
        });
        list.querySelectorAll('.fam-grp').forEach(function (g) { g.hidden = !g.querySelector('.tl-st:not([hidden])'); });
      });
    });
  });
  // Chiffres qui défilent jusqu'à leur valeur, une fois, quand ils arrivent à l'écran
  if (!reduce && 'IntersectionObserver' in window) {
    var els = document.querySelectorAll('.ag-big, .fp-answers a > b, .ag-sum-b, .by-sum b, .ag-tile b');
    var io = new IntersectionObserver(function (ents) {
      ents.forEach(function (e) {
        if (!e.isIntersecting) return; io.unobserve(e.target);
        var node = e.target.firstChild; if (!node || node.nodeType !== 3) return;
        var m = node.nodeValue.match(/^(\D*)(\d[\d\u202f\u00a0 ]*(?:[,.]\d+)?)(.*)$/); if (!m) return;
        var raw = m[2], dec = (raw.split(/[,.]/)[1] || '').length, sep = /[,]/.test(raw) ? ',' : '.';
        var target = parseFloat(raw.replace(/[\u202f\u00a0 ]/g, '').replace(',', '.')); if (!(target > 0)) return;
        var group = /[\u202f\u00a0 ]/.test(raw), t0 = null, D = 700;
        function fmt(v) {
          var s = v.toFixed(dec); if (sep === ',') s = s.replace('.', ',');
          if (group) s = s.replace(/\B(?=(\d{3})+(?!\d))/g, '\u202f');
          return m[1] + s + m[3];
        }
        function step(now) {
          if (t0 === null) t0 = now;
          var k = Math.min(1, (now - t0) / D), ease = 1 - Math.pow(1 - k, 3);
          node.nodeValue = fmt(target * ease);
          if (k < 1) requestAnimationFrame(step); else node.nodeValue = m[1] + m[2] + m[3];
        }
        requestAnimationFrame(step);
      });
    }, { threshold: 0.4 });
    els.forEach(function (el) { io.observe(el); });
  }
  // Demandes d'achat à décider : glisser à droite = accepter, à gauche = refuser (le formulaire s'ouvre, rien ne part seul)
  var todos = document.querySelectorAll('.buy.by-todo'), hintDone = false;
  todos.forEach(function (card) {
    var acc = card.querySelector('input[name=action][value=paid]') || card.querySelector('input[name=action][value=accept]'), ref = card.querySelector('input[name=action][value=refuse]');
    if (!acc && !ref) return;
    if (!hintDone && acc && ref && matchMedia('(pointer: coarse)').matches) {
      hintDone = true; var h = document.createElement('p'); h.className = 'by-swipe-hint';
      h.textContent = (window.CV_T && CV_T['Glissez une demande : à droite pour accepter, à gauche pour refuser']) || 'Glissez une demande : à droite pour accepter, à gauche pour refuser';
      card.parentNode.insertBefore(h, card);
    }
    var x0 = null, dx = 0, y0 = 0, horiz = null;
    card.addEventListener('pointerdown', function (e) {
      if (e.target.closest('input, textarea, select, button, a, label')) return;
      x0 = e.clientX; y0 = e.clientY; dx = 0; horiz = null; card.style.transition = 'none';
    });
    card.addEventListener('pointermove', function (e) {
      if (x0 === null) return;
      var mx = e.clientX - x0, my = e.clientY - y0;
      if (horiz === null && (Math.abs(mx) > 8 || Math.abs(my) > 8)) horiz = Math.abs(mx) > Math.abs(my);
      if (!horiz) return;
      dx = mx; card.style.transform = 'translateX(' + dx * 0.6 + 'px) rotate(' + dx * 0.012 + 'deg)';
      card.classList.toggle('sw-yes', dx > 70); card.classList.toggle('sw-no', dx < -70);
    });
    function end() {
      if (x0 === null) return; x0 = null;
      card.style.transition = 'transform .45s cubic-bezier(.2,1.6,.4,1)'; card.style.transform = '';
      var f = dx > 70 ? acc : dx < -70 ? ref : null;
      card.classList.remove('sw-yes', 'sw-no');
      if (f) {
        var form = f.form, btn = form.querySelector('button, [type=submit]');
        form.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'center' });
        form.classList.add('sw-focus'); setTimeout(function () { form.classList.remove('sw-focus'); }, 1600);
        var inp = form.querySelector('input:not([type=hidden]), textarea'); (inp || btn).focus({ preventScroll: true });
        if (navigator.vibrate) navigator.vibrate(12);
      }
    }
    card.addEventListener('pointerup', end); card.addEventListener('pointercancel', end);
  });
})();

// Carte : si la bibliothèque de carte n'a pas pu se charger (hors ligne, réseau coupé), le dire au lieu d'un cadre vide
window.addEventListener('load', function () {
  if (typeof window.L !== 'undefined') return;
  var t = (window.CV_T && CV_T['Carte indisponible sans connexion. Le reste de la page fonctionne.']) || 'Carte indisponible sans connexion. Le reste de la page fonctionne.';
  document.querySelectorAll('#map, [id$="-map"], [id^="map-"], .map-box, [data-map]').forEach(function (el) {
    if (el.children.length || el.closest('[hidden]')) return;
    el.classList.add('map-off'); el.textContent = t;
  });
});

// Formulaires à confirmer (ex. déclarer une étape incomplète) : une question claire avant d'envoyer
// v6 : la question s'ouvre dans un panneau Fondarox qui glisse du bas, au lieu de la fenêtre grise du téléphone.
window.cvAsk = function (msg, cb, okLabel) {
  function T(k) { return (window.CV_T && CV_T[k]) || k; }
  var d = document.createElement('dialog');
  d.className = 'ask';
  d.innerHTML = '<form method="dialog" class="ask-box"><span class="ask-grip" aria-hidden="true"></span><b class="ask-t"></b><p class="ask-m"></p>' +
    '<div class="ask-b"><button value="no" class="ask-no" type="submit"></button><button value="ok" class="ask-ok" type="submit"></button></div></form>';
  d.querySelector('.ask-t').textContent = T("Avant d'envoyer");
  d.querySelector('.ask-m').textContent = msg;
  d.querySelector('.ask-no').textContent = T('Annuler');
  d.querySelector('.ask-ok').textContent = okLabel || T('Continuer');
  document.body.appendChild(d);
  var answered = false;
  function done(ok) { if (answered) return; answered = true; d.classList.add('ask-out'); setTimeout(function () { try { d.close(); } catch (e) {} d.remove(); }, 200); cb(ok); }
  d.addEventListener('close', function () { done(d.returnValue === 'ok'); });
  d.addEventListener('click', function (e) { if (e.target === d) done(false); });
  if (typeof d.showModal === 'function') { d.showModal(); d.querySelector('.ask-ok').focus(); }
  else { d.remove(); cb(window.confirm(msg)); }
  try { if (navigator.vibrate) navigator.vibrate(10); } catch (e) {}
};
document.addEventListener('submit', function (e) {
  var f = e.target;
  if (f && f.dataset && f.dataset.confirm && !f.dataset.confirmed) {
    e.preventDefault(); e.stopImmediatePropagation();
    var sub = e.submitter;
    window.cvAsk(f.dataset.confirm, function (ok) {
      if (ok) { f.dataset.confirmed = '1'; if (f.requestSubmit) f.requestSubmit(sub && sub.form === f ? sub : undefined); else f.submit(); }
      else f.querySelectorAll('.hold-btn').forEach(function (b) { b.dispatchEvent(new Event('cv-hold-reset')); });
    });
  }
}, true);


/* ============================================================ Boutons animés
   - data-hold : maintenir 1 s pour valider (un anneau doré fait le tour ; lâcher avant annule)
   - formulaires POST : le bouton se resserre en cercle qui tourne pendant l'envoi (plus de double envoi)
   - tirer vers le bas pour actualiser, sur téléphone */
(function () {
  'use strict';
  var RM = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function T(k) { return (window.CV_T && CV_T[k]) || k; }
  function buzz(p) { try { if (navigator.vibrate) navigator.vibrate(p); } catch (e) {} }

  /* Maintenir pour valider */
  document.querySelectorAll('button[data-hold]').forEach(function (btn) {
    if (btn.dataset.holdReady) return; btn.dataset.holdReady = '1';
    var form = btn.form; if (!form) return;
    var label = btn.innerHTML, ms = +btn.dataset.hold || 1000, t = null, raf = 0, t0 = 0, done = false;
    btn.classList.add('hold-btn');
    btn.innerHTML = '<span class="hb-ring" aria-hidden="true"><svg viewBox="0 0 44 44"><circle cx="22" cy="22" r="19"/><circle class="hb-p" cx="22" cy="22" r="19"/></svg>' +
      '<svg class="hb-ok" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7"/></svg></span><span class="hb-l">' + label + '</span>';
    var lab = btn.querySelector('.hb-l'), hint = btn.dataset.holdHint || T('Maintenez pour déclarer');
    btn.setAttribute('aria-label', (btn.textContent || '').trim() + ' · ' + hint);
    function prog() { var k = Math.min(1, (performance.now() - t0) / ms); btn.style.setProperty('--k', k); if (k < 1) raf = requestAnimationFrame(prog); }
    function start(e) {
      if (done || btn.disabled) return; e.preventDefault();
      t0 = performance.now(); btn.classList.add('holding'); lab.textContent = T('Encore un instant…'); buzz(8);
      raf = requestAnimationFrame(prog);
      t = setTimeout(function () {
        done = true; btn.classList.remove('holding'); btn.classList.add('held'); btn.style.setProperty('--k', 1);
        lab.textContent = btn.dataset.holdDone || T('Déclarée'); buzz([14, 60, 20]);
        setTimeout(function () { if (form.requestSubmit) form.requestSubmit(); else form.submit(); }, 520);
      }, ms);
    }
    function stop() { if (done) return; clearTimeout(t); cancelAnimationFrame(raf); btn.classList.remove('holding'); btn.style.setProperty('--k', 0); lab.innerHTML = label; }
    btn.addEventListener('cv-hold-reset', function () { done = false; btn.classList.remove('held', 'holding'); btn.style.setProperty('--k', 0); lab.innerHTML = label; });
    btn.addEventListener('pointerdown', start);
    ['pointerup', 'pointerleave', 'pointercancel'].forEach(function (ev) { btn.addEventListener(ev, stop); });
    btn.addEventListener('click', function (e) { if (!done) { e.preventDefault(); if (!btn.classList.contains('holding')) { btn.classList.add('hb-nudge'); lab.textContent = hint; setTimeout(function () { btn.classList.remove('hb-nudge'); lab.innerHTML = label; }, 1400); } } });
    btn.addEventListener('keydown', function (e) { if ((e.key === 'Enter' || e.key === ' ') && !e.repeat) start(e); });
    btn.addEventListener('keyup', function (e) { if (e.key === 'Enter' || e.key === ' ') stop(); });
  });

  /* Le bouton qui se transforme pendant l'envoi */
  document.addEventListener('submit', function (e) {
    var f = e.target; if (!f || (f.method || '').toLowerCase() !== 'post' || f.dataset.noMorph !== undefined || e.defaultPrevented) return;
    var b = e.submitter || f.querySelector('button[type=submit],button:not([type])');
    if (!b || b.classList.contains('sr-pay') || b.classList.contains('hold-btn') || b.classList.contains('morphing') || f.target === '_blank') return;
    if (!b.classList.contains('btn') || b.closest('.sheet,dialog,.dz-sheet')) return;
    var w = b.offsetWidth, h = b.offsetHeight;
    b.style.width = w + 'px'; b.classList.add('morphing');
    if (!RM) requestAnimationFrame(function () { b.style.width = h + 'px'; });
    b.dataset.label = b.innerHTML; b.innerHTML = '<span class="mb-spin" aria-hidden="true"></span><span class="sr-only">' + T('Envoi…') + '</span>';
    setTimeout(function () { b.disabled = true; }, 0);
    setTimeout(function () {         // si la page ne change pas (fichier, erreur réseau), on rend le bouton
      if (!document.body.contains(b)) return; b.disabled = false; b.classList.remove('morphing'); b.style.width = ''; b.innerHTML = b.dataset.label;
    }, 12000);
  }, false);
  window.addEventListener('pageshow', function (e) { if (e.persisted) document.querySelectorAll('.morphing').forEach(function (b) { b.disabled = false; b.classList.remove('morphing'); b.style.width = ''; if (b.dataset.label) b.innerHTML = b.dataset.label; }); });

  /* Tirer vers le bas pour actualiser (téléphone, en haut de page) */
  if (!('ontouchstart' in window) || document.body.classList.contains('no-ptr')) return;
  var y0 = null, dy = 0, ptr = document.createElement('div'); ptr.className = 'ptr'; ptr.setAttribute('aria-hidden', 'true');
  ptr.innerHTML = '<span class="ptr-brick"><i></i><i></i><i></i></span>'; document.body.appendChild(ptr);
  document.addEventListener('touchstart', function (e) {
    if (window.scrollY > 0 || e.touches.length > 1 || e.target.closest('input,textarea,select,canvas,.lb,.dz-deck,.tl5-stage,[data-m3d],dialog')) { y0 = null; return; }
    y0 = e.touches[0].clientY; dy = 0;
  }, { passive: true });
  document.addEventListener('touchmove', function (e) {
    if (y0 === null) return; dy = Math.max(0, e.touches[0].clientY - y0);
    if (dy > 6 && window.scrollY <= 0) { var k = Math.min(1, dy / 110); ptr.style.setProperty('--k', k); ptr.classList.add('on'); ptr.classList.toggle('ready', k >= 1); }
  }, { passive: true });
  document.addEventListener('touchend', function () {
    if (y0 === null) return; y0 = null;
    if (ptr.classList.contains('ready')) { ptr.classList.add('go'); buzz(10); setTimeout(function () { location.reload(); }, 380); }
    else { ptr.classList.remove('on', 'ready'); ptr.style.setProperty('--k', 0); }
  }, { passive: true });
})();

/* v6 : les pourcentages défilent jusqu'à leur valeur à l'ouverture (sans animation si « mouvement réduit ») */
(function () {
  if (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var els = Array.prototype.slice.call(document.querySelectorAll('[data-count]')).filter(function (e) {
    var v = parseInt(e.dataset.count, 10); return !isNaN(v) && v > 0 && v <= 1000 && e.firstChild && e.firstChild.nodeType === 3 && e.firstChild.nodeValue.trim() === String(v);
  });
  if (!els.length) return;
  els.forEach(function (e) {
    var v = parseInt(e.dataset.count, 10), t0 = null, node = e.firstChild;
    node.nodeValue = '0';
    function step(t) {
      if (t0 === null) t0 = t;
      var k = Math.min(1, (t - t0) / 900), ease = 1 - Math.pow(1 - k, 3);
      node.nodeValue = String(Math.round(v * ease));
      if (k < 1) requestAnimationFrame(step);
    }
    setTimeout(function () { requestAnimationFrame(step); }, 150);
  });
})();

/* v7 : un lien vers une partie repliée (« 2 contrôles à faire → ») ouvre le pli avant d'y aller */
(function () {
  function openFor(hash) {
    if (!hash || hash.length < 2) return;
    var el; try { el = document.querySelector(hash); } catch (e) { return; }
    for (var d = el && el.closest('details'); d; d = d.parentElement && d.parentElement.closest('details')) d.open = true;
  }
  document.addEventListener('click', function (e) {
    var a = e.target.closest('a[href^="#"]');
    if (!a) return;
    if (a.dataset.open) { var d = document.getElementById(a.dataset.open); if (d) d.open = true; }
    openFor(a.getAttribute('href'));
  });
  openFor(location.hash);
})();
