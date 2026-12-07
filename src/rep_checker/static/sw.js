const CACHE_NAME = "repchecker-shell-v9";
const SHELL_ASSETS = [
  "/",
  "/static/styles.css",
  "/static/offline_queue.js",
  "/static/app.js",
  "/static/icon.svg",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/icon-maskable-192.png",
  "/static/icon-maskable-512.png",
  "/manifest.webmanifest",
];

function offlineFallback() {
  return new Response("Offline", {
    status: 503,
    headers: { "Content-Type": "text/plain" },
  });
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // Never cache API calls, proof files, or admin OpenAPI schema in the service worker cache
  if (
    url.pathname.startsWith("/api/") ||
    url.pathname.startsWith("/docs") ||
    url.pathname === "/openapi.json"
  ) {
    return;
  }

  // Network-first for navigation/HTML so updates land immediately, falling back to cache offline
  if (request.mode === "navigate" || url.pathname === "/") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            event.waitUntil(
              caches.open(CACHE_NAME).then((cache) => cache.put("/", copy))
            );
          }
          return response;
        })
        .catch(() =>
          caches.match("/").then((cached) => cached || offlineFallback())
        )
    );
    return;
  }

  // Network-first for static app shell assets to prevent HTML/JS version skew on deploy
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          event.waitUntil(
            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy))
          );
        }
        return response;
      })
      .catch(() =>
        caches.match(request).then((cached) => cached || offlineFallback())
      )
  );
});
