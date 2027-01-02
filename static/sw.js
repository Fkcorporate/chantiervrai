// Fondarox : application installable. Garde l'interface et la page du chantier
// du chef en cache pour pouvoir prendre des preuves sans reseau (chef.js les met en
// attente et les envoie au retour du reseau, avec leur heure de prise de vue).
var CACHE = 'fondarox-v62';
var PAGES = 'fondarox-pages';
var SHELL = ['/static/style.css', '/static/theme-tokens.css', '/static/premium.css', '/static/chef.js', '/static/reseau.js', '/static/ui.js', '/static/simple.js', '/static/maison3d.js', '/static/icons/icon-192.png', '/hors-ligne',
  '/static/fonts/Inter-Regular.woff', '/static/fonts/Inter-SemiBold.woff', '/static/fonts/Inter-Bold.woff', '/static/fonts/InterDisplay-ExtraBold.woff'];

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(SHELL); }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener('activate', function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE && k !== PAGES; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener('fetch', function (e) {
  var req = e.request;
  if (req.method !== 'GET') return;
  var url = new URL(req.url);
  if (url.origin === 'https://unpkg.com' && /^\/leaflet@1\.9\.4\//.test(url.pathname)) {
    // Leaflet (version figée) : gardé une fois pour toutes, les cartes s'ouvrent vite et sans réseau
    e.respondWith(caches.match(req).then(function (hit) {
      return hit || fetch(req).then(function (res) {
        if (res.ok) { var copy = res.clone(); caches.open(CACHE).then(function (c) { c.put(req, copy); }); }
        return res;
      });
    }));
    return;
  }
  if (url.origin !== location.origin) return;
  if (/\.(mp4|webm)$/.test(url.pathname) || req.headers.has('range')) return;   // vidéos : lecture par morceaux, jamais en cache
  if (url.pathname.indexOf('/static/') === 0) {
    e.respondWith(caches.match(req).then(function (hit) {
      var net = fetch(req).then(function (res) {
        var copy = res.clone();
        caches.open(CACHE).then(function (c) { c.put(req, copy); });
        return res;
      });
      return hit || net;
    }));
    return;
  }
  if (req.mode === 'navigate') {
    // Page du chantier gardee pour pouvoir prendre des preuves sans reseau
    e.respondWith(fetch(req).then(function (res) {
      if (res.ok && res.headers.get('X-CV-Offline') === '1') {
        var copy = res.clone();
        caches.open(PAGES).then(function (c) { c.put(req.url, copy); });
      }
      return res;
    }).catch(function () {
      return caches.open(PAGES).then(function (c) { return c.match(req.url); })
        .then(function (hit) {
          if (!hit) return caches.match('/hors-ligne');
          // Page gardée : on la sert telle quelle, marquée pour que la page affiche « version sans réseau »
          return hit.text().then(function (html) {
            var h = new Headers(hit.headers); h.set('X-CV-From-Cache', '1');
            return new Response(html.replace('<html', '<html data-cv-cached="' + (hit.headers.get('Date') || '') + '"'), {status: 200, headers: h});
          });
        });
    }));
  }
});
