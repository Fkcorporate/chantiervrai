/* Fondarox — Face ID / empreinte (clés d'accès, WebAuthn).
   Connexion : bouton « Face ID ou empreinte » sur la page de connexion.
   Activation : bouton [data-cle-add] (compte, ou proposition après la connexion). */
(function () {
  if (!window.PublicKeyCredential || !navigator.credentials) return;
  function T(k) { return (window.CV_T && CV_T[k]) || k; }
  function b64u(buf) { var s = '', b = new Uint8Array(buf); for (var i = 0; i < b.length; i++) s += String.fromCharCode(b[i]); return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); }
  function unb64u(s) { s = s.replace(/-/g, '+').replace(/_/g, '/'); while (s.length % 4) s += '='; var r = atob(s), b = new Uint8Array(r.length); for (var i = 0; i < r.length; i++) b[i] = r.charCodeAt(i); return b.buffer; }
  function csrf() { var i = document.querySelector('input[name=csrf]'); return i ? i.value : ''; }
  function post(url, data) {
    var fd = new FormData(); fd.append('csrf', csrf()); if (data) fd.append('data', JSON.stringify(data));
    return fetch(url, { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'Accept': 'application/json' } }).then(function (r) { return r.json(); });
  }

  /* --- connexion --- */
  var key = document.getElementById('qk-key'), err = document.getElementById('qk-err');
  if (key) {
    key.hidden = false;
    key.addEventListener('click', function () {
      key.classList.add('busy'); if (err) err.hidden = true;
      post('/connexion/cle/options' + (key.dataset.next ? '?next=' + encodeURIComponent(key.dataset.next) : '')).then(function (o) {
        var pk = o.publicKey; pk.challenge = unb64u(pk.challenge);
        return navigator.credentials.get({ publicKey: pk });
      }).then(function (c) {
        return post('/connexion/cle', { id: c.id, clientDataJSON: b64u(c.response.clientDataJSON), authenticatorData: b64u(c.response.authenticatorData), signature: b64u(c.response.signature) });
      }).then(function (r) {
        if (r && r.ok) { key.classList.add('ok'); location.href = r.next || '/'; }
        else throw new Error(r && r.error);
      }).catch(function (e) {
        key.classList.remove('busy');
        if (err && e && e.name !== 'NotAllowedError' && e.name !== 'AbortError') { err.textContent = (e && e.message) || T('Connexion refusée. Utilisez le code ou le mot de passe.'); err.hidden = false; }
      });
    });
  }

  /* --- activation --- */
  document.querySelectorAll('[data-cle-add]').forEach(function (b) {
    b.hidden = false;
    var box = b.closest('[data-cle-box]'); if (box) box.hidden = false;
    b.addEventListener('click', function () {
      b.classList.add('busy');
      post('/compte/cles/options').then(function (o) {
        var pk = o.publicKey;
        pk.challenge = unb64u(pk.challenge); pk.user.id = unb64u(pk.user.id);
        (pk.excludeCredentials || []).forEach(function (c) { c.id = unb64u(c.id); });
        return navigator.credentials.create({ publicKey: pk });
      }).then(function (c) {
        return post('/compte/cles', { clientDataJSON: b64u(c.response.clientDataJSON), attestationObject: b64u(c.response.attestationObject) });
      }).then(function (r) {
        b.classList.remove('busy');
        if (r && r.ok) {
          try { localStorage.setItem('cv_cle_ok', '1'); } catch (e) {}
          var done = b.dataset.done || T('Face ID / empreinte activé sur cet appareil');
          if (box) { box.innerHTML = '<p class="cle-done">✓ ' + done + '</p>'; setTimeout(function () { if (b.dataset.reload) location.reload(); }, 900); }
          else location.reload();
        } else throw new Error(r && r.error);
      }).catch(function (e) {
        b.classList.remove('busy');
        if (e && e.name !== 'NotAllowedError' && e.name !== 'AbortError') { var m = document.createElement('p'); m.className = 'qk-err'; m.setAttribute('role', 'alert'); m.textContent = (e && e.message) || T('Cette clé n\'a pas pu être enregistrée. Réessayez.'); (box || b.parentNode).appendChild(m); }
      });
    });
  });
  document.querySelectorAll('[data-cle-later]').forEach(function (b) {
    b.addEventListener('click', function () { try { localStorage.setItem('cv_cle_later', String(Date.now())); } catch (e) {} var box = b.closest('[data-cle-box]'); if (box) box.remove(); });
  });
  try { var later = +localStorage.getItem('cv_cle_later') || 0; if (Date.now() - later < 14 * 864e5 || localStorage.getItem('cv_cle_ok')) document.querySelectorAll('[data-cle-box][data-cle-offer]').forEach(function (x) { x.remove(); }); } catch (e) {}
})();
