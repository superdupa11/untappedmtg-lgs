// Registered only so Chrome/Android recognize the site as an installable PWA (see the dedicated
// /sw.js route in api.py, not the /static mount, so its scope covers the whole site) - but the
// scryfall-image cache-first strategy below is real caching, not just installability plumbing.
// Every other request stays a plain pass-through: every other page renders live server data, so
// caching it here would risk serving stale content.
const IMAGE_CACHE_NAME = 'scryfall-images-v1';
const IMAGE_PATH_PREFIX = '/api/scryfall-cache/image/';

self.addEventListener('install', () => self.skipWaiting());

self.addEventListener('activate', (event) => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        await Promise.all(
            names.filter((name) => name !== IMAGE_CACHE_NAME).map((name) => caches.delete(name))
        );
        await self.clients.claim();
    })());
});

self.addEventListener('fetch', (event) => {
    const { request } = event;
    const url = new URL(request.url);
    const isCacheableImage = request.method === 'GET'
        && url.origin === self.location.origin
        && url.pathname.startsWith(IMAGE_PATH_PREFIX);

    if (!isCacheableImage) {
        event.respondWith(fetch(request));
        return;
    }

    event.respondWith((async () => {
        const cache = await caches.open(IMAGE_CACHE_NAME);
        const cached = await cache.match(request);
        if (cached) return cached;

        const response = await fetch(request);
        // Print art at a given id+face+size never changes (see IMAGE_CACHE_HEADERS in
        // scryfall_images.py) - only cache a successful response, so a transient 404/502/503
        // never gets "stuck" served from here.
        if (response.ok) cache.put(request, response.clone());
        return response;
    })());
});
