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
    room: [250, 246, 238], garage: [96, 100, 108], white: [243, 242, 238], anthra: [70, 74, 82], wood: [178, 128, 88]
  };
  var GOLD = [201, 164, 106];

  function hexc(h, fb) { var m = /^#([0-9a-f]{6})$/i.exec(h || ''); if (!m) return fb; var n = parseInt(m[1], 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
  function shade(c, k) { return 'rgb(' + Math.round(c[0] * k) + ',' + Math.round(c[1] * k) + ',' + Math.round(c[2] * k) + ')'; }
  function rgba(c, a) { return 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + a + ')'; }

  /* ------------------------------------------------------------ Emprise : la maison en ailes rectangulaires */
  function wings(m) {
    if (m.custom && m.custom.blocks && m.custom.blocks.length) {      // maquette sur mesure (atelier) : les volumes dessinés
      var bl = m.custom.blocks, big = 0;
      bl.forEach(function (b, i) { if ((b.f0 || 0) === 0 && b.w * b.d > bl[big].w * bl[big].d) big = i; });
      return bl.map(function (b, i) { return { x: b.x, z: b.z, w: b.w, d: b.d, f0: b.f0 || 0, nf: b.nf || 1, roof: b.roof, kind: b.kind, id: b.id, main: i === big ? 1 : 0, custom: 1 }; });
    }
    var W = m.w, D = m.d, sh = m.shape || 'rect';
    if (sh === 'L') { var dm = Math.max(4, D * 0.55); return [{ x: 0, z: D - dm, w: W, d: dm, main: 1 }, { x: 0, z: 0, w: Math.max(3.5, W * 0.42), d: D - dm }]; }
    if (sh === 'U') { var du = Math.max(4, D * 0.5), ww = Math.max(3.2, W * 0.3); return [{ x: 0, z: D - du, w: W, d: du, main: 1 }, { x: 0, z: 0, w: ww, d: D - du }, { x: W - ww, z: 0, w: ww, d: D - du }]; }
    return [{ x: 0, z: 0, w: W, d: D, main: 1 }];
  }

  /* ------------------------------------------------------------ Agencement des pièces */
  function roomList(m, f) {
    if (m.rooms && m.rooms[f] && m.rooms[f].length) {
      return m.rooms[f].map(function (r) { return [r.name, r.area || 12]; });
    }
    var n = m.floors;
    if (m.type !== 'maison') return [[T.apA, 1], [T.stairs, 0.38], [T.apB, 1]];
    var beds = m.beds ? Math.max(1, m.beds - 1) : Math.max(2, Math.min(6, Math.round(m.surface / 40)));
    var L = [];
    if (n === 1) {
      L = [[T.living, 1.6], [T.kitchen, 0.9], [T.master, 1.2]];
      for (var i = 2; i <= beds; i++) L.push([T.bed + ' ' + i, 1]);
      for (var b = 0; b < Math.max(1, Math.min(3, m.baths || 1)); b++) L.push([T.bath, 0.6]);
    } else if (f === 0) {
      L = [[T.living, 1.7], [T.kitchen, 0.9], [T.guest, 1], [T.bath, 0.55], [T.stairs, 0.5], [T.store, 0.5]];
    } else {
      var up = Math.max(2, Math.round(beds / (n - 1)));
      L = [[T.master, 1.3], [T.bath, 0.55]];
      for (var j = 2; j <= up; j++) L.push([T.bed + ' ' + (j + (f - 1) * up), 1]);
      L.push([T.stairs, 0.5]); L.push([T.bath, 0.55]);
    }
    return L;
  }
  function rooms(m, f) {
    var list = roomList(m, f), ws = wings(m).filter(function (g) { return !g.custom || (g.kind !== 'garage' && g.f0 <= f && f < g.f0 + g.nf); }), out = [];
    if (!ws.length) return [];
    var tot = list.reduce(function (a, r) { return a + r[1]; }, 0), area = ws.reduce(function (a, w) { return a + w.w * w.d; }, 0), k = 0;
    ws.forEach(function (wg, wi) {
      // pièces de cette aile, au prorata de sa surface
      var share = wi === ws.length - 1 ? Infinity : tot * wg.w * wg.d / area, got = [], acc = 0;
      while (k < list.length && (acc < share * 0.92 || !got.length)) { got.push(list[k]); acc += list[k][1]; k++; }
      if (!got.length) return;
      var strips = wg.d >= 6 && got.length >= 3 ? 2 : 1, half = acc / strips, rows = [[]], s2 = 0;
      got.forEach(function (r) { if (strips === 2 && rows.length === 1 && s2 >= half * 0.9) rows.push([]); rows[rows.length - 1].push(r); s2 += r[1]; });
      var zs = wg.z + wg.d, rowTot = rows.map(function (r) { return r.reduce(function (a, x) { return a + x[1]; }, 0); }), all = rowTot.reduce(function (a, b) { return a + b; }, 0);
      rows.forEach(function (row, ri) {
        var dd = wg.d * rowTot[ri] / all, z1 = zs, z0 = zs - dd, x = wg.x; zs = z0;
        row.forEach(function (r) { var w2 = wg.w * r[1] / rowTot[ri]; out.push({ n: r[0], x0: x, x1: x + w2, z0: z0, z1: z1 }); x += w2; });
      });
    });
    return out;
  }

  /* ------------------------------------------------------------ Construction des faces */
  function Scene(m, state, opt) {
    var P = [];   // polygones : {p:[[x,y,z]…], c, st, …}
    var W = m.w, D = m.d, fh = m.fh || 3, F = m.floors, base = 0.6, slab = 0.22, t = 0.22;
    var ox = -W / 2, oz = -D / 2;          // la maison est centrée sur l'origine, façade côté +z
    var S = function (k) { return state[k] || null; }, FR = state._frac || {}, PK = null;
    function poly(pts, c, st, extra) { var o = { p: pts, c: c, st: st || 'done' }; if (extra) for (var k in extra) o[k] = extra[k]; if (PK && !o.pk) o.pk = PK; P.push(o); }
    function box(x0, y0, z0, x1, y1, z1, c, st, extra) {
      x0 += ox; x1 += ox; z0 += oz; z1 += oz;
      poly([[x0, y1, z0], [x1, y1, z0], [x1, y1, z1], [x0, y1, z1]], c, st, extra);
      poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], c, st, extra);
      poly([[x1, y0, z0], [x0, y0, z0], [x0, y1, z0], [x1, y1, z0]], c, st, extra);
      poly([[x1, y0, z1], [x1, y0, z0], [x1, y1, z0], [x1, y1, z1]], c, st, extra);
      poly([[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], c, st, extra);
    }
    function flat(x0, z0, x1, z1, y, c, st, extra) { x0 += ox; x1 += ox; z0 += oz; z1 += oz; poly([[x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1]], c, st, extra); }
    function pane(ax, az, bx, bz, y0, y1, c, st, extra) {     // rectangle vertical du point a au point b
      poly([[ax + ox, y0, az + oz], [bx + ox, y0, bz + oz], [bx + ox, y1, bz + oz], [ax + ox, y1, az + oz]], c, st, extra);
    }
    var inside = opt.inside, cut = opt.floor == null ? F - 1 : opt.floor, WG = wings(m), shaped = WG.length > 1;

    // Parcelle
    var mx = 6, mzF = 9, mzB = 5, site = S('site');
    flat(-mx, -mzB, W + mx, D + mzF, 0, MAT.grass, 'ground', { ground: 1 });
    PK = 'site';
    if (site === 'done' || site === 'cur') WG.forEach(function (g) { flat(g.x - 0.8, g.z - 0.8, g.x + g.w + 0.8, g.z + g.d + 0.8, 0.005, MAT.earth, site, { ground: 1 }); });
    PK = 'fouilles';
    if (S('fouilles') && S('soub') !== 'done') {
      var fs = S('fouilles');
      WG.forEach(function (g) {
        [[0, 0, g.w, 0.7], [0, g.d - 0.7, g.w, g.d], [0, 0, 0.7, g.d], [g.w - 0.7, 0, g.w, g.d]].forEach(function (r) {
          flat(g.x + r[0], g.z + r[1], g.x + r[2], g.z + r[3], 0.01, MAT.trench, fs, { ground: 1 });
        });
      });
    }
    PK = 'ext';
    if (S('ext')) {
      var e = S('ext');
      flat(-1.6, -1.2, W + 1.6, D + 1.6, 0.012, MAT.paving, e, { ground: 1 });
      flat(W / 2 - 0.9, D + 1.6, W / 2 + 0.9, D + mzF, 0.012, MAT.paving, e, { ground: 1 });
    }
    PK = 'piscine';
    if (m.pool && S('piscine')) {
      var pw = Math.min(8, W * 0.6), px = W + 1.6 - pw - 0.2, pz = D + 2.4, ps = S('piscine');
      flat(px - 0.4, pz - 0.4, px + pw + 0.4, pz + 3.8, 0.02, MAT.coping, ps, { ground: 1 });
      flat(px, pz, px + pw, pz + 3, 0.03, MAT.water, ps, { ground: 1 });
    }
    PK = null;
    if (m.orient || m.source === 'carte') {        // flèche du nord, posée sur la parcelle
      var a = -(m.orient || 0) * Math.PI / 180, cx0 = -mx + 1.6, cz0 = D + mzF - 1.6, L2 = 1.1;
      var tip = [cx0 + Math.sin(a) * L2, cz0 - Math.cos(a) * L2], lft = [cx0 + Math.sin(a + 2.5) * 0.6, cz0 - Math.cos(a + 2.5) * 0.6], rgt = [cx0 + Math.sin(a - 2.5) * 0.6, cz0 - Math.cos(a - 2.5) * 0.6];
      poly([[tip[0] + ox, 0.04, tip[1] + oz], [lft[0] + ox, 0.04, lft[1] + oz], [cx0 + ox, 0.04, cz0 + oz], [rgt[0] + ox, 0.04, rgt[1] + oz]], GOLD, 'done', { ground: 1, north: [tip[0] + ox, tip[1] + oz] });
    }
    PK = 'cloture';
    if (m.fence && S('cloture')) {
      var cs = S('cloture'), ch = 1.9, ct = 0.15, gate = 3.2;
      box(-mx, 0, -mzB, W + mx, ch, -mzB + ct, MAT.fence, cs);
      box(-mx, 0, -mzB, -mx + ct, ch, D + mzF, MAT.fence, cs);
      box(W + mx - ct, 0, -mzB, W + mx, ch, D + mzF, MAT.fence, cs);
      box(-mx, 0, D + mzF - ct, W / 2 - gate / 2, ch, D + mzF, MAT.fence, cs);
      box(W / 2 + gate / 2, 0, D + mzF - ct, W + mx, ch, D + mzF, MAT.fence, cs);
    }

    var fo = S('fond'), sb = S('soub'), d0 = S('dalle0');
    var fin = S('peinture') === 'done' ? hexc(m.wc, m.style === 'moderne' ? MAT.white : MAT.paint) : (S('enduit') === 'done' ? MAT.render : MAT.block);   // couleur des murs lue sur la photo
    var men = S('menext'), MOD = m.style === 'moderne' && !m.custom, OPS = m.custom ? (m.custom.openings || []) : null;
    var ZN = MOD ? { cp: 0.55, cu0: 0.63, cu1: 0.93 } : null;     // villa moderne : garage sous auvent à gauche, mur rideau à droite
    function opens(sd, f, g) {      // ouvertures d'un côté : {c0, c1, sill, head, door, grid, entry}
      var o = [], head = Math.min(2.25, fh - slab - 0.45), full = fh - slab;
      if (OPS) {                    // maquette sur mesure : les ouvertures posées à la main, à leur place
        OPS.forEach(function (q) {
          if (q.b !== g.id || q.side !== sd.k || (q.f || 0) !== f) return;
          var wq = Math.max(0.4, Math.min(q.w || 1.2, sd.len - 0.2)), c0 = Math.max(0.05, Math.min((q.u || 0) - wq / 2, sd.len - wq - 0.05));
          var K = q.k || 'fen';
          o.push(K === 'porte' ? { c0: c0, c1: c0 + wq, sill: 0, head: Math.min(2.2, full - 0.3), door: 1 }
            : K === 'garage' ? { c0: c0, c1: c0 + wq, sill: 0, head: Math.min(2.4, full - 0.25), door: 1, garage: 1 }
            : K === 'baie' ? { c0: c0, c1: c0 + wq, sill: 0.05, head: Math.min(2.5, full - 0.15), grid: wq >= 2 ? 1 : 0 }
            : { c0: c0, c1: c0 + wq, sill: 0.9, head: head });
        });
        o.sort(function (a, b) { return a.c0 - b.c0; });
        for (var i = 1; i < o.length; i++) if (o[i].c0 < o[i - 1].c1 + 0.1) { o.splice(i, 1); i--; }   // ouvertures qui se chevauchent
        return o;
      }
      if (sd.blind || sd.len < 2.6) return o;
      if (MOD && sd.front && sd.len >= 8) {
        var L0 = sd.len, cp = L0 * ZN.cp, bw = Math.min(2.3, cp * 0.3);
        if (f === 0) { o.push({ c0: cp * 0.27 - bw / 2, c1: cp * 0.27 + bw / 2, sill: 0.1, head: head }); o.push({ c0: cp * 0.72 - bw / 2, c1: cp * 0.72 + bw / 2, sill: 0.1, head: head }); }
        else if (f === 1 || f === F - 1) o.push({ c0: L0 * 0.06, c1: cp - L0 * 0.04, sill: 0.08, head: Math.min(full - 0.2, 2.6), grid: 1 });
        else { o.push({ c0: cp * 0.27 - bw / 2, c1: cp * 0.27 + bw / 2, sill: 0.6, head: head }); o.push({ c0: cp * 0.72 - bw / 2, c1: cp * 0.72 + bw / 2, sill: 0.6, head: head }); }
        if (f <= 1) o.push({ c0: L0 * ZN.cu0, c1: L0 * ZN.cu1, sill: 0, head: full, grid: 1, entry: f === 0 });
        else o.push({ c0: L0 * (ZN.cu0 + 0.05), c1: L0 * (ZN.cu1 - 0.05), sill: 0.5, head: head, grid: 1 });
        return o;
      }
      var nwin = Math.max(1, Math.round(sd.len / 3.2)), sg = sd.len / nwin, wd = MOD ? Math.min(2.2, sg * 0.62) : Math.min(1.6, sg * 0.5);
      for (var k = 0; k < nwin; k++) {
        var c0 = k * sg + (sg - wd) / 2, door = sd.front && f === 0 && k === Math.floor(nwin / 2);
        o.push({ c0: c0, c1: c0 + wd, sill: door ? 0 : (MOD ? 0.55 : 0.9), head: head, door: door });
      }
      return o;
    }
    WG.forEach(function (g, gi) {
      var X = g.x, Z = g.z, w = g.w, d = g.d;
      PK = 'fond';
      if (fo && sb !== 'done' && !(g.f0 > 0)) {
        var nx = Math.max(1, Math.round(w / 4)), nz = Math.max(1, Math.round(d / 4));
        for (var i = 0; i <= nx; i++) for (var j = 0; j <= nz; j++) {
          var cx = X + w * i / nx, cz = Z + d * j / nz;
          box(cx - 0.45, 0, cz - 0.45, cx + 0.45, 0.25, cz + 0.45, MAT.footing, fo);
        }
        box(X, 0, Z, X + w, 0.3, Z + 0.3, MAT.footing, fo); box(X, 0, Z + d - 0.3, X + w, 0.3, Z + d, MAT.footing, fo);
        box(X, 0, Z, X + 0.3, 0.3, Z + d, MAT.footing, fo); box(X + w - 0.3, 0, Z, X + w, 0.3, Z + d, MAT.footing, fo);
      }
      var f0 = g.f0 || 0, f1 = g.nf != null ? Math.min(F, f0 + g.nf) : F, onGround = f0 === 0;
      PK = 'soub'; if (sb && onGround) box(X, 0, Z, X + w, base, Z + d, MAT.block, sb);
      PK = 'dalle0'; if (d0 && onGround) box(X - 0.05, base, Z - 0.05, X + w + 0.05, base + 0.08, Z + d + 0.05, MAT.concrete, d0);
      if (!onGround && inside && cut < f0) return;
      for (var f = f0; f < f1; f++) {
        if (inside && f > cut) break;
        var y0 = base + 0.08 + f * fh, y1 = y0 + fh - slab, ws = S('murs' + f), low = inside && f === cut, wallTop = low ? y0 + 1.1 : y1;
        PK = 'murs' + f;
        var fr = FR['murs' + f], partial = ws === 'cur' && fr != null && fr < 0.999 && !low;     // murs qui montent pendant l'étape
        if (partial) wallTop = y0 + Math.max(0.3, (y1 - y0) * fr);
        if (ws) {
          // les quatre côtés de l'aile ; côté qui touche une autre aile : mur plein, sans fenêtre
          var sides = [
            { k: 's', a: [X, Z + d], b: [X + w, Z + d], out: [0, 1], len: w, front: g.main },
            { k: 'n', a: [X + w, Z], b: [X, Z], out: [0, -1], len: w, blind: g.main && shaped && !g.custom, skip: !g.main && !g.custom },
            { k: 'e', a: [X + w, Z + d], b: [X + w, Z], out: [1, 0], len: d },
            { k: 'w', a: [X, Z], b: [X, Z + d], out: [-1, 0], len: d }];
          if (!g.custom && !g.main && g.x > 0.01 && g.x + g.w < W - 0.01) sides[2].blind = sides[3].blind = true;
          sides.forEach(function (sd) {
            if (sd.skip) return;
            var dx = (sd.b[0] - sd.a[0]) / sd.len, dz = (sd.b[1] - sd.a[1]) / sd.len, ops = opens(sd, f, g);
            var inx = -sd.out[0] * t, inz = -sd.out[1] * t;
            function seg(u0, u1, ya, yb) {      // morceau de mur épais entre u0 et u1 le long du côté
              if (u1 - u0 < 0.005 || yb - ya < 0.005) return;
              var ax = sd.a[0] + dx * u0, az = sd.a[1] + dz * u0, bx = sd.a[0] + dx * u1, bz = sd.a[1] + dz * u1;
              var x0 = Math.min(ax, bx, ax + inx, bx + inx), x1 = Math.max(ax, bx, ax + inx, bx + inx), z0 = Math.min(az, bz, az + inz, bz + inz), z1 = Math.max(az, bz, az + inz, bz + inz);
              box(x0, ya, z0, x1, yb, z1, fin, ws, { wall: f });
            }
            if (!ops.length || partial) { seg(0, sd.len, y0, wallTop); return; }
            var u = 0;
            ops.forEach(function (op) {
              seg(u, op.c0, y0, wallTop); u = op.c1;
              if (low) return;
              if (op.sill > 0) seg(op.c0, op.c1, y0, y0 + op.sill);
              seg(op.c0, op.c1, y0 + op.head, y1);
            });
            seg(u, sd.len, y0, wallTop);
            if (ws !== 'done' || low) return;
            var ex = sd.out[0] * 0.012, ez = sd.out[1] * 0.012, st2 = men === 'cur' ? 'cur' : 'done';
            function at(uu, k) { return [sd.a[0] + dx * uu + ex * k, sd.a[1] + dz * uu + ez * k]; }
            ops.forEach(function (op) {
              var A = at(op.c0, 1), B = at(op.c1, 1);
              if (op.door) { pane(A[0] + dx * 0.1, A[1] + dz * 0.1, B[0] - dx * 0.1, B[1] - dz * 0.1, y0, y0 + op.head, men === 'done' ? (op.garage ? MAT.garage : MAT.frame) : MAT.void, st2); return; }
              pane(A[0], A[1], B[0], B[1], y0 + op.sill, y0 + op.head, men === 'done' ? MAT.glass : MAT.void, st2, { glass: men === 'done' });
              if (!op.grid || men !== 'done') return;
              var n = Math.max(2, Math.round((op.c1 - op.c0) / 1.15));      // montants du mur rideau
              for (var q = 1; q < n; q++) { var uq = op.c0 + (op.c1 - op.c0) * q / n, M0 = at(uq - 0.04, 2.4), M1 = at(uq + 0.04, 2.4); pane(M0[0], M0[1], M1[0], M1[1], y0 + op.sill, y0 + op.head, MAT.frame, 'done'); }
              var T0 = at(op.c0, 2.4), T1 = at(op.c1, 2.4), ym = y0 + Math.min(op.head * 0.52, 2.4);
              pane(T0[0], T0[1], T1[0], T1[1], ym - 0.04, ym + 0.04, MAT.frame, 'done');
              if (op.entry) { var E0 = at((op.c0 + op.c1) / 2 - 0.55, 3.6), E1 = at((op.c0 + op.c1) / 2 + 0.55, 3.6); pane(E0[0], E0[1], E1[0], E1[1], y0, y0 + 2.35, MAT.frame, 'done'); }
            });
          });
          if (!MOD && S('peinture') === 'done' && !low && g.main) box(X - 0.02, y1 - 0.18, Z + d - 0.01, X + w + 0.02, y1, Z + d + 0.02, MAT.band, 'done');
        }
        if (f < f1 - 1 && !(inside && f >= cut)) {
          var ds = S('dalle' + (f + 1)); PK = 'dalle' + (f + 1);
          if (ds) box(X - 0.12, y1, Z - 0.12, X + w + 0.12, y1 + slab, Z + d + 0.12, MAT.concrete, ds);
        }
      }
      // Toiture de l'aile
      var top = base + 0.08 + f1 * fh - slab + 0.04, under = f1 < F, rk = under ? 'dalle' + f1 : 'toit', rs = S(rk); PK = rk;   // un volume sous un autre : sa toiture est la dalle de l'étage, en terrasse
      var roofT = under ? 'dalle' : (g.roof || m.roof);
      if (rs && !(inside && (!g.custom || cut < f1))) {
        if (roofT === 'dalle') {
          var TR = MOD && S('peinture') === 'done' ? MAT.white : MAT.terrace;
          box(X - 0.12, top, Z - 0.12, X + w + 0.12, top + slab, Z + d + 0.12, TR, rs);
          var pt = top + slab, ph = MOD ? 0.42 : 0.7;
          box(X - 0.12, pt, Z - 0.12, X + w + 0.12, pt + ph, Z + 0.05, TR, rs);
          box(X - 0.12, pt, Z + d - 0.05, X + w + 0.12, pt + ph, Z + d + 0.12, TR, rs);
          box(X - 0.12, pt, Z + 0.05, X + 0.05, pt + ph, Z + d - 0.05, TR, rs);
          box(X + w - 0.05, pt, Z + 0.05, X + w + 0.12, pt + ph, Z + d - 0.05, TR, rs);
        } else {
          var c = hexc(m.rc, roofT === 'tuile' ? MAT.tuile : MAT.tole), o = 0.6, alongX = w >= d || g.main;
          var x0 = X + ox - o, x1 = X + ox + w + o, z0 = Z + oz - o, z1 = Z + oz + d + o, h = Math.min(2.4, (alongX ? d : w) * 0.22), yt = top + h;
          if (alongX) {
            var zm = Z + oz + d / 2;
            poly([[x0, top, z1], [x1, top, z1], [x1, yt, zm], [x0, yt, zm]], c, rs, { roof: 1 });
            poly([[x1, top, z0], [x0, top, z0], [x0, yt, zm], [x1, yt, zm]], c, rs, { roof: 1 });
            poly([[X + ox, top, Z + oz + d], [X + ox, top, Z + oz], [X + ox, yt, zm]], fin, rs);
            poly([[X + ox + w, top, Z + oz], [X + ox + w, top, Z + oz + d], [X + ox + w, yt, zm]], fin, rs);
          } else {
            var xm = X + ox + w / 2;
            poly([[x1, top, z1], [x1, top, z0], [xm, yt, z0], [xm, yt, z1]], c, rs, { roof: 1 });
            poly([[x0, top, z0], [x0, top, z1], [xm, yt, z1], [xm, yt, z0]], c, rs, { roof: 1 });
            poly([[X + ox, top, Z + oz], [X + ox + w, top, Z + oz], [xm, yt, Z + oz]], fin, rs);
          }
        }
      }
    });
    // Villa moderne : auvent du garage, terrasse vitrée, cadres en saillie, bardage bois
    var mg = WG[0];
    if (MOD && !inside && mg.w >= 8) (function () {
      var X = mg.x, Z = mg.z, w = mg.w, d = mg.d, cp = w * ZN.cp, cu0 = w * ZN.cu0, cu1 = w * ZN.cu1, ZF = Z + d;
      var painted = S('peinture') === 'done', top = base + 0.08 + F * fh - slab + 0.04;
      var yC = F >= 2 ? base + 0.08 + fh - slab : top, kC = F >= 2 ? 'dalle1' : 'toit', sC = S(kC);
      PK = kC;
      if (sC) {
        box(X - 0.3, yC, ZF, X + cp, yC + 0.48, ZF + 4.4, painted ? MAT.white : MAT.concrete, sC);          // auvent épais
        [X + 0.1, X + cp - 0.62].forEach(function (px) { box(px, base, ZF + 3.8, px + 0.5, yC, ZF + 4.3, painted ? MAT.wood : MAT.concrete, sC); });
      }
      PK = 'menext';
      if (F >= 2 && sC === 'done' && (men === 'done' || men === 'cur')) {          // garde-corps vitré de la terrasse au-dessus du garage
        var gy0 = yC + 0.5, gy1 = gy0 + 1.0, gs = men === 'cur' ? 'cur' : 'done';
        pane(X - 0.25, ZF + 4.35, X + cp - 0.05, ZF + 4.35, gy0, gy1, MAT.glass, gs, { clear: 1 });
        pane(X - 0.25, ZF + 1.0, X - 0.25, ZF + 4.35, gy0, gy1, MAT.glass, gs, { clear: 1 });
        pane(X + cp - 0.05, ZF + 4.35, X + cp - 0.05, ZF + 1.0, gy0, gy1, MAT.glass, gs, { clear: 1 });
      }
      var kT = 'murs' + (F - 1), sT = S(kT);
      PK = kT;
      if (F >= 2 && sT === 'done') {                 // cadre sombre autour de l'étage, au-dessus du garage
        var dk = painted ? hexc(m.ac, MAT.anthra) : MAT.concrete, yb = base + 0.08 + (F - 1) * fh, yt = top + slab + 0.42;
        box(X - 0.3, yt - 0.6, ZF, X + cp, yt, ZF + 1.0, dk, 'done');
        box(X - 0.3, yb + 0.5, ZF, X + 0.05, yt - 0.6, ZF + 1.0, dk, 'done');
      }
      var kW = F >= 2 ? 'murs1' : 'murs0', sW = S(kW);
      PK = kW;
      if (sW === 'done') {                           // cadre blanc en saillie autour du mur rideau
        var yt2 = (F >= 2 ? base + 0.08 + 2 * fh - slab : top) + (F <= 2 ? slab + 0.42 : 0.3);
        var wc2 = painted ? MAT.white : MAT.concrete;
        box(X + cu0 - 0.4, base, ZF, X + cu0 - 0.08, yt2, ZF + 0.75, wc2, 'done');
        box(X + cu1 + 0.08, base, ZF, X + Math.min(w, cu1 + 0.4), yt2, ZF + 0.75, wc2, 'done');
        box(X + cu0 - 0.4, yt2 - 0.45, ZF, X + Math.min(w, cu1 + 0.4), yt2, ZF + 0.75, wc2, 'done');
      }
      PK = 'peinture';
      if (S('peinture')) box(X + cp + 0.15, base, ZF, X + cu0 - 0.55, yC, ZF + 0.07, MAT.wood, S('peinture'));   // bardage bois près de l'entrée
    })();
    PK = null;
    if (inside && cut >= 0) {                 // cut = -1 : vue « Fondations », rien au-dessus de la dalle basse
      var y0r = base + 0.08 + cut * fh;
      rooms(m, cut).forEach(function (r) {
        flat(r.x0 + 0.06, r.z0 + 0.06, r.x1 - 0.06, r.z1 - 0.06, y0r + 0.02, MAT.room, 'done', { room: r.n });
        box(r.x1 - 0.05, y0r, r.z0, r.x1 + 0.05, y0r + 1.1, r.z1, MAT.render, 'done');
        box(r.x0, y0r, r.z0 - 0.05, r.x1, y0r + 1.1, r.z0 + 0.05, MAT.render, 'done');
      });
    }
    return P;
  }

  /* ------------------------------------------------------------ État des parties à un instant donné */
  function partsState(m, upto) {
    // upto : nombre d'étapes validées à montrer (dans l'ordre de validation) ; null = aujourd'hui
    var steps = m.steps || [], done = {}, order = steps.filter(function (s) { return s.s === 'done'; });
    order.sort(function (a, b) { return (a.at || '') < (b.at || '') ? -1 : (a.at || '') > (b.at || '') ? 1 : 0; });
    if (upto != null) order.slice(0, upto).forEach(function (s) { done[s.id] = 1; });
    var st = {}, frac = {};
    steps.forEach(function (s) {
      var v = upto == null ? s.s : (done[s.id] ? 'done' : (upto === order.length && s.s === 'cur' ? 'cur' : 'todo'));
      // étape en cours : ses parties dans l'ordre, au prorata de son avancement (sous-étapes cochées)
      var n = s.k.length, nf = v === 'cur' ? Math.min(n, Math.max(0, (s.p || 0) / 100 * n)) : 0, full = Math.floor(nf);
      s.k.forEach(function (k, i) {
        var vi = v;
        if (v === 'cur' && n > 1) vi = i < full ? 'cur' : (i === full ? 'cur' : 'todo');
        if (v === 'cur' && i === full && nf - full > 0.02) frac[k] = nf - full;
        else if (v === 'cur' && i === full && n === 1 && s.p > 2 && s.p < 98) frac[k] = s.p / 100;
        var cur = st[k];
        if (!cur) st[k] = vi;
        else if (cur !== vi) st[k] = (cur === 'todo' && vi === 'todo') ? 'todo' : (cur === 'done' && vi === 'todo') || (cur === 'todo' && vi === 'done') ? 'cur' : 'cur';
      });
    });
    st._frac = frac;
    if (!Object.keys(st).some(function (k) { return k.indexOf('murs') === 0; })) {
      st._frac = {};
      // Plan aux noms libres : on montre la maison au prorata des étapes validées, dans l'ordre d'un chantier
      var seq = ['site', 'fouilles', 'fond', 'soub', 'dalle0'];
      for (var f = 0; f < m.floors; f++) { seq.push('murs' + f); if (f < m.floors - 1) seq.push('dalle' + (f + 1)); }
      seq = seq.concat(['toit', 'menext', 'enduit', 'peinture', 'ext']);
      if (m.pool) seq.push('piscine'); if (m.fence) seq.push('cloture');
      var n = steps.length || 1, dn = upto == null ? steps.filter(function (s) { return s.s === 'done'; }).length : upto;
      var cut = Math.round(seq.length * dn / n);
      seq.forEach(function (k, i) { st[k] = i < cut ? 'done' : (i === cut && dn < n ? 'cur' : 'todo'); });
    }
    // tout est validé : la maison est finie, même si aucune étape ne nommait les fenêtres, l'enduit ou la peinture
    if (steps.length && steps.every(function (s) { return upto == null ? s.s === 'done' : done[s.id]; })) {
      var core = ['fond', 'soub', 'dalle0', 'toit', 'menext', 'enduit', 'peinture'];
      for (var f2 = 0; f2 < m.floors; f2++) { core.push('murs' + f2); if (f2) core.push('dalle' + f2); }
      core.forEach(function (k) { if (!st[k] || st[k] === 'todo') st[k] = 'done'; });
    }
    if (m.esquisse) { Object.keys(st).forEach(function (k) { if (k !== '_frac') st[k] = 'done'; }); st._frac = {}; }   // esquisse : la maison terminée, telle qu'elle pourrait être
    return st;
  }

  /* ------------------------------------------------------------ Routes : la chaussée couche par couche, tronçon par tronçon */
  var RMAT = {
    clear: [176, 146, 104], plat: [152, 116, 80], forme: [196, 162, 112], fond: [184, 104, 64], base: [150, 146, 138], renf: [170, 164, 152],
    impr: [64, 48, 38], asph: [72, 75, 78], old: [128, 124, 116], oldbody: [128, 112, 92], patch: [124, 121, 114], crack: [62, 58, 52], track: [150, 118, 82],
    lat: [200, 112, 62], compact: [172, 94, 54], acc: [190, 120, 74], trench: [94, 72, 52], water: [80, 150, 180], line: [242, 240, 232],
    concrete: [196, 192, 182], post: [236, 234, 228], red: [196, 58, 48], sign: [34, 98, 168], rail: [200, 204, 206], tree: [52, 112, 70], trunk: [96, 72, 50],
    camp: [214, 208, 196]
  };
  function roadGeo(m) {
    if (m._geo) return m._geo;
    var pts = [];
    if (m.axis && m.axis.length >= 2) {
      pts = m.axis.map(function (p) { return [p[0], p[1]]; });
      // l'axe principal à l'horizontale, pour bien remplir l'écran (même tracé, juste tourné)
      var mx = 0, mz = 0; pts.forEach(function (p) { mx += p[0]; mz += p[1]; }); mx /= pts.length; mz /= pts.length;
      var sxx = 0, szz = 0, sxz = 0; pts.forEach(function (p) { var dx = p[0] - mx, dz = p[1] - mz; sxx += dx * dx; szz += dz * dz; sxz += dx * dz; });
      var ang = 0.5 * Math.atan2(2 * sxz, sxx - szz), ca = Math.cos(-ang), sa = Math.sin(-ang);
      pts = pts.map(function (p) { var dx = p[0] - mx, dz = p[1] - mz; return [dx * ca - dz * sa, dx * sa + dz * ca]; });
      // lissage (Chaikin) pour éviter les cassures d'un tracé à la main
      for (var it = 0; it < 2; it++) {
        var o = [pts[0]];
        for (var i = 0; i < pts.length - 1; i++) { var a = pts[i], b = pts[i + 1]; o.push([a[0] * .75 + b[0] * .25, a[1] * .75 + b[1] * .25], [a[0] * .25 + b[0] * .75, a[1] * .25 + b[1] * .75]); }
        o.push(pts[pts.length - 1]); pts = o;
      }
    } else {
      for (var k = 0; k <= 60; k++) { var t = k / 60; pts.push([t * 100, Math.sin(t * Math.PI * 1.6) * 9 + t * 6]); }
    }
    // longueur de la maquette : 64 unités, la largeur est exagérée pour qu'on lise les couches
    var acc = [0]; for (var j = 1; j < pts.length; j++) acc.push(acc[j - 1] + Math.hypot(pts[j][0] - pts[j - 1][0], pts[j][1] - pts[j - 1][1]));
    var LS = 64, sc = LS / (acc[acc.length - 1] || 1), N = 220, S = [], q = 0;
    for (var n = 0; n <= N; n++) {
      var s = acc[acc.length - 1] * n / N;
      while (q < acc.length - 2 && acc[q + 1] < s) q++;
      var seg = (acc[q + 1] - acc[q]) || 1, f = (s - acc[q]) / seg;
      S.push([(pts[q][0] + f * (pts[q + 1][0] - pts[q][0])) * sc, (pts[q][1] + f * (pts[q + 1][1] - pts[q][1])) * sc]);
    }
    var x0 = Infinity, x1 = -Infinity, z0 = Infinity, z1 = -Infinity;
    S.forEach(function (p) { x0 = Math.min(x0, p[0]); x1 = Math.max(x1, p[0]); z0 = Math.min(z0, p[1]); z1 = Math.max(z1, p[1]); });
    var cx = (x0 + x1) / 2, cz = (z0 + z1) / 2;
    S = S.map(function (p) { return [p[0] - cx, p[1] - cz]; });
    var T2 = S.map(function (p, i) {
      var a = S[Math.max(0, i - 1)], b = S[Math.min(S.length - 1, i + 1)], dx = b[0] - a[0], dz = b[1] - a[1], l = Math.hypot(dx, dz) || 1;
      return [-dz / l, dx / l];       // normale à gauche
    });
    m._geo = { S: S, Nn: T2, N: N, bx: [x0 - cx, x1 - cx, z0 - cz, z1 - cz], span: Math.max(x1 - x0, z1 - z0) * 0.56 + 11 };
    return m._geo;
  }
  function pkTxt(m, u) { var v = Math.max(0, Math.round(m.pk0 + u * m.L)); return 'PK ' + Math.floor(v / 1000) + '+' + ('00' + (v % 1000)).slice(-3); }
  function simLayers(m, keys, t) {
    // film : chaque couche avance le long de la route, la suivante démarre derrière
    var out = {}, n = keys.length;
    keys.forEach(function (k, i) {
      var a = i / (n + 1.6), b = a + 2.6 / (n + 1.6), f = Math.max(0, Math.min(1, (t - a) / (b - a)));
      out[k] = { v: m.secs.map(function (s) { var u0 = s[0] / m.L, u1 = s[1] / m.L; return Math.max(0, Math.min(100, (f - u0) / (u1 - u0) * 100)); }),
                 s: f >= 1 ? 'done' : (f > 0 ? 'cur' : 'todo') };
    });
    return out;
  }
  function RoadScene(m, upto, opt) {
    var P = [], G = roadGeo(m), S = G.S, Nn = G.Nn, N = G.N, kind = m.kind || 'construction';
    function poly(pts, c, st, extra) { var o = { p: pts, c: c, st: st || 'done' }; if (extra) for (var k in extra) o[k] = extra[k]; P.push(o); }
    function at(u, off) {
      var x = Math.max(0, Math.min(N, u * N)), i = Math.min(N - 1, Math.floor(x)), f = x - i, a = S[i], b = S[i + 1], na = Nn[i], nb = Nn[i + 1];
      var px = a[0] + f * (b[0] - a[0]), pz = a[1] + f * (b[1] - a[1]), nx = na[0] + f * (nb[0] - na[0]), nz = na[1] + f * (nb[1] - na[1]);
      return [px + nx * off, pz + nz * off];
    }
    function us(u0, u1) { var o = [u0]; for (var i = Math.ceil(u0 * N + 1e-6); i < u1 * N - 1e-6; i++) o.push(i / N); o.push(u1); return o; }
    function strip(u0, u1, o0, o1, y, c, st, ex) {
      if (u1 - u0 < 1e-5) return;
      var L = us(u0, u1), a = [], b = [];
      L.forEach(function (u) { var p = at(u, o0), q = at(u, o1); a.push([p[0], y, p[1]]); b.push([q[0], y, q[1]]); });
      poly(a.concat(b.reverse()), c, st, ex || { ground: 1 });
    }
    function wall(u0, u1, off, y0, y1, c, st) {
      if (u1 - u0 < 1e-5) return;
      var L = us(u0, u1), a = [], b = [];
      L.forEach(function (u) { var p = at(u, off); a.push([p[0], y0, p[1]]); b.push([p[0], y1, p[1]]); });
      poly(a.concat(b.reverse()), c, st, { ground: 1 });
    }
    function cap(u, w, y0, y1, c, st) { var p = at(u, -w / 2), q = at(u, w / 2); poly([[p[0], y0, p[1]], [q[0], y0, q[1]], [q[0], y1, q[1]], [p[0], y1, p[1]]], c, st, { ground: 1 }); }
    function box(u, off, w, d, h, y0, c, st, ex) {      // petit volume posé le long de la route (borne, panneau, tête de dalot…)
      var o = at(u, off), t = at(Math.min(1, u + 0.002), off), dx = t[0] - o[0], dz = t[1] - o[1], l = Math.hypot(dx, dz) || 1; dx /= l; dz /= l;
      var nx = -dz, nz = dx, hw = w / 2, hd = d / 2;
      var c4 = [[-hw, -hd], [hw, -hd], [hw, hd], [-hw, hd]].map(function (k) { return [o[0] + dx * k[0] + nx * k[1], o[1] + dz * k[0] + nz * k[1]]; });
      var y1 = y0 + h;
      poly(c4.map(function (k) { return [k[0], y1, k[1]]; }), c, st, ex);
      for (var i = 0; i < 4; i++) { var A = c4[i], B = c4[(i + 1) % 4]; poly([[A[0], y0, A[1]], [B[0], y0, B[1]], [B[0], y1, B[1]], [A[0], y1, A[1]]], c, st, ex); }
    }

    // état de chaque couche : ce qui est fait (par tronçon), le front en cours, ce qui reste
    var LY = m.layers || {}, order = (m.steps || []).filter(function (s) { return s.s === 'done'; }).sort(function (a, b) { return (a.at || '') < (b.at || '') ? -1 : 1; });
    if (opt.sim != null) LY = simLayers(m, ['prep', 'terr', 'forme', 'fond', 'base', 'purge', 'renf', 'profil', 'lat', 'compact', 'impr', 'rev', 'acc', 'fosse', 'ouv', 'sig', 'secu'].filter(function (k) { return LY[k]; }), opt.sim);
    else if (upto != null) {
      var shown = {}; order.slice(0, upto).forEach(function (s) { shown[s.id] = 1; });
      var o2 = {};
      Object.keys(LY).forEach(function (k) {
        var l = LY[k], ok = l.ids.every(function (id) { return shown[id]; });
        o2[k] = ok ? { v: l.v.map(function () { return 100; }), s: 'done' } : (upto < order.length ? { v: l.v.map(function () { return 0; }), s: 'todo' } : l);
      });
      LY = o2;
    }
    function runs(key) {
      // intervalles [u0,u1] faits, et le front doré (tronçon en cours ou suivant)
      var l = LY[key]; if (!l) return { done: [], cur: [], has: false };
      var done = [], cur = [], secs = m.secs, partial = false;
      secs.forEach(function (s, i) {
        var u0 = s[0] / m.L, u1 = s[1] / m.L, v = l.v[i] || 0, um = u0 + (u1 - u0) * v / 100;
        if (v > 0) { if (done.length && Math.abs(done[done.length - 1][1] - u0) < 1e-6) done[done.length - 1][1] = um; else done.push([u0, um]); }
        if (v > 0 && v < 99.9) { partial = true; if (l.s === 'cur') cur.push([um, u1]); }
      });
      if (!partial && l.s === 'cur') {
        for (var i = 0; i < secs.length; i++) if ((l.v[i] || 0) < 99.9) { cur.push([secs[i][0] / m.L, secs[i][1] / m.L]); break; }
      }
      return { done: done, cur: cur, has: true };
    }
    function covered(key, u) { var r = runs(key).done; for (var i = 0; i < r.length; i++) if (u >= r[i][0] - 1e-6 && u <= r[i][1] + 1e-6) return true; return false; }
    function stateAt(key, u) {
      if (!LY[key]) return null;
      if (covered(key, u)) return 'done';
      var c = runs(key).cur; for (var i = 0; i < c.length; i++) if (u >= c[i][0] && u <= c[i][1]) return 'cur';
      return 'todo';
    }
    function layer(key, w, y0, y1, c, walls) {
      var r = runs(key); if (!r.has) return;
      r.done.forEach(function (d) {
        if (walls !== false && y1 - y0 > 0.03) { wall(d[0], d[1], -w / 2, y0, y1, c, 'done'); wall(d[0], d[1], w / 2, y0, y1, c, 'done'); cap(d[1], w, y0, y1, c, 'done'); if (d[0] > 0) cap(d[0], w, y0, y1, c, 'done'); }
        strip(d[0], d[1], -w / 2, w / 2, y1, c, 'done');
      });
      r.cur.forEach(function (d) { strip(d[0], d[1], -w / 2, w / 2, y1, c, 'cur'); });
    }

    // terrain
    var bx = G.bx;
    poly([[bx[0] - 14, 0, bx[2] - 14], [bx[1] + 14, 0, bx[2] - 14], [bx[1] + 14, 0, bx[3] + 14], [bx[0] - 14, 0, bx[3] + 14]], MAT.grass, 'ground', { ground: 1 });
    layer('prep', 13, 0, 0.004, RMAT.clear, false);
    // fossés, de part et d'autre
    (function () {
      var r = runs('fosse'); if (!r.has) return;
      [-1, 1].forEach(function (sd) {
        r.done.forEach(function (d) { strip(d[0], d[1], sd * 4.7, sd * 5.7, 0.006, RMAT.trench, 'done'); strip(d[0], d[1], sd * 5.08, sd * 5.32, 0.009, RMAT.water, 'done'); });
        r.cur.forEach(function (d) { strip(d[0], d[1], sd * 4.7, sd * 5.7, 0.006, RMAT.trench, 'cur'); });
      });
    })();

    var top = 'rev', topY = 1.03, topW = 5.2;
    if (kind === 'reprofilage') {
      strip(0, 1, -2.8, 2.8, 0.012, RMAT.track, 'ground');                  // la piste existante
      layer('profil', 7.4, 0, 0.32, RMAT.plat);
      layer('lat', 6.8, 0.32, 0.47, RMAT.lat);
      layer('compact', 6.8, 0.47, 0.475, RMAT.compact, false);
      top = LY.compact ? 'compact' : 'lat'; topY = 0.475; topW = 6.8;
    } else if (kind === 'rehabilitation') {
      // la route existante, usée
      wall(0, 1, -3.9, 0, 0.5, RMAT.oldbody, 'ground'); wall(0, 1, 3.9, 0, 0.5, RMAT.oldbody, 'ground');
      strip(0, 1, -3.9, 3.9, 0.5, RMAT.oldbody, 'ground'); strip(0, 1, -2.6, 2.6, 0.502, RMAT.old, 'ground');
      // nids-de-poule de la vieille chaussée, puis rebouchés par les purges
      for (var h = 0; h < 70; h++) {
        var uh = (h * 0.7548777 + 0.013) % 1, oh = ((h * 0.5698403) % 1 - 0.5) * 3.6, sh2 = stateAt('purge', uh);
        var hs = 0.18 + (h % 3) * 0.08, c0 = at(uh, oh - hs), c1 = at(uh + hs / 64, oh - hs * 0.7), c2 = at(uh + hs / 70, oh + hs), c3 = at(uh - hs / 200, oh + hs * 0.6);
        poly([[c0[0], 0.505, c0[1]], [c1[0], 0.505, c1[1]], [c2[0], 0.505, c2[1]], [c3[0], 0.505, c3[1]]], sh2 === 'done' ? RMAT.patch : RMAT.crack, sh2 === 'cur' ? 'cur' : 'done', { ground: 1 });
      }
      layer('base', 6.9, 0.5, 0.66, RMAT.base);
      layer('renf', 6.9, 0.66, 0.8, RMAT.renf);
      layer('acc', 7.8, 0.66, 0.8, RMAT.acc);
      if (LY.acc) layer('renf', 6.9, 0.66, 0.8, RMAT.renf, false);
      layer('impr', 6.9, 0.8, 0.812, RMAT.impr, false);
      layer('rev', 5.2, 0.812, 0.87, RMAT.asph);
      topY = 0.87;
    } else {
      layer('terr', 8.6, 0, 0.45, RMAT.plat);
      layer('forme', 8.0, 0.45, 0.62, RMAT.forme);
      layer('fond', 7.4, 0.62, 0.8, RMAT.fond);
      layer('base', 6.9, 0.8, 0.96, RMAT.base);
      layer('impr', 6.9, 0.96, 0.972, RMAT.impr, false);
      layer('rev', 5.2, 0.972, 1.03, RMAT.asph);
    }
    // marquage : lignes de rive et axe en tirets
    (function () {
      var r = runs('sig'); if (!r.has || !LY[top]) return;
      r.done.forEach(function (d) {
        strip(d[0], d[1], -2.42, -2.3, topY + 0.004, RMAT.line, 'done'); strip(d[0], d[1], 2.3, 2.42, topY + 0.004, RMAT.line, 'done');
        var step = 1.8 / 64, dash = 0.85 / 64;
        for (var u = Math.ceil(d[0] / step) * step; u + dash <= d[1]; u += step) strip(u, u + dash, -0.07, 0.07, topY + 0.004, RMAT.line, 'done');
      });
      r.cur.forEach(function (d) { strip(d[0], d[1], -2.42, -2.3, topY + 0.004, RMAT.line, 'cur'); strip(d[0], d[1], 2.3, 2.42, topY + 0.004, RMAT.line, 'cur'); });
    })();
    // ce qui reste à faire : le contour de la route finie, en pointillés
    (function () {
      var d = runs(top).done, gaps = [], u = 0;
      d.forEach(function (x) { if (x[0] > u + 1e-4) gaps.push([u, x[0]]); u = Math.max(u, x[1]); });
      if (u < 1 - 1e-4) gaps.push([u, 1]);
      gaps.forEach(function (gp) { strip(gp[0], gp[1], -topW / 2, topW / 2, topY, RMAT.asph, 'todo'); });
    })();

    // ouvrages hydrauliques : têtes de dalots de part et d'autre
    var nOuv = Math.max(2, Math.min(7, Math.round(m.L / 2200)));
    if (LY.ouv) for (var o = 0; o < nOuv; o++) {
      var uo = (o + 0.55) / nOuv, so = stateAt('ouv', uo);
      box(uo, -5.2, 1.6, 0.5, 0.75, 0, RMAT.concrete, so); box(uo, 5.2, 1.6, 0.5, 0.75, 0, RMAT.concrete, so);
    }
    // bornes kilométriques, glissières et panneaux
    var stepKm = m.L <= 15000 ? 1000 : m.L <= 40000 ? 5000 : 10000;
    for (var km = 0; km <= m.L + 1; km += stepKm) {
      var uk = km / m.L, sk = stateAt('secu', uk);
      if (sk) box(uk, 4.05, 0.32, 0.22, 0.55, topY - 0.25, RMAT.post, sk);
      var lp = at(uk, 4.6);   // repère PK, toujours lisible
      poly([[lp[0], topY + 0.7, lp[1]], [lp[0] + 0.001, topY + 0.7, lp[1]], [lp[0], topY + 0.7, lp[1] + 0.001]], MAT.grass, 'done', { room: pkTxt(m, uk), pk: 1 });
    }
    if (LY.sig) [0.08, 0.36, 0.64, 0.92].forEach(function (u) {
      var s = stateAt('sig', u);
      box(u, -4.1, 0.1, 0.1, 1.5, topY - 0.25, RMAT.rail, s); box(u, -4.1, 0.9, 0.08, 0.9, topY + 1.15, RMAT.sign, s);
    });
    if (LY.secu) [[0.2, 0.3], [0.68, 0.8]].forEach(function (g2) {
      var s = stateAt('secu', (g2[0] + g2[1]) / 2);
      var L2 = us(g2[0], g2[1]), a = [], b = [];
      L2.forEach(function (u) { var p = at(u, 3.75); a.push([p[0], topY + 0.25, p[1]]); b.push([p[0], topY + 0.55, p[1]]); });
      poly(a.concat(b.reverse()), RMAT.rail, s);
    });
    // base vie du chantier au départ
    if (LY.inst && LY.inst.s !== 'todo') { var si = LY.inst.s === 'done' ? 'done' : 'cur'; box(0.02, -8.5, 2.6, 1.2, 1.1, 0, RMAT.camp, si); box(0.05, -8.6, 2.6, 1.2, 1.1, 0, RMAT.camp, si); }
    // quelques arbres le long de la route, pour l'échelle
    for (var tr = 0; tr < 26; tr++) {
      var ut = (tr * 0.6180339 % 1), side = tr % 2 ? 1 : -1, off = side * (8 + (tr * 7.31 % 6));
      if (ut < 0.03 || ut > 0.97) continue;
      var th = 0.5 + (tr % 3) * 0.2; box(ut, off, 0.22, 0.22, th, 0, RMAT.trunk, 'done'); box(ut, off, 1.5, 1.5, 1.1 + (tr % 2) * 0.4, th, RMAT.tree, 'done', { tree: 1 });
    }
    return P;
  }

  /* ------------------------------------------------------------ Rendu */
  function View(el, m) {
    var cv = el.querySelector('canvas'), ctx = cv.getContext('2d'), dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    var yaw = m.type === 'route' ? -0.34 : -0.62, pitch = m.type === 'route' ? 0.6 : 0.5, zoom = 1, auto = !RM && el.dataset.auto !== '0', t0 = performance.now(), idle = 0;
    var opt = { inside: false, floor: null }, upto = null, polys = [], dirty = true, raf = 0, visible = true;
    var dark = el.classList.contains('m3d-dark') || document.body.classList.contains('night');
    var isRoad = m.type === 'route';
    var span = isRoad ? roadGeo(m).span : Math.max(m.w + 12, m.d + 14 + (m.style === 'moderne' ? 4 : 0), (m.floors * m.fh + 3) * 1.6);

    var forced = null;
    function build() { polys = isRoad ? RoadScene(m, upto, opt) : Scene(m, forced || partsState(m, upto), opt); dirty = true; }
    function resize() {
      var r = cv.getBoundingClientRect(); if (!r.width) return;
      cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr); dirty = true;
    }
    function draw(now) {
      raf = 0;
      if (!visible) return;
      var pulse = filmPulse != null ? filmPulse : 0.5 + 0.5 * Math.sin((now - t0) / 520);
      if (auto && now - idle > 2500) { yaw += 0.0026; dirty = true; }
      var W = cv.width, H = cv.height;
      ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, W, H);
      var yv = yaw + tiltY, pv = Math.max(0.1, Math.min(1.3, pitch + tiltP));      // relief : le téléphone penché fait bouger la maison
      var cy = Math.cos(yv), sy = Math.sin(yv), cp = Math.cos(pv), sp = Math.sin(pv);
      var vx3 = sy * cp, vy3 = sp, vz3 = cy * cp;
      var R = span * (opt.inside ? 0.86 : 1.08) / zoom, foc = Math.min(W * 1.05, H * 1.4), lift = isRoad ? 0.6 : (m.floors * m.fh) * 0.35;
      function pr(v) {
        var x = v[0], y = v[1] - lift, z = v[2];
        var x1 = x * cy - z * sy, z1 = x * sy + z * cy;            // lacet
        var y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp;           // tangage
        var dz = R - z2; return [W * camX + foc * x1 / dz, H * camY - foc * y2 / dz, dz];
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
      var labels = [], shadowed = isRoad, northAt = null; hits = [];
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
        if (q2.pk && st !== 'ground') hits.push([pts2, q2.pk, st]);
        if (st === 'ground' || st === 'done') {
          var k = it.lit * (q2.ground ? (dark ? 0.82 : 1) : 1) * filmAmb;
          if (q2.clear) { ctx.fillStyle = rgba([150, 190, 204], 0.32 * filmAmb); ctx.fill(); ctx.strokeStyle = 'rgba(250,250,250,0.9)'; ctx.lineWidth = 1.2 * dpr; ctx.stroke(); continue; }
          ctx.fillStyle = shade(q2.c, k); ctx.fill();
          if (q2.glass && filmGlow > 0) {        // fenêtres allumées, à la tombée du jour (vidéo de présentation)
            var gw = ctx.createLinearGradient(pts2[0][0], pts2[0][1], pts2[2][0], pts2[2][1]);
            gw.addColorStop(0, 'rgba(255,214,150,' + (0.85 * filmGlow).toFixed(3) + ')'); gw.addColorStop(1, 'rgba(240,160,80,' + (0.75 * filmGlow).toFixed(3) + ')');
            ctx.fillStyle = gw; ctx.fill();
          }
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
          if (q2.north) { var np = pr([q2.north[0], 0.05, q2.north[1]]); northAt = np; }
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
      if (northAt) { ctx.font = '700 ' + Math.round(12 * dpr) + 'px Inter, system-ui, sans-serif'; ctx.textAlign = 'center'; ctx.fillStyle = '#E5CFA2'; ctx.fillText('N', northAt[0], northAt[1] - 8 * dpr); }
      dirty = false;
      if ((auto && now - idle > 2500) || hasCur) loop();
    }
    function roundRect(x, y, w2, h, r) { ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w2, y, x + w2, y + h, r); ctx.arcTo(x + w2, y + h, x, y + h, r); ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w2, y, r); ctx.closePath(); }
    var hasCur = false, filmPulse = null, filmGlow = 0, filmAmb = 1, camX = 0.5, camY = 0.56, hits = [];
    function inPoly(x, y, P) { var c = false; for (var i = 0, j = P.length - 1; i < P.length; j = i++) { var a = P[i], b = P[j]; if (((a[1] > y) !== (b[1] > y)) && (x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1] || 1e-9) + a[0])) c = !c; } return c; }
    function pick(cx, cy) {
      var r = cv.getBoundingClientRect(), x = (cx - r.left) * cv.width / r.width, y = (cy - r.top) * cv.height / r.height;
      // d'abord ce qui est construit ou en cours, puis les pointillés de ce qui reste à faire
      for (var i = hits.length - 1; i >= 0; i--) if (hits[i][2] !== 'todo' && inPoly(x, y, hits[i][0])) return hits[i][1];
      for (i = hits.length - 1; i >= 0; i--) if (inPoly(x, y, hits[i][0])) return hits[i][1];
      return null;
    }
    function esc(t) { return String(t == null ? '' : t).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
    function showPart(pk) {
      var old = el.querySelector('.m3d-pop'); if (old) old.remove();
      if (!pk || m.esquisse || isRoad) return;
      var sts = (m.steps || []).filter(function (s) { return s.k.indexOf(pk) >= 0; });
      if (!sts.length) return;
      var s0 = sts.filter(function (s) { return s.s === 'cur'; })[0] || sts.filter(function (s) { return s.s === 'todo'; })[0] || sts[sts.length - 1];
      var lab = s0.s === 'done' ? T.st_done : (s0.s === 'cur' ? T.st_cur + (s0.p ? ' · ' + Math.round(s0.p) + ' %' : '') : T.st_todo);
      var ph = (s0.ph || []).map(function (u) { return '<img src="' + esc(u) + '" alt="" loading="lazy">'; }).join('');
      var pop = document.createElement('div'); pop.className = 'm3d-pop m3d-pop-' + s0.s; pop.setAttribute('role', 'dialog');
      pop.innerHTML = '<button type="button" class="m3d-pop-x" aria-label="' + esc(T.close) + '">×</button><small>' + esc(lab) + '</small><b>' + esc(s0.n) + '</b>' +
        (ph ? '<span class="m3d-pop-ph">' + ph + '</span>' : (s0.s !== 'todo' ? '<span class="m3d-pop-no">' + esc(T.nophoto) + '</span>' : '')) +
        (s0.u ? '<a href="' + esc(s0.u) + '">' + esc(T.open) + ' →</a>' : '');
      (el.querySelector('.m3d-stage') || el).appendChild(pop);
      pop.querySelector('.m3d-pop-x').addEventListener('click', function () { pop.remove(); });
    }
    function loop() { if (!raf) raf = requestAnimationFrame(draw); }
    function refresh() { build(); hasCur = !RM && polys.some(function (p) { return p.st === 'cur'; }); loop(); }

    // Relief : en penchant le téléphone, la maison bouge doucement (gyroscope, sauf « réduire les animations »)
    var tiltY = 0, tiltP = 0, tilt0 = null, tiltAsked = false;
    function onTilt(e) {
      if (e.gamma == null || drag) return;
      if (!tilt0) tilt0 = { g: e.gamma, b: e.beta };
      var gy = Math.max(-25, Math.min(25, e.gamma - tilt0.g)), bt = Math.max(-25, Math.min(25, e.beta - tilt0.b));
      tiltY += (gy * 0.012 - tiltY) * 0.25; tiltP += (-bt * 0.006 - tiltP) * 0.25; loop();
    }
    function askTilt(cb) {
      if (tiltAsked || !window.DeviceOrientationEvent) { if (cb) cb(!!tiltAsked); return; } tiltAsked = true;
      try {
        if (typeof DeviceOrientationEvent.requestPermission === 'function')      // iPhone : il faut le demander après un toucher
          DeviceOrientationEvent.requestPermission().then(function (r) { var ok = r === 'granted'; if (ok) window.addEventListener('deviceorientation', onTilt); else tiltAsked = false; if (cb) cb(ok); }).catch(function () { tiltAsked = false; if (cb) cb(false); });
        else { window.addEventListener('deviceorientation', onTilt); if (cb) cb(true); }
      } catch (er) { tiltAsked = false; if (cb) cb(false); }
    }
    function stopTilt() { window.removeEventListener('deviceorientation', onTilt); tiltAsked = false; tilt0 = null; tiltY = tiltP = 0; loop(); }
    // Manipulation au doigt et à la souris
    var drag = null, pinch = null;
    cv.addEventListener('pointerdown', function (e) { drag = { x: e.clientX, y: e.clientY, yaw: yaw, pitch: pitch, x0: e.clientX, y0: e.clientY }; cv.setPointerCapture(e.pointerId); idle = performance.now() + 4000; auto = false; });
    cv.addEventListener('pointermove', function (e) {
      if (!drag) return;
      yaw = drag.yaw + (e.clientX - drag.x) * 0.009;
      pitch = Math.max(0.12, Math.min(1.25, drag.pitch + (e.clientY - drag.y) * 0.005));
      loop();
    });
    cv.addEventListener('pointerup', function (e) {
      if (drag && Math.hypot(e.clientX - drag.x0, e.clientY - drag.y0) < 6 && !pinch) {
        var fsb = el.querySelector('.m3d-fs');
        if (fsb && el.classList.contains('m3d-card') && !el.classList.contains('m3d-full')) fsb.click();   // sur la carte : un toucher ouvre en grand
        else showPart(pick(e.clientX, e.clientY));                                                      // en grand : la partie et son étape
      }
      if (!el.classList.contains('m3d-used')) { el.classList.add('m3d-used'); try { localStorage.setItem('cv_m3d_seen', '1'); } catch (er) {} }
      drag = null;
    });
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
    resize();
    if (isRoad) camY = 0.5;
    if (isRoad) { var rr = cv.getBoundingClientRect(); if (rr.width && rr.width / rr.height < 1.4) { yaw = -0.6; pitch = 0.66; zoom = 0.68; } }   // écran étroit : la route file vers le fond
    refresh();

    return {
      setUpto: function (n) { upto = n; refresh(); },
      // Tournage image par image (vidéo de présentation) : état des parties, caméra et respiration du doré imposés
      film: function (o) {
        auto = false; forced = o.state; yaw = o.yaw; pitch = o.pitch; zoom = o.zoom || 1; filmPulse = o.pulse; filmGlow = o.glow || 0; filmAmb = o.amb || 1; camX = o.cx || 0.5; camY = o.cy || 0.56;
        if (isRoad) { opt.sim = o.sim; polys = RoadScene(m, null, opt); } else polys = Scene(m, forced || partsState(m, upto), opt);
        hasCur = false; draw(performance.now());
      },
      setState: function (st) { forced = st; refresh(); },
      setInside: function (on, f) { opt.inside = on; opt.floor = f; refresh(); },
      tilt: function (on, cb) { if (on) askTilt(cb); else { stopTilt(); if (cb) cb(false); } },
      setModel: function (nm) {
        var was = isRoad; m = nm; isRoad = m.type === 'route';
        span = isRoad ? roadGeo(m).span : Math.max(m.w + 12, m.d + 14 + (m.style === 'moderne' ? 4 : 0), (m.floors * m.fh + 3) * 1.6);
        if (was !== isRoad) {        // maison ↔ route : la caméra de chacune
          yaw = isRoad ? -0.34 : -0.62; pitch = isRoad ? 0.6 : 0.5; zoom = 1; camY = isRoad ? 0.5 : 0.56;
          var rr = cv.getBoundingClientRect(); if (isRoad && rr.width && rr.width / rr.height < 1.4) { yaw = -0.6; pitch = 0.66; zoom = 0.68; }
        }
        resize(); refresh();
      },
      setSim: function (t) { opt.sim = t; refresh(); },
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
    // Avancement lu sur une photo du chantier : on bascule la maquette entre « validé » et « vu sur la photo »
    var srcSeg = el.querySelector('.m3d-src');
    if (srcSeg && m.photo) {
      srcSeg.hidden = false;
      srcSeg.addEventListener('click', function (e) {
        var b = e.target.closest('button'); if (!b) return;
        srcSeg.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
        var ph = b.dataset.src === 'photo';
        if (range) range.closest('.m3d-time').hidden = ph || !order.length;
        el.classList.toggle('m3d-ph', ph);
        if (!ph) { v.setState(null); return; }
        var st = { _frac: {} };
        (m.photo.done || []).forEach(function (k) { st[k] = 'done'; });
        (m.photo.cur || []).forEach(function (k) { if (!st[k]) st[k] = 'cur'; });
        ['site', 'fond', 'soub', 'dalle0', 'toit', 'menext', 'enduit', 'peinture', 'int', 'ext', 'piscine', 'cloture'].concat(
          Array.apply(null, Array(m.floors)).map(function (_, i) { return 'murs' + i; }),
          Array.apply(null, Array(Math.max(0, m.floors - 1))).map(function (_, i) { return 'dalle' + (i + 1); })).forEach(function (k) { if (!st[k]) st[k] = 'todo'; });
        if ((m.photo.done || []).length) st.site = 'done';
        v.setState(st);
      });
    }
    var seg = el.querySelector('.m3d-view');
    if (seg) seg.addEventListener('click', function (e) {
      var b = e.target.closest('button'); if (!b) return;
      seg.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      var f = b.dataset.floor, cvs = el.querySelector('canvas');
      if (cvs && !RM) { cvs.classList.remove('m3d-swap'); void cvs.offsetWidth; cvs.classList.add('m3d-swap'); }
      v.setInside(f !== undefined && f !== '', f === undefined || f === '' ? null : +f);
      if (navigator.vibrate) try { navigator.vibrate(5); } catch (er) {}
      el.classList.toggle('m3d-in', f !== undefined && f !== '');
    });
    try { if (localStorage.getItem('cv_m3d_seen')) el.classList.add('m3d-used'); } catch (er) {}
    var tb = el.querySelector('.m3d-tilt');
    if (tb) { if (RM || !window.DeviceOrientationEvent || !('ontouchstart' in window)) tb.hidden = true;
      tb.addEventListener('click', function () { var on = tb.getAttribute('aria-pressed') !== 'true';
        v.tilt(on, function (ok) { tb.setAttribute('aria-pressed', ok ? 'true' : 'false'); }); }); }
    var mb = el.querySelector('.m3d-more');
    if (mb) mb.addEventListener('click', function () { var on = !el.classList.contains('m3d-showmore'); el.classList.toggle('m3d-showmore', on); mb.setAttribute('aria-expanded', on ? 'true' : 'false'); });
    var full = el.querySelector('.m3d-fs');
    if (full) full.addEventListener('click', function () {
      el.classList.toggle('m3d-full'); var on = el.classList.contains('m3d-full'); document.body.classList.toggle('m3d-lock', on);
      full.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (on) { el.classList.add('m3d-fhint-on'); clearTimeout(el._fh); el._fh = setTimeout(function () { el.classList.remove('m3d-fhint-on'); }, 3800); }
      else { el.classList.remove('m3d-showmore', 'm3d-fhint-on'); if (mb) mb.setAttribute('aria-expanded', 'false'); }
      setTimeout(v.redraw, 30);
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && full && el.classList.contains('m3d-full')) full.click(); });
  }
  function esquisse(o) {
    // o : {type, levels, surface, roof, pool, fence} venant du formulaire de création
    var floors = Math.max(1, Math.min((+o.levels || 0) + 1, 8)), surface = +o.surface || 110 * floors, shape = ['rect', 'L', 'U'].indexOf(o.shape) >= 0 ? o.shape : 'rect';
    var area = Math.max(50, Math.min(surface / floors, 900)) / { rect: 1, L: 0.775, U: 0.73 }[shape], w = Math.round(Math.sqrt(area * 1.35) * 2) / 2, d = Math.round(area / w * 2) / 2;
    if (o.w >= 3 && o.d >= 3) { w = Math.max(o.w, o.d); d = Math.min(o.w, o.d); }
    var roof = o.style === 'moderne' ? 'dalle' : (o.roof || (floors >= 3 || o.type !== 'maison' ? 'dalle' : 'tole'));
    return { type: o.type, floors: floors, w: w, d: d, fh: o.fh >= 2.2 && o.fh <= 6 ? o.fh : 3, roof: roof, shape: shape, surface: Math.round(surface),
      beds: o.beds || null, baths: o.baths || null, pool: !!o.pool, fence: !!o.fence, wc: o.wc || null, rc: o.rc || null, ac: o.ac || null,
      rooms: o.rooms || null, source: o.source || 'auto', style: o.style === 'moderne' ? 'moderne' : null, steps: [], esquisse: true };
  }
  function floorButtons(el, m) {
    var seg = el.querySelector('.m3d-view'); if (!seg) return;
    var cur = seg.querySelector('[aria-pressed=true]'), keep = cur ? cur.dataset.floor : '';
    seg.innerHTML = '<button type="button" aria-pressed="' + (keep === '' ? 'true' : 'false') + '" data-floor="">' + T.ext + '</button>';
    for (var f = m.floors - 1; f >= 0; f--) seg.innerHTML += '<button type="button" aria-pressed="' + (keep === String(f) ? 'true' : 'false') + '" data-floor="' + f + '">' + (f === 0 ? T.rdc : T.lvl.replace('__N__', f)) + '</button>';
    if (T.fond) seg.innerHTML += '<button type="button" aria-pressed="' + (keep === '-1' ? 'true' : 'false') + '" data-floor="-1">' + T.fond + '</button>';
  }
  /* ------------------------------------------------------------ Maquette sur mesure (atelier) */
  function withCustom(m, data) {
    // Le modèle de la maison avec les volumes dessinés : on recale l'ensemble à l'origine, on mesure l'emprise et le nombre de niveaux.
    var o = {}; for (var k in m) o[k] = m[k];
    var bl = (data && data.blocks) || [];
    if (!bl.length) { o.custom = null; return o; }
    var x0 = Infinity, z0 = Infinity, x1 = -Infinity, z1 = -Infinity, F = 1;
    bl.forEach(function (b) { x0 = Math.min(x0, b.x); z0 = Math.min(z0, b.z); x1 = Math.max(x1, b.x + b.w); z1 = Math.max(z1, b.z + b.d); F = Math.max(F, (b.f0 || 0) + (b.nf || 1)); });
    o.custom = { blocks: bl.map(function (b) { var c = {}; for (var k in b) c[k] = b[k]; c.x = b.x - x0; c.z = b.z - z0; return c; }), openings: data.openings || [] };
    o.w = Math.max(1, x1 - x0); o.d = Math.max(1, z1 - z0); o.floors = F; o.shape = 'custom';
    var tall = bl.filter(function (b) { return (b.f0 || 0) + (b.nf || 1) === F; })[0];
    o.roof = (tall && tall.roof) || o.roof || 'dalle';
    return o;
  }
  function autoCustom(m) {
    // Point de départ de l'atelier : les volumes et les fenêtres de la maquette automatique, que l'on corrige ensuite.
    var fh = m.fh || 3, head = Math.min(2.25, fh - 0.22 - 0.45), blocks = [], ops = [];
    wings(m).forEach(function (g, i) {
      var id = 'b' + (i + 1);
      blocks.push({ id: id, x: +g.x.toFixed(2), z: +g.z.toFixed(2), w: +g.w.toFixed(2), d: +g.d.toFixed(2), f0: 0, nf: m.floors, roof: m.roof || 'tole', kind: 'maison' });
      [['s', g.w, g.main], ['n', g.w, false], ['e', g.d, false], ['w', g.d, false]].forEach(function (sd) {
        if (!g.main && sd[0] === 'n') return;
        if (sd[1] < 2.6) return;
        var nwin = Math.max(1, Math.round(sd[1] / 3.2)), sg = sd[1] / nwin, wd = Math.min(1.6, sg * 0.5);
        for (var f = 0; f < m.floors; f++) for (var k = 0; k < nwin; k++) {
          var door = sd[2] && f === 0 && k === Math.floor(nwin / 2);
          ops.push({ b: id, side: sd[0], f: f, u: +((k + 0.5) * sg).toFixed(2), w: door ? 1 : +wd.toFixed(2), k: door ? 'porte' : 'fen' });
        }
      });
    });
    return { v: 1, blocks: blocks, openings: ops };
  }
  window.Maison3D = { withCustom: withCustom, autoCustom: autoCustom, mount: mount, View: View, Scene: Scene, RoadScene: RoadScene, rooms: rooms, wings: wings, T: T, esquisse: esquisse, floorButtons: floorButtons };
  function boot() {
    var tt = document.querySelector('script.m3d-t'); if (tt) { try { var o = JSON.parse(tt.textContent); for (var k in o) T[k] = o[k]; } catch (e) {} }
    document.querySelectorAll('[data-m3d]').forEach(mount);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
