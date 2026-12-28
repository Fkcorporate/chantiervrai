/* Maison 3D de Fondarox : une maquette dessinée au canevas, sans bibliothèque, qui se construit étape par étape.
   Chaque partie (fondations, murs d'un niveau, dalle, toit, menuiseries…) prend trois états :
   - validée sur photos : matière réelle ;  - en cours : dorée, qui respire ;  - à venir : simple trait.
   Usage : <div data-m3d='{json}'>… le modèle vient de maison3d.py (ou du formulaire de création pour l'esquisse). */
(function () {
  'use strict';
  var RM = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ------------------------------------------------------------ Couleurs */
  var MAT = {
    grass: [46, 92, 66], earth: [150, 112, 76], trench: [70, 52, 38], concrete: [186, 182, 172], footing: [160, 156, 148],
    block: [206, 198, 182], render: [236, 230, 216], paint: [244, 236, 222], band: [201, 164, 106],
    tole: [120, 132, 134], tuile: [168, 74, 46], terrace: [208, 202, 190], glass: [120, 162, 178], frame: [40, 44, 42],
    void: [34, 30, 26], paving: [214, 206, 190], water: [72, 170, 196], coping: [232, 226, 214], fence: [222, 214, 198],
    room: [250, 246, 238]
  };
  var GOLD = [201, 164, 106];

  function shade(c, k) { return 'rgb(' + Math.round(c[0] * k) + ',' + Math.round(c[1] * k) + ',' + Math.round(c[2] * k) + ')'; }
  function rgba(c, a) { return 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + a + ')'; }

  /* ------------------------------------------------------------ Agencement indicatif des pièces */
  function rooms(m, f) {
    var w = m.w, d = m.d, n = m.floors, out = [];
    function strip(z0, z1, list) {           // découpe une bande de profondeur en pièces selon leurs poids
      var tot = list.reduce(function (a, r) { return a + r[1]; }, 0), x = 0;
      list.forEach(function (r) { var ww = w * r[1] / tot; out.push({ n: r[0], x0: x, x1: x + ww, z0: z0, z1: z1 }); x += ww; });
    }
    var front = d * 0.56;
    if (m.type !== 'maison') {
      strip(0, d, [[T.apA, 1], [T.stairs, 0.38], [T.apB, 1]]);
      return out;
    }
    var beds = Math.max(2, Math.min(6, Math.round(m.surface / 40)));
    if (n === 1) {
      strip(0, front, [[T.living, 1.6], [T.kitchen, 0.9]]);
      var back = [[T.master, 1.2]];
      for (var i = 2; i <= beds - 1; i++) back.push([T.bed + ' ' + i, 1]);
      back.push([T.bath, 0.6]);
      strip(front, d, back);
    } else if (f === 0) {
      strip(0, front, [[T.living, 1.7], [T.kitchen, 0.9]]);
      strip(front, d, [[T.guest, 1], [T.bath, 0.55], [T.stairs, 0.5], [T.store, 0.5]]);
    } else {
      var up = Math.max(2, Math.round((beds - 1) / (n - 1)));
      var fr = [[T.master, 1.3], [T.bath, 0.55]], bk = [[T.stairs, 0.5]];
      for (var j = 2; j <= up; j++) (j % 2 ? fr : bk).push([T.bed + ' ' + (j + (f - 1) * up), 1]);
      bk.push([T.bath, 0.55]);
      strip(0, front, fr); strip(front, d, bk);
    }
    return out;
  }

  /* ------------------------------------------------------------ Construction des faces */
  function Scene(m, state, opt) {
    var P = [];   // polygones : {p:[[x,y,z]…], c, st, ol}
    var w = m.w, d = m.d, fh = m.fh, F = m.floors, base = 0.6, slab = 0.22, t = 0.22;
    var ox = -w / 2, oz = -d / 2;          // la maison est centrée sur l'origine, façade côté +z
    var S = function (k) { return state[k] || null; };
    function poly(pts, c, st, extra) { var o = { p: pts, c: c, st: st || 'done' }; if (extra) for (var k in extra) o[k] = extra[k]; P.push(o); }
    function box(x0, y0, z0, x1, y1, z1, c, st, extra) {
      x0 += ox; x1 += ox; z0 += oz; z1 += oz;
      poly([[x0, y1, z0], [x1, y1, z0], [x1, y1, z1], [x0, y1, z1]], c, st, extra);           // dessus
      poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], c, st, extra);           // face +z
      poly([[x1, y0, z0], [x0, y0, z0], [x0, y1, z0], [x1, y1, z0]], c, st, extra);           // face -z
      poly([[x1, y0, z1], [x1, y0, z0], [x1, y1, z0], [x1, y1, z1]], c, st, extra);           // face +x
      poly([[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], c, st, extra);           // face -x
    }
    function flat(x0, z0, x1, z1, y, c, st, extra) { x0 += ox; x1 += ox; z0 += oz; z1 += oz; poly([[x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1]], c, st, extra); }
    var inside = opt.inside, cut = opt.floor == null ? F - 1 : opt.floor;

    // Parcelle
    var mx = 6, mzF = 9, mzB = 5;
    var site = S('site');
    flat(-mx, -mzB, w + mx, d + mzF, 0, MAT.grass, 'ground', { ground: 1 });
    if (site === 'done' || site === 'cur') flat(-0.8, -0.8, w + 0.8, d + 0.8, 0.005, MAT.earth, site, { ground: 1 });
    if (S('fouilles') && S('soub') !== 'done') {
      var fs = S('fouilles');
      [[0, 0, w, 0.7], [0, d - 0.7, w, d], [0, 0, 0.7, d], [w - 0.7, 0, w, d], [0, d / 2 - 0.35, w, d / 2 + 0.35]].forEach(function (r) {
        flat(r[0], r[1], r[2], r[3], 0.01, MAT.trench, fs, { ground: 1 });
      });
    }
    if (S('ext')) {
      var e = S('ext');
      flat(-1.6, -1.2, w + 1.6, d + 1.6, 0.012, MAT.paving, e, { ground: 1 });
      flat(w / 2 - 0.9, d + 1.6, w / 2 + 0.9, d + mzF, 0.012, MAT.paving, e, { ground: 1 });
    }
    if (m.pool && S('piscine')) {
      var pw = Math.min(8, w * 0.6), px = w + 1.6 - pw - 0.2, pz = d + 2.4, ps = S('piscine');
      flat(px - 0.4, pz - 0.4, px + pw + 0.4, pz + 3.8, 0.02, MAT.coping, ps, { ground: 1 });
      flat(px, pz, px + pw, pz + 3, 0.03, MAT.water, ps, { ground: 1 });
    }
    if (m.fence && S('cloture')) {
      var cs = S('cloture'), ch = 1.9, ct = 0.15, gate = 3.2;
      box(-mx, 0, -mzB, w + mx, ch, -mzB + ct, MAT.fence, cs);
      box(-mx, 0, -mzB, -mx + ct, ch, d + mzF, MAT.fence, cs);
      box(w + mx - ct, 0, -mzB, w + mx, ch, d + mzF, MAT.fence, cs);
      box(-mx, 0, d + mzF - ct, w / 2 - gate / 2, ch, d + mzF, MAT.fence, cs);
      box(w / 2 + gate / 2, 0, d + mzF - ct, w + mx, ch, d + mzF, MAT.fence, cs);
    }

    // Fondations (visibles tant que le soubassement ne les couvre pas)
    var fo = S('fond');
    if (fo && S('soub') !== 'done') {
      var nx = Math.max(2, Math.round(w / 4)), nz = Math.max(2, Math.round(d / 4));
      for (var i = 0; i <= nx; i++) for (var j = 0; j <= nz; j++) {
        var cx = w * i / nx, cz = d * j / nz;
        box(cx - 0.45, 0, cz - 0.45, cx + 0.45, 0.25, cz + 0.45, MAT.footing, fo);
      }
      box(0, 0, 0, w, 0.3, 0.3, MAT.footing, fo); box(0, 0, d - 0.3, w, 0.3, d, MAT.footing, fo);
      box(0, 0, 0, 0.3, 0.3, d, MAT.footing, fo); box(w - 0.3, 0, 0, w, 0.3, d, MAT.footing, fo);
    }
    var sb = S('soub');
    if (sb) box(0, 0, 0, w, base, d, MAT.block, sb, { soub: 1 });
    var d0 = S('dalle0');
    if (d0) box(-0.05, base, -0.05, w + 0.05, base + 0.08, d + 0.05, MAT.concrete, d0);

    // Niveaux : murs avec ouvertures, puis dalle du dessus
    var fin = S('peinture') === 'done' ? MAT.paint : (S('enduit') === 'done' ? MAT.render : MAT.block);
    var men = S('menext');
    for (var f = 0; f < F; f++) {
      if (inside && f > cut) break;
      var y0 = base + 0.08 + f * fh, y1 = y0 + fh - slab, ws = S('murs' + f);
      var wallTop = inside && f === cut ? y0 + 1.1 : y1;
      if (ws) {
        // façade avant et arrière découpées en trumeaux autour des fenêtres
        var nwin = Math.max(2, Math.round(w / 3.2)), seg = w / nwin, ww = Math.min(1.6, seg * 0.5), sill = 0.9, head = 2.25;
        [0, 1].forEach(function (side) {
          var z0 = side ? d - t : 0, z1 = side ? d : t;
          for (var k = 0; k < nwin; k++) {
            var a = k * seg, b = a + seg, c0 = a + (seg - ww) / 2, c1 = c0 + ww;
            box(a, y0, z0, c0, wallTop, z1, fin, ws, { wall: f });
            box(c1, y0, z0, b, wallTop, z1, fin, ws, { wall: f });
            if (!(inside && f === cut)) {
              box(c0, y0, z0, c1, y0 + sill, z1, fin, ws, { wall: f });
              box(c0, y0 + head, z0, c1, y1, z1, fin, ws, { wall: f });
              if (ws === 'done') {
                var zz = side ? d + 0.012 : -0.012, glass = men === 'done' ? MAT.glass : MAT.void, st = men === 'cur' ? 'cur' : 'done';
                if (f === 0 && side === 1 && k === Math.floor(nwin / 2)) {       // porte d'entrée
                  flat3(c0 + 0.1, y0, c1 - 0.1, y0 + head, zz, men === 'done' ? MAT.frame : MAT.void, st);
                } else flat3(c0, y0 + sill, c1, y0 + head, zz, glass, st, { glass: men === 'done' });
              }
            }
          }
        });
        box(0, y0, t, t, wallTop, d - t, fin, ws, { wall: f });
        box(w - t, y0, t, w, wallTop, d - t, fin, ws, { wall: f });
        if (S('peinture') === 'done' && !(inside && f === cut)) box(-0.02, y1 - 0.18, -0.02, w + 0.02, y1, 0.01, MAT.band, 'done');
      }
      if (inside && f === cut) {
        rooms(m, f).forEach(function (r) {
          flat(r.x0 + 0.06, r.z0 + 0.06, r.x1 - 0.06, r.z1 - 0.06, y0 + 0.02, MAT.room, 'done', { room: r.n });
          if (r.x1 < w - 0.1) box(r.x1 - 0.05, y0, r.z0, r.x1 + 0.05, y0 + 1.1, r.z1, MAT.render, 'done');
          if (r.z0 > 0.1) box(r.x0, y0, r.z0 - 0.05, r.x1, y0 + 1.1, r.z0 + 0.05, MAT.render, 'done');
        });
      }
      if (f < F - 1 && !(inside && f >= cut)) {
        var ds = S('dalle' + (f + 1));
        if (ds) box(-0.12, y1, -0.12, w + 0.12, y1 + slab, d + 0.12, MAT.concrete, ds);
      }
    }
    // Toiture
    var top = base + 0.08 + F * fh - slab + 0.04, rs = S('toit');
    if (rs && !inside) {
      if (m.roof === 'dalle') {
        box(-0.12, top, -0.12, w + 0.12, top + slab, d + 0.12, MAT.terrace, rs);
        box(-0.12, top + slab, -0.12, w + 0.12, top + slab + 0.7, 0.05, MAT.terrace, rs);
        box(-0.12, top + slab, d - 0.05, w + 0.12, top + slab + 0.7, d + 0.12, MAT.terrace, rs);
        box(-0.12, top + slab, 0.05, 0.05, top + slab + 0.7, d - 0.05, MAT.terrace, rs);
        box(w - 0.05, top + slab, 0.05, w + 0.12, top + slab + 0.7, d - 0.05, MAT.terrace, rs);
      } else {
        var c = m.roof === 'tuile' ? MAT.tuile : MAT.tole, o = 0.6, h = Math.min(2.4, d * 0.22), x0 = ox - o, x1 = ox + w + o, z0 = oz - o, z1 = oz + d + o, zm = oz + d / 2, yt = top + h;
        poly([[x0, top, z1], [x1, top, z1], [x1, yt, zm], [x0, yt, zm]], c, rs, { roof: 1 });
        poly([[x1, top, z0], [x0, top, z0], [x0, yt, zm], [x1, yt, zm]], c, rs, { roof: 1 });
        poly([[ox, top, oz + d], [ox, top, oz], [ox, yt, zm]], fin, rs);
        poly([[ox + w, top, oz], [ox + w, top, oz + d], [ox + w, yt, zm]], fin, rs);
      }
    }
    function flat3(x0, y0, x1, y1, z, c, st, extra) { x0 += ox; x1 += ox; z += oz; poly([[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]], c, st, extra); }
    return P;
  }

  /* ------------------------------------------------------------ État des parties à un instant donné */
  function partsState(m, upto) {
    // upto : nombre d'étapes validées à montrer (dans l'ordre de validation) ; null = aujourd'hui
    var steps = m.steps || [], done = {}, order = steps.filter(function (s) { return s.s === 'done'; });
    order.sort(function (a, b) { return (a.at || '') < (b.at || '') ? -1 : (a.at || '') > (b.at || '') ? 1 : 0; });
    if (upto != null) order.slice(0, upto).forEach(function (s) { done[s.id] = 1; });
    var st = {};
    steps.forEach(function (s) {
      var v = upto == null ? s.s : (done[s.id] ? 'done' : (upto === order.length && s.s === 'cur' ? 'cur' : 'todo'));
      s.k.forEach(function (k) {
        var cur = st[k];
        if (!cur) st[k] = v;
        else if (cur !== v) st[k] = (cur === 'todo' && v === 'todo') ? 'todo' : 'cur';
      });
    });
    if (!Object.keys(st).some(function (k) { return k.indexOf('murs') === 0; })) {
      // Plan aux noms libres : on montre la maison au prorata des étapes validées, dans l'ordre d'un chantier
      var seq = ['site', 'fouilles', 'fond', 'soub', 'dalle0'];
      for (var f = 0; f < m.floors; f++) { seq.push('murs' + f); if (f < m.floors - 1) seq.push('dalle' + (f + 1)); }
      seq = seq.concat(['toit', 'menext', 'enduit', 'peinture', 'ext']);
      if (m.pool) seq.push('piscine'); if (m.fence) seq.push('cloture');
      var n = steps.length || 1, dn = upto == null ? steps.filter(function (s) { return s.s === 'done'; }).length : upto;
      var cut = Math.round(seq.length * dn / n);
      seq.forEach(function (k, i) { st[k] = i < cut ? 'done' : (i === cut && dn < n ? 'cur' : 'todo'); });
    }
    if (m.esquisse) Object.keys(st).forEach(function (k) { st[k] = 'done'; });   // esquisse : la maison terminée, telle qu'elle pourrait être
    return st;
  }

  /* ------------------------------------------------------------ Rendu */
  function View(el, m) {
    var cv = el.querySelector('canvas'), ctx = cv.getContext('2d'), dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    var yaw = -0.62, pitch = 0.5, zoom = 1, auto = !RM && el.dataset.auto !== '0', t0 = performance.now(), idle = 0;
    var opt = { inside: false, floor: null }, upto = null, polys = [], dirty = true, raf = 0, visible = true;
    var dark = el.classList.contains('m3d-dark') || document.body.classList.contains('night');
    var span = Math.max(m.w + 12, m.d + 14, (m.floors * m.fh + 3) * 1.6);

    function build() { polys = Scene(m, partsState(m, upto), opt); dirty = true; }
    function resize() {
      var r = cv.getBoundingClientRect(); if (!r.width) return;
      cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr); dirty = true;
    }
    function draw(now) {
      raf = 0;
      if (!visible) return;
      var pulse = 0.5 + 0.5 * Math.sin((now - t0) / 520);
      if (auto && now - idle > 2500) { yaw += 0.0026; dirty = true; }
      var W = cv.width, H = cv.height;
      ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, W, H);
      var cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
      var vx3 = sy * cp, vy3 = sp, vz3 = cy * cp;
      var R = span * (opt.inside ? 0.86 : 1.08) / zoom, foc = Math.min(W * 1.05, H * 1.4), lift = (m.floors * m.fh) * 0.35;
      function pr(v) {
        var x = v[0], y = v[1] - lift, z = v[2];
        var x1 = x * cy - z * sy, z1 = x * sy + z * cy;            // lacet
        var y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp;           // tangage
        var dz = R - z2; return [W / 2 + foc * x1 / dz, H * 0.56 - foc * y2 / dz, dz];
      }
      var L = [-0.52, 0.74, 0.43];
      var list = [];
      for (var i = 0; i < polys.length; i++) {
        var q = polys[i], pts = q.p, sp2 = [], dsum = 0;
        for (var j = 0; j < pts.length; j++) { var s = pr(pts[j]); sp2.push(s); dsum += s[2]; }
        // normale (pour la lumière et pour cacher l'arrière des faces)
        var a = pts[0], b = pts[1], c = pts[2];
        var ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2], vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
        var nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx, nl = Math.hypot(nx, ny, nz) || 1;
        nx /= nl; ny /= nl; nz /= nl;
        if (nx * vx3 + ny * vy3 + nz * vz3 < 0) { nx = -nx; ny = -ny; nz = -nz; }      // normale tournée vers la caméra
        var area = 0;
        var lit = 0.56 + 0.44 * Math.max(0, nx * L[0] + ny * L[1] + nz * L[2]);
        list.push({ q: q, s: sp2, z: dsum / sp2.length, lit: lit, g: q.ground ? 1 : 0, area: area, i: i });
      }
      list.sort(function (A, B) { return (B.g - A.g) || (A.g ? A.i - B.i : B.z - A.z); });   // le sol dans l'ordre de pose, le reste du plus loin au plus proche
      var labels = [], shadowed = false;
      for (i = 0; i < list.length; i++) {
        var it = list[i], q2 = it.q, st = q2.st, pts2 = it.s;
        if (!shadowed && !q2.ground) {           // ombre douce sous la maison
          shadowed = true;
          var sh = [[-m.w / 2 - 0.4, 0, -m.d / 2 - 0.4], [m.w / 2 + 1.4, 0, -m.d / 2 - 0.4], [m.w / 2 + 1.4, 0, m.d / 2 + 1.2], [-m.w / 2 - 0.4, 0, m.d / 2 + 1.2]].map(pr);
          ctx.save(); ctx.filter = 'blur(' + Math.round(10 * dpr) + 'px)'; ctx.beginPath(); ctx.moveTo(sh[0][0], sh[0][1]);
          for (var e2 = 1; e2 < 4; e2++) ctx.lineTo(sh[e2][0], sh[e2][1]);
          ctx.closePath(); ctx.fillStyle = 'rgba(0,0,0,0.28)'; ctx.fill(); ctx.restore();
        }
        ctx.beginPath(); ctx.moveTo(pts2[0][0], pts2[0][1]);
        for (j = 1; j < pts2.length; j++) ctx.lineTo(pts2[j][0], pts2[j][1]);
        ctx.closePath();
        if (st === 'ground' || st === 'done') {
          var k = it.lit * (q2.ground ? (dark ? 0.82 : 1) : 1);
          ctx.fillStyle = shade(q2.c, k); ctx.fill();
          if (q2.glass) {
            var gg = ctx.createLinearGradient(pts2[0][0], pts2[0][1], pts2[2][0], pts2[2][1]);
            gg.addColorStop(0, 'rgba(255,255,255,0.32)'); gg.addColorStop(0.5, 'rgba(255,255,255,0.04)'); gg.addColorStop(1, 'rgba(255,255,255,0.18)');
            ctx.fillStyle = gg; ctx.fill(); ctx.strokeStyle = 'rgba(250,246,238,0.95)'; ctx.lineWidth = 1.6 * dpr; ctx.stroke();
          }
          if (q2.roof) {                          // ondes des tôles ou rangs de tuiles
            ctx.save(); ctx.clip(); ctx.strokeStyle = 'rgba(0,0,0,0.13)'; ctx.lineWidth = 1 * dpr;
            var a0 = pts2[0], a1 = pts2[1], b0 = pts2[3], b1 = pts2[2], nn = 28;
            for (var r2 = 1; r2 < nn; r2++) { var f2 = r2 / nn; ctx.beginPath();
              ctx.moveTo(a0[0] + (a1[0] - a0[0]) * f2, a0[1] + (a1[1] - a0[1]) * f2); ctx.lineTo(b0[0] + (b1[0] - b0[0]) * f2, b0[1] + (b1[1] - b0[1]) * f2); ctx.stroke(); }
            ctx.restore();
          }
          if (!q2.ground) { ctx.strokeStyle = shade(q2.c, k * 0.82); ctx.lineWidth = 0.6 * dpr; ctx.stroke(); }
          if (q2.room) labels.push([q2.room, pts2]);
        } else if (st === 'cur') {
          ctx.fillStyle = rgba(GOLD, 0.30 + 0.28 * pulse); ctx.fill();
          ctx.strokeStyle = rgba(GOLD, 0.75 + 0.25 * pulse); ctx.lineWidth = 1.1 * dpr; ctx.stroke();
        } else if (st === 'plan') {
          ctx.fillStyle = dark ? 'rgba(233,214,178,0.10)' : rgba(q2.c, 0.55 * it.lit); ctx.fill();
          ctx.strokeStyle = dark ? 'rgba(233,214,178,0.55)' : 'rgba(17,26,21,0.35)'; ctx.lineWidth = 0.8 * dpr; ctx.stroke();
        } else {
          ctx.setLineDash([3 * dpr, 3 * dpr]);
          ctx.strokeStyle = dark ? 'rgba(233,214,178,0.28)' : 'rgba(17,26,21,0.22)'; ctx.lineWidth = 0.7 * dpr; ctx.stroke();
          ctx.setLineDash([]);
        }
      }
      if (labels.length) {
        ctx.font = '600 ' + Math.round(10.5 * dpr) + 'px Inter, system-ui, sans-serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        var boxes = [];
        function ar(P) { var a = 0; for (var i = 0; i < P.length; i++) { var p = P[i], q = P[(i + 1) % P.length]; a += p[0] * q[1] - q[0] * p[1]; } return Math.abs(a); }
        labels.sort(function (A, B) { return ar(B[1]) - ar(A[1]); });   // les grandes pièces d'abord
        labels.forEach(function (lb) {
          var cx = 0, cyy = 0; lb[1].forEach(function (p) { cx += p[0]; cyy += p[1]; }); cx /= lb[1].length; cyy /= lb[1].length;
          var tw = ctx.measureText(lb[0]).width + 10 * dpr, bx = [cx - tw / 2 - 2 * dpr, cyy - 11 * dpr, cx + tw / 2 + 2 * dpr, cyy + 11 * dpr];
          if (boxes.some(function (o) { return !(bx[2] < o[0] || bx[0] > o[2] || bx[3] < o[1] || bx[1] > o[3]); })) return;   // pas d'étiquettes qui se chevauchent
          boxes.push(bx);
          ctx.fillStyle = 'rgba(11,34,25,0.78)'; roundRect(cx - tw / 2, cyy - 9 * dpr, tw, 18 * dpr, 9 * dpr); ctx.fill();
          ctx.fillStyle = '#F3E6C8'; ctx.fillText(lb[0], cx, cyy + 0.5);
        });
      }
      dirty = false;
      if ((auto && now - idle > 2500) || hasCur) loop();
    }
    function roundRect(x, y, w2, h, r) { ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w2, y, x + w2, y + h, r); ctx.arcTo(x + w2, y + h, x, y + h, r); ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w2, y, r); ctx.closePath(); }
    var hasCur = false;
    function loop() { if (!raf) raf = requestAnimationFrame(draw); }
    function refresh() { build(); hasCur = !RM && polys.some(function (p) { return p.st === 'cur'; }); loop(); }

    // Manipulation au doigt et à la souris
    var drag = null, pinch = null;
    cv.addEventListener('pointerdown', function (e) { drag = { x: e.clientX, y: e.clientY, yaw: yaw, pitch: pitch }; cv.setPointerCapture(e.pointerId); idle = performance.now() + 4000; auto = false; });
    cv.addEventListener('pointermove', function (e) {
      if (!drag) return;
      yaw = drag.yaw + (e.clientX - drag.x) * 0.009;
      pitch = Math.max(0.12, Math.min(1.25, drag.pitch + (e.clientY - drag.y) * 0.005));
      loop();
    });
    cv.addEventListener('pointerup', function () { drag = null; });
    cv.addEventListener('wheel', function (e) { if (!el.classList.contains('m3d-full')) return; e.preventDefault(); zoom = Math.max(0.7, Math.min(2.6, zoom * (e.deltaY < 0 ? 1.08 : 0.92))); loop(); }, { passive: false });
    cv.addEventListener('touchmove', function (e) {
      if (e.touches.length !== 2) return; e.preventDefault();
      var dd = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
      if (pinch) zoom = Math.max(0.7, Math.min(2.6, zoom * dd / pinch)); pinch = dd; drag = null; loop();
    }, { passive: false });
    cv.addEventListener('touchend', function () { pinch = null; });
    cv.addEventListener('dblclick', function () { yaw = -0.62; pitch = 0.5; zoom = 1; loop(); });

    if ('IntersectionObserver' in window) new IntersectionObserver(function (en) { visible = en[0].isIntersecting; if (visible) loop(); }).observe(cv);
    window.addEventListener('resize', function () { resize(); loop(); });
    resize(); refresh();

    return {
      setUpto: function (n) { upto = n; refresh(); },
      setInside: function (on, f) { opt.inside = on; opt.floor = f; refresh(); },
      setModel: function (nm) { m = nm; span = Math.max(m.w + 12, m.d + 14, (m.floors * m.fh + 3) * 1.6); refresh(); },
      redraw: function () { resize(); loop(); }
    };
  }

  /* ------------------------------------------------------------ Habillage : curseur, légende, vue intérieure */
  var T = {};
  function fmtDate(iso) {
    if (!iso) return '';
    try { return new Date(iso.length <= 10 ? iso + 'T00:00:00' : iso).toLocaleDateString(document.documentElement.lang || 'fr', { day: 'numeric', month: 'long', year: 'numeric' }); } catch (e) { return ''; }
  }
  function mount(el) {
    var m; try { m = JSON.parse(el.dataset.m3d); } catch (e) { return; }
    var v = View(el, m);
    el._m3d = v;
    var order = (m.steps || []).filter(function (s) { return s.s === 'done'; }).sort(function (a, b) { return (a.at || '') < (b.at || '') ? -1 : 1; });
    var range = el.querySelector('.m3d-range'), cap = el.querySelector('.m3d-when');
    if (range) {
      range.max = order.length; range.value = order.length;
      if (!order.length) range.closest('.m3d-time').hidden = true;
      range.addEventListener('input', function () {
        var n = +range.value;
        v.setUpto(n === order.length ? null : n);
        if (cap) cap.textContent = n === order.length ? T.today : (n === 0 ? T.start : T.after.replace('__S__', order[n - 1].n) + (order[n - 1].at ? ' · ' + fmtDate(order[n - 1].at) : ''));
        range.style.setProperty('--v', (order.length ? 100 * n / order.length : 100) + '%');
      });
      range.style.setProperty('--v', '100%');
    }
    var seg = el.querySelector('.m3d-view');
    if (seg) seg.addEventListener('click', function (e) {
      var b = e.target.closest('button'); if (!b) return;
      seg.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      var f = b.dataset.floor;
      v.setInside(f !== undefined && f !== '', f === undefined || f === '' ? null : +f);
      el.classList.toggle('m3d-in', f !== undefined && f !== '');
    });
    var full = el.querySelector('.m3d-fs');
    if (full) full.addEventListener('click', function () {
      el.classList.toggle('m3d-full'); document.body.classList.toggle('m3d-lock', el.classList.contains('m3d-full'));
      full.setAttribute('aria-pressed', el.classList.contains('m3d-full') ? 'true' : 'false');
      setTimeout(v.redraw, 30);
    });
  }
  function esquisse(o) {
    // o : {type, levels, surface, roof, pool, fence} venant du formulaire de création
    var floors = Math.max(1, Math.min((+o.levels || 0) + 1, 8)), surface = +o.surface || 110 * floors;
    var area = Math.max(50, Math.min(surface / floors, 900)), w = Math.round(Math.sqrt(area * 1.35) * 2) / 2, d = Math.round(area / w * 2) / 2;
    var roof = o.roof || (floors >= 3 || o.type !== 'maison' ? 'dalle' : 'tole');
    return { type: o.type, floors: floors, w: w, d: d, fh: 3, roof: roof, surface: Math.round(surface), pool: !!o.pool, fence: !!o.fence, steps: [], esquisse: true };
  }
  function floorButtons(el, m) {
    var seg = el.querySelector('.m3d-view'); if (!seg) return;
    var cur = seg.querySelector('[aria-pressed=true]'), keep = cur ? cur.dataset.floor : '';
    seg.innerHTML = '<button type="button" aria-pressed="' + (keep === '' ? 'true' : 'false') + '" data-floor="">' + T.ext + '</button>';
    for (var f = 0; f < m.floors; f++) seg.innerHTML += '<button type="button" aria-pressed="' + (keep === String(f) ? 'true' : 'false') + '" data-floor="' + f + '">' + (f === 0 ? T.rdc : T.lvl.replace('__N__', f)) + '</button>';
  }
  window.Maison3D = { mount: mount, View: View, Scene: Scene, rooms: rooms, T: T, esquisse: esquisse, floorButtons: floorButtons };
  function boot() {
    var tt = document.querySelector('script.m3d-t'); if (tt) { try { var o = JSON.parse(tt.textContent); for (var k in o) T[k] = o[k]; } catch (e) {} }
    document.querySelectorAll('[data-m3d]').forEach(mount);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
