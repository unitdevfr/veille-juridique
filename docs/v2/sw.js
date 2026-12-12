// Réseau d'abord : les mises à jour arrivent tout de suite, le cache sert hors ligne
var PREFIX = "veille-v2-";
var CACHE_NAME = PREFIX + "2";
var LEGACY_CACHE = "veille-juridique-v2-1";
var SHELL_FILES = ["./", "./index.html"];

self.addEventListener("install", function(event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function(cache) {
      return cache.addAll(SHELL_FILES.map(function(url) {
        return new Request(url, { cache: "reload" });
      }));
    })
  );
  self.skipWaiting();
});

self.addEventListener("activate", function(event) {
  event.waitUntil(
    caches.keys().then(function(keys) {
      return Promise.all(keys.map(function(key) {
        var obsolete = key === LEGACY_CACHE || (key.indexOf(PREFIX) === 0 && key !== CACHE_NAME);
        if (obsolete) return caches.delete(key);
      }));
    }).then(function() {
      return self.clients.claim();
    })
  );
});

self.addEventListener("fetch", function(event) {
  var url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  // Clé sans "?t=..." : une seule copie par fichier
  var key = url.origin + url.pathname;

  event.respondWith(
    fetch(url.href, { cache: "no-cache" })
      .then(function(response) {
        if (response.ok) {
          var clone = response.clone();
          event.waitUntil(caches.open(CACHE_NAME).then(function(cache) {
            return cache.put(key, clone);
          }));
        }
        return response;
      })
      .catch(function() {
        return caches.open(CACHE_NAME).then(function(cache) {
          return cache.match(key).then(function(cached) {
            return cached || Response.error();
          });
        });
      })
  );
});
