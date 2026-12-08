/* 소문(SOMUN) service worker — 앱 셸 오프라인 캐시. (v16: 다크 모드 · 테마 전환 버튼 · 앱 안전영역 이중 여백 제거)
   화면(navigation)은 네트워크 우선, 실패하면 캐시된 index.html.
   https 배포 시에만 등록된다(build.py 의 index.html 참고). */
const CACHE = "somun-v16";
const ASSETS = [
  "./",
  "./index.html",
  "./manifest.json",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
  "./icons/icon-512-maskable.png",
  "./icons/icon.svg",
  "./icons/apple-touch-icon.png",
  "./fonts/Pretendard-Regular.woff2",
  "./fonts/Pretendard-Medium.woff2",
  "./fonts/Pretendard-Bold.woff2",
  "./fonts/Pretendard-ExtraBold.woff2",
  "./fonts/Jua-Regular.woff2",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(ASSETS))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE).then((cache) => cache.put("./index.html", copy));
          return res;
        })
        .catch(() => caches.match("./index.html"))
    );
    return;
  }

  if (new URL(req.url).origin === location.origin) {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        const copy = res.clone();
        caches.open(CACHE).then((cache) => cache.put(req, copy));
        return res;
      }))
    );
  }
});
