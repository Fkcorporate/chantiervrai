/* Fondarox, entretien routier : travail sans réseau.
   La PME, le sous-traitant ou le contrôle remplit un formulaire marqué data-offline="er" (déclaration d'intervention,
   signalement d'urgence) et prend ses photos en brousse. Sans connexion, tout est gardé dans le téléphone (IndexedDB,
   photos comprises avec leur GPS et leur date d'origine) et envoyé automatiquement au retour du réseau, avec l'heure
   de la saisie sur place. Le serveur marque l'envoi « après coup » et refuse ce qui a attendu plus d'une semaine.
   Chaque envoi en attente est rattaché au compte qui l'a saisi : un autre compte connecté sur le même téléphone ne
   l'envoie pas à sa place. La liste des envois en attente permet d'en retirer un saisi par erreur. */
(function () {
  var DB = 'fondarox-reseau', STORE = 'interventions';
  function open() {
    return new Promise(function (ok, ko) {
      if (!window.indexedDB) return ko(new Error('no idb'));
      var r = indexedDB.open(DB, 1);
      r.onupgradeneeded = function () { r.result.createObjectStore(STORE, { keyPath: 'id', autoIncrement: true }); };
      r.onsuccess = function () { ok(r.result); }; r.onerror = function () { ko(r.error); };
    });
  }
  function tx(mode, fn) {
    return open().then(function (db) {
      return new Promise(function (ok, ko) {
        var t = db.transaction(STORE, mode), res = fn(t.objectStore(STORE));
        t.oncomplete = function () { ok(res && res.result !== undefined ? res.result : res); };
        t.onerror = function () { ko(t.error); };
      });
    });
  }
  var forms = Array.prototype.slice.call(document.querySelectorAll('form[data-offline="er"]'));
  var boxes = Array.prototype.slice.call(document.querySelectorAll('.er-queue'));
  var src = forms[0] || boxes[0] || document.body;
  var TXT = src.dataset;
  var uid = TXT.uid || '';
  var mine = function (it) { return !it.uid || !uid || it.uid === uid; };
  var all = function () { return tx('readonly', function (s) { return s.getAll(); }).then(function (l) { return l.filter(mine); }); };

  function plural(t, n) { return t.replace('%n', n).replace(/\((s|x|es)\)/g, function (m, g) { return n < 2 ? '' : g; }); }
  function when(ms) {
    var d = new Date(ms), p = function (x) { return (x < 10 ? '0' : '') + x; };
    return p(d.getDate()) + '/' + p(d.getMonth() + 1) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function show() {
    if (!boxes.length) return;
    all().then(function (items) {
      boxes.forEach(function (box) {
        box.classList.toggle('hidden', !items.length);
        box.textContent = '';
        if (!items.length) return;
        var head = document.createElement('b');
        head.textContent = plural(TXT.queued || '%n', items.length);
        box.appendChild(head);
        var ul = document.createElement('ul');
        items.forEach(function (it) {
          var li = document.createElement('li');
          var what = document.createElement('span');
          what.textContent = (it.label || '') + ' · ' + (TXT.kept || '') + ' ' + when(it.queued_at) + ' · ' + plural(TXT.photos || '%n photo(s)', it.files.length);
          var del = document.createElement('button');
          del.type = 'button'; del.className = 'btn ghost small'; del.textContent = TXT.drop || '×';
          del.addEventListener('click', function () {
            tx('readwrite', function (s) { s.delete(it.id); }).then(show);
          });
          li.appendChild(what); li.appendChild(del); ul.appendChild(li);
        });
        box.appendChild(ul);
        if (navigator.onLine) {
          var go = document.createElement('button');
          go.type = 'button'; go.className = 'btn small'; go.textContent = TXT.now || '↑';
          go.addEventListener('click', flush);
          box.appendChild(go);
        }
      });
    }).catch(function () {});
  }

  var busy = false, sent = 0;
  function flush() {
    if (busy || !navigator.onLine) return;
    busy = true;
    all().then(function (items) {
      return items.reduce(function (chain, it) {
        return chain.then(function () {
          var fd = new FormData();
          it.fields.forEach(function (kv) { fd.append(kv[0], kv[1]); });
          it.files.forEach(function (f) { fd.append(f[0], f[1], f[2]); });
          fd.set('offline', '1'); fd.set('queued_at', String(it.queued_at));
          // jeton de sécurité de la session en cours : celui de la saisie a pu expirer (déconnexion, nouvelle connexion)
          var tok = document.querySelector('input[name=csrf]'), cur = (tok && tok.value) || TXT.csrf;
          if (cur) fd.set('csrf', cur);
          return fetch(it.action, { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-CV-Fetch': '1' } }).then(function (r) {
            // reçu (ou refusé pour de bon par le serveur) : on le retire ; une panne réseau ou serveur le garde pour plus tard
            if (r.ok || r.status === 400 || r.status === 403 || r.status === 404) {
              return tx('readwrite', function (s) { s.delete(it.id); }).then(function () { sent++; });
            }
          });
        });
      }, Promise.resolve());
    }).catch(function () {}).then(function () {
      busy = false; show();
      if (sent) {
        boxes.forEach(function (box) { box.classList.remove('hidden'); box.textContent = TXT.sent || ''; });
        sent = 0; setTimeout(function () { location.reload(); }, 1500);
      }
    });
  }

  // le formulaire a un champ nommé « action » : form.action renverrait ce champ, pas l'adresse
  function target(f) { return f.getAttribute('action') || location.pathname + location.search; }
  function label(f) {
    var parts = [f.dataset.what || ''];
    Array.prototype.forEach.call(f.querySelectorAll('select'), function (s) {
      var o = s.options[s.selectedIndex]; if (o) parts.push(o.textContent.trim());
    });
    return parts.filter(Boolean).join(' · ').slice(0, 220);
  }

  function keep(f) {
    var fields = [], files = [], name = label(f);
    new FormData(f).forEach(function (v, k) {
      if (v instanceof File) { if (v.size) files.push([k, v, v.name || 'photo.jpg']); }
      else fields.push([k, v]);
    });
    return tx('readwrite', function (s) { s.add({ action: target(f), fields: fields, files: files, queued_at: Date.now(), uid: uid, label: name }); })
      .then(function () {
        f.reset(); show();
        var box = boxes[0]; if (box) box.scrollIntoView({ block: 'center' });
      });
  }

  forms.forEach(function (form) {
    form.addEventListener('submit', function (e) {
      if (!window.indexedDB || !window.fetch) return;            // vieux navigateur : envoi normal
      e.preventDefault();
      var btn = form.querySelector('button[type=submit]');
      if (btn) { btn.disabled = true; btn.dataset.label = btn.textContent; btn.textContent = TXT.sending || '…'; }
      var done = function () { if (btn) { btn.disabled = false; btn.textContent = btn.dataset.label; } };
      if (!navigator.onLine) { keep(form).then(done, done); return; }
      fetch(target(form), { method: 'POST', body: new FormData(form), credentials: 'same-origin', headers: { 'X-CV-Fetch': '1' } })
        .then(function (r) {
          if (r.status >= 500) throw new Error('server');
          return r.json().catch(function () { return {}; }).then(function (j) { location.href = j.redirect || location.href; });
        })
        .catch(function () { keep(form).then(done, done); });                   // réseau coupé pendant l'envoi
    });
  });
  window.addEventListener('online', function () { flush(); show(); });
  window.addEventListener('offline', show);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) flush(); });
  setInterval(flush, 60000);
  flush(); show();
})();
