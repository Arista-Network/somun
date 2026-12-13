/* 소문(SOMUN) service worker — 앱 셸 오프라인 캐시. (v27: 브랜드 로고 6,415곳 — 7차 워드마크·외부 채널·앱·위키 수집, 도메인 교정 반영)
   화면(navigation)은 네트워크 우선, 실패하면 캐시된 index.html.
   데이터(brands.json 등 .json)도 네트워크 우선 — 데일리 갱신이 캐시에 가리지 않게 한다.
   https 배포 시에만 등록된다(build.py 의 index.html 참고). */
const CACHE = "somun-v27";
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
    const isJson = new URL(req.url).pathname.endsWith(".json");
    event.respondWith(
      caches.match(req).then((hit) => {
        if (hit && !isJson) return hit;          // 이미지·폰트 등 정적 자산은 캐시 우선
        return fetch(req)
          .then((res) => {
            const copy = res.clone();
            caches.open(CACHE).then((cache) => cache.put(req, copy));
            return res;
          })
          .catch(() => hit);                     // 오프라인이면 마지막 캐시(brands.json 등)
      })
    );
  }
});
