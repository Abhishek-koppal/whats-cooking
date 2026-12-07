// Service worker: lets the app install and open quickly.
// It only caches the app's own screens. It never touches /api, so recipes are always fresh.
//
// WHEN YOU ADD A NEW FRONTEND FILE: add it to SHELL below and bump the CACHE number.

const CACHE = "rasoi-v31";
const SHELL = [
  "/",
  "/style.css",
  "/manifest.webmanifest",
  "/icon-192.png",
  "/apple-touch-icon.png",
  "/favicon.ico",
  "/favicon-32.png",
  "/favicon-64.png",
  "/js/main.js",
  "/js/api.js",
  "/js/session.js",
  "/js/ui.js",
  "/js/prefs.js",
  "/js/planStore.js",
  "/js/weekStore.js",
  "/js/weekService.js",
  "/js/shoppingStore.js",
  "/js/familyStore.js",
  "/js/clipboard.js",
  "/js/favStore.js",
  "/js/ingredients.js",
  "/js/names.js",
  "/js/recipeView.js",
  "/js/dishArt.js",
  "/js/icons.js",
  "/js/data/regions.js",
  "/data/regions.json",
  "/js/features/auth.js",
  "/js/features/profile.js",
  "/js/features/find.js",
  "/js/features/recipe.js",
  "/js/features/today.js",
  "/js/features/mealplan.js",
  "/js/features/shopping.js",
  "/js/features/family.js",
  "/js/features/saved.js",
  "/js/features/nav.js",
  "/js/features/textSize.js",
  "/js/i18n.js",
  "/js/i18n/en.js",
  "/js/i18n/hi.js",
  "/js/i18n/kn.js",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) {
    return; // let the browser handle it normally
  }
  // Network first (so updates show up), fall back to the saved copy if offline.
  event.respondWith(
    fetch(event.request, { cache: "no-cache" }) // ask the server each time; the browser's own cache could hold old files
      .then((response) => {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(event.request, copy));
        return response;
      })
      .catch(() => caches.match(event.request))
  );
});
