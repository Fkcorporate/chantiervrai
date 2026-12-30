/* Carte du terrain (onglet Vues) : chaque image datée, curseur avant / après, parcelle détourée.
   Sources : vues de drone et images 30 cm posées à leur place, fond Google (si configuré) et Esri,
   historique Esri (Wayback) chargé à la demande. Rien ne bloque si un service ne répond pas. */
(function () {
  var cfgEl = document.getElementById('satview-cfg'), el = document.getElementById('sat-map');
  if (!cfgEl || !el) return;
  if (!window.L) { el.classList.add('sat-off'); return; }
  var C = JSON.parse(cfgEl.textContent), T = C.t, root = el.closest('[data-satview]');
  var lang = document.documentElement.lang || 'fr';
  var fmt = function (iso) {
    if (!iso) return '';
    var d = new Date(iso.length === 10 ? iso + 'T12:00:00Z' : iso);
    return isNaN(d) ? iso : d.toLocaleDateString(lang, {day: 'numeric', month: 'short', year: 'numeric'});
  };
  var q = function (s) { return root.querySelector(s); };
  var selA = q('[data-sv-a]'), selB = q('[data-sv-b]'), bWrap = q('[data-sv-b-wrap]'), aLabel = q('[data-sv-a-label]');
  var dateA = q('[data-sv-date-a]'), dateB = q('[data-sv-date-b]'), divider = q('[data-sv-divider]');
  var range = q('[data-sv-range]'), cmpBtn = q('[data-sv-compare]'), note = q('[data-sv-note]');

  var map = L.map(el, {zoomControl: false, attributionControl: true, maxZoom: 22}).setView(C.site, 18);
  L.control.zoom({position: 'topright'}).addTo(map);
  map.createPane('svA').style.zIndex = 210;
  map.createPane('svB').style.zIndex = 220;
  var paneA = map.getPane('svA'), paneB = map.getPane('svB');

  /* --- Les sources --------------------------------------------------- */
  var sources = C.sources.slice();
  var esri = sources.filter(function (s) { return s.id === 'esri'; })[0];
  var google = sources.filter(function (s) { return s.id === 'google'; })[0];
  var mapbox = sources.filter(function (s) { return s.id === 'mapbox'; })[0];
  var base = mapbox || google || esri;           // fond posé sous les images de drone et 30 cm
  var name = function (s) {
    if (s.group === 'drone') return T.drone + ' · ' + fmt(s.date) + (/assembl/i.test(s.note) ? ' (' + T.assembled + ')' : '');
    if (s.group === 'thr') return T.thr + ' · ' + fmt(s.date);
    if (s.group === 'google') return T.google;
    if (s.group === 'mapbox') return T.mapbox || 'Mapbox';
    if (s.group === 'esri') return T.esri + (s.date ? ' · ' + fmt(s.date) : '');
    if (s.group === 'wayback') return T.esri_old + ' · ' + (s.date ? fmt(s.date) : s.release);
    return s.id;
  };
  var dateText = function (s) {
    if (s.date) return T.taken.replace('%(d)s', fmt(s.date)) + (s.group === 'drone' ? ' · ' + T.drone : s.group === 'thr' ? ' · 30 cm' : '');
    if (s.group === 'google') return T.nodate_google;
    if (s.group === 'esri') return s.lookup ? T.nodate : T.unknown;
    return '';
  };
  var tiles = function (s, pane) {
    var attr = s.group === 'google' ? (s.copyright || 'Google') : s.group === 'mapbox' ? '© Mapbox © Maxar' : 'Esri, Maxar, Earthstar Geographics';
    return L.tileLayer(s.url, {pane: pane, maxZoom: 22, maxNativeZoom: s.maxNative || 19, attribution: attr});
  };
  var build = function (s, pane) {           // une source -> calques Leaflet dans un volet
    if (s.kind === 'tiles') return [tiles(s, pane)];
    return [tiles(base, pane), L.imageOverlay(s.url, s.bounds, {pane: pane, interactive: false})];
  };
  var shown = {A: [], B: []}, cur = {A: null, B: null}, plan = false, planLayer = null;
  var show = function (side, s) {
    shown[side].forEach(function (l) { map.removeLayer(l); });
    shown[side] = [];
    cur[side] = s;
    if (s && !plan) { shown[side] = build(s, side === 'A' ? 'svA' : 'svB'); shown[side].forEach(function (l) { l.addTo(map); }); }
    labels();
    if (s && s.group === 'google') googleAttribution();
  };

  /* --- Listes déroulantes -------------------------------------------- */
  var order = function () {                   // la plus récente d'abord ; Google et Esri actuels avant l'historique
    var rank = function (s) { return s.date ? s.date : (s.group === 'wayback' ? '0000' : '9999-99'); };
    return sources.slice().sort(function (a, b) {
      if (a.kind === 'image' && b.kind !== 'image') return -1;
      if (b.kind === 'image' && a.kind !== 'image') return 1;
      if (a.group === 'wayback' && b.group !== 'wayback') return 1;
      if (b.group === 'wayback' && a.group !== 'wayback') return -1;
      return rank(b) < rank(a) ? -1 : rank(b) > rank(a) ? 1 : 0;
    });
  };
  var fill = function (sel, keep) {
    var list = order();
    sel.innerHTML = '';
    list.forEach(function (s) { var o = document.createElement('option'); o.value = s.id; o.textContent = name(s); sel.appendChild(o); });
    if (keep) sel.value = keep;
  };
  var byId = function (id) { return sources.filter(function (s) { return s.id === id; })[0]; };
  var refill = function () { fill(selA, cur.A && cur.A.id); fill(selB, cur.B && cur.B.id); };
  selA.addEventListener('change', function () { show('A', byId(selA.value)); clip(); });
  selB.addEventListener('change', function () { show('B', byId(selB.value)); clip(); });

  /* --- Étiquettes de date posées sur l'image -------------------------- */
  function labels() {
    var a = cur.A, b = cur.B;
    var short = function (s) { return s.date ? fmt(s.date) : (s.group === 'google' ? 'Google' : 'Esri'); };   // deux étiquettes côte à côte : la date seule
    dateA.textContent = plan ? T.plan : (a ? (comparing ? T.before + ' · ' + short(a) : dateText(a)) : '');
    dateA.hidden = !dateA.textContent;
    dateB.hidden = !comparing || plan;
    if (comparing && b) dateB.textContent = T.after + ' · ' + short(b);
  }

  /* --- Curseur avant / après ------------------------------------------ */
  var comparing = false, ratio = 0.5;
  function clip() {
    if (!comparing) { paneA.style.clip = paneB.style.clip = ''; return; }
    var size = map.getSize(), nw = map.containerPointToLayerPoint([0, 0]), se = map.containerPointToLayerPoint(size);
    var x = nw.x + size.x * ratio;
    paneA.style.clip = 'rect(' + [nw.y, x, se.y, nw.x].join('px,') + 'px)';
    paneB.style.clip = 'rect(' + [nw.y, se.x, se.y, x].join('px,') + 'px)';
    divider.style.left = (ratio * 100) + '%';
  }
  map.on('move zoom resize', clip);
  var setRatio = function (r) { ratio = Math.max(0.02, Math.min(0.98, r)); range.value = Math.round(ratio * 100); clip(); };
  range.addEventListener('input', function () { setRatio(range.value / 100); });
  divider.addEventListener('pointerdown', function (e) {
    e.preventDefault(); e.stopPropagation();
    map.dragging.disable();
    var box = el.getBoundingClientRect();
    var move = function (ev) { setRatio((ev.clientX - box.left) / box.width); };
    var up = function () { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); map.dragging.enable(); };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  });
  L.DomEvent.disableClickPropagation(divider);
  var older = function (s) {                   // l'image datée juste avant s (sinon la plus ancienne)
    var list = order().filter(function (x) { return x !== s; });
    var dated = list.filter(function (x) { return x.date && (!s.date || x.date < s.date); });
    dated.sort(function (a, b) { return a.date < b.date ? 1 : -1; });
    return dated[0] || list[list.length - 1];
  };
  var setCompare = function (on) {
    if (on && sources.length < 2) { note.textContent = T.need2; return; }
    comparing = on;
    cmpBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
    cmpBtn.classList.toggle('on', on);
    bWrap.hidden = range.hidden = divider.hidden = !on;
    root.classList.toggle('sv-comparing', on);
    aLabel.textContent = on ? T.before : T.image;
    if (on) {
      var after = cur.A;                       // l'image affichée devient « Après », la précédente « Avant »
      show('B', after); show('A', older(after));
      refill(); setRatio(0.5);
    } else {
      show('B', null); refill(); clip();
    }
    labels();
  };
  cmpBtn.addEventListener('click', function () { setCompare(!comparing); });

  /* --- Parcelle : contour net, le reste assombri ---------------------- */
  var ring = C.parcel.length >= 3 ? C.parcel : (function () {
    var pts = [], r = C.radius, lat = C.site[0], lng = C.site[1];
    for (var i = 0; i < 64; i++) {
      var a = i / 64 * 2 * Math.PI;
      pts.push([lat + r * Math.sin(a) / 111320, lng + r * Math.cos(a) / (111320 * Math.cos(lat * Math.PI / 180))]);
    }
    return pts;
  })();
  var world = [[-85, -180], [-85, 180], [85, 180], [85, -180]];
  L.polygon([world, ring], {stroke: false, fillColor: '#06140D', fillOpacity: 0.42, interactive: false}).addTo(map);
  var shape = C.parcel.length >= 3
    ? L.polygon(ring, {color: '#F2C14E', weight: 3, fill: false, interactive: false}).addTo(map)
    : L.polygon(ring, {color: '#FFFFFF', weight: 2, dashArray: '6 6', fill: false, interactive: false}).addTo(map);
  L.circleMarker(C.site, {radius: 6, color: '#fff', weight: 3, fillColor: '#0F6E45', fillOpacity: 1}).addTo(map);
  (C.photos || []).forEach(function (p) {
    L.circleMarker([p.lat, p.lng], {radius: 6, color: '#fff', weight: 2, fillColor: '#F08A4B', fillOpacity: 1}).addTo(map)
      .bindPopup('<img src="' + p.url + '" alt="" style="width:180px;border-radius:8px;display:block"><span style="font-size:12px">' + p.when + '</span>');
  });
  var fit = function () { map.fitBounds(shape.getBounds(), {padding: [36, 36], maxZoom: 20}); };
  fit();

  /* --- Départ : l'image la plus récente et la plus précise ------------ */
  var first = order()[0];
  fill(selA, first.id); fill(selB);
  show('A', first);

  /* --- Fond Photo / Plan, recentrer, plein écran ---------------------- */
  root.querySelectorAll('[data-base]').forEach(function (b) {
    b.addEventListener('click', function () {
      plan = b.dataset.base === 'plan';
      if (plan && comparing) setCompare(false);
      if (!planLayer) planLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 22, maxNativeZoom: 19, attribution: '© OpenStreetMap'});
      if (plan) planLayer.addTo(map); else map.removeLayer(planLayer);
      show('A', cur.A);
      cmpBtn.disabled = selA.disabled = plan;
      root.querySelectorAll('[data-base]').forEach(function (x) { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b); });
    });
  });
  var rc = root.querySelector('[data-recenter]'); if (rc) rc.addEventListener('click', fit);
  var fs = root.querySelector('[data-full]');
  if (fs) fs.addEventListener('click', function () {
    if (document.fullscreenElement) { document.exitFullscreen(); return; }
    if (root.requestFullscreen) root.requestFullscreen().catch(function () { root.classList.toggle('sat-big'); });
    else root.classList.toggle('sat-big');
    setTimeout(function () { map.invalidateSize(); clip(); }, 250);
  });
  document.addEventListener('fullscreenchange', function () { setTimeout(function () { map.invalidateSize(); clip(); }, 200); });

  /* --- Google : mention obligatoire (droits de l'image affichée) ------ */
  var gTimer = null;
  function googleAttribution() {
    if (!google) return;
    clearTimeout(gTimer);
    gTimer = setTimeout(function () {
      var b = map.getBounds();
      var u = 'https://tile.googleapis.com/tile/v1/viewport?session=' + google.session + '&key=' + google.key + '&zoom=' + map.getZoom()
        + '&north=' + b.getNorth() + '&south=' + b.getSouth() + '&east=' + b.getEast() + '&west=' + b.getWest();
      fetch(u).then(function (r) { return r.json(); }).then(function (j) {
        if (!j || !j.copyright) return;
        var txt = 'Google · ' + j.copyright;
        if (google.copyright !== txt) {
          if (google.copyright) map.attributionControl.removeAttribution(google.copyright);
          google.copyright = txt;
          map.attributionControl.addAttribution(txt);
        }
      }).catch(function () {});
    }, 400);
  }
  if (google) map.on('moveend', googleAttribution);

  /* --- Esri : date de prise de vue et anciennes images (Wayback) ------ */
  if (esri) {
    esri.lookup = true; labels();
    var point = {latitude: C.site[0], longitude: C.site[1]};
    var prev = note.textContent;
    note.textContent = T.loading_hist;
    import('https://cdn.jsdelivr.net/npm/@esri/wayback-core@1.1.0/+esm').then(function (W) {
      return W.getWaybackItemsWithLocalChanges(point, 18).then(function (items) {
        items = (items || []).slice(0, 14);
        return Promise.all(items.map(function (it) {
          return W.getMetadata(point, 18, it.releaseNum).then(function (m) { return [it, m]; }, function () { return [it, null]; });
        }));
      });
    }).then(function (rows) {
      var seen = {};
      rows.forEach(function (r, i) {
        var it = r[0], m = r[1];
        var d = m && m.date ? new Date(m.date).toISOString().slice(0, 10) : null;
        if (i === 0) { esri.date = d; esri.provider = m && m.provider; return; }   // la plus récente = le fond Esri actuel
        var k = d || it.releaseDateLabel;
        if (seen[k] || (d && d === esri.date)) return;
        seen[k] = 1;
        var u = it.itemURL.replace('{level}', '{z}').replace('{row}', '{y}').replace('{col}', '{x}');
        sources.push({id: 'wb' + it.releaseNum, kind: 'tiles', group: 'wayback', date: d, release: it.releaseDateLabel, url: u, maxNative: 19});
      });
      esri.lookup = false;
      var old = sources.filter(function (s) { return s.group === 'wayback'; });
      var years = old.map(function (s) { return (s.date || s.release || '').slice(0, 4); }).filter(Boolean).sort();
      note.textContent = old.length ? T.hist_n.replace('%(n)s', old.length).replace('%(y)s', years[0]) + ' ' + prev : prev;
      refill(); labels();
    }).catch(function () { esri.lookup = false; note.textContent = prev; labels(); });
  }
})();
