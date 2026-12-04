/* nijasc-tpm dashboard: service worker.

   It exists so that the dashboard can be installed as an app and opens at once, also
   when the server cannot be reached (the page then says so instead of the browser's
   error). It keeps a copy of the page itself: the HTML, the script, the stylesheet and
   the icons. Nothing else:

     - requests to /api/ are never touched and never stored, so no status, no console
       line and no setting ever ends up in a cache;
     - the copy is only used when the network fails. With a connection the page always
       comes from the server, so an update of nijasc-tpm is picked up on the next load. */

const CACHE = 'nijasc-tpm-page-1';
const PAGE = ['/', '/app.css', '/app.js', '/favicon.svg', '/manifest.webmanifest', '/icon-192.png'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(PAGE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys()
    .then((names) => Promise.all(names.filter((name) => name !== CACHE).map((name) => caches.delete(name))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  // Neither the data nor the public report (a page of its own, with its own files) is touched.
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/') || url.pathname.startsWith('/public')) return;
  event.respondWith(fetch(request).then((response) => {
    if (response.ok && PAGE.indexOf(url.pathname) !== -1) {
      const copy = response.clone();
      caches.open(CACHE).then((cache) => cache.put(url.pathname, copy));
    }
    return response;
  }).catch(() => caches.match(url.pathname).then((kept) => kept || caches.match('/'))));
});
