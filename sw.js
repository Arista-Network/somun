/* 소문(SOMUN) service worker — 앱 셸 오프라인 캐시 + 웹 푸시. (v76: 1/1 데이(THEY) Holiday Big Sale 종료 확인 — 정상가 복귀, 발행 세일 45→44건 · v75: 12-31 로고 누락 전수 재검수 — 행사 45곳 로고 누락 1곳(모어네이처) 복구 + 도감 미매칭 451곳 로고 보강(도감 21,334 · 로고 18,313→18,765 · wide 9,668) · 플레어업(FLAREUP)·사르투(SARTU) 로고 교정 · v74: 12-31 사용자 제보 UI·버그 6건 — 카테고리 아이콘을 메인·더보기·필터·홈 기본 설정·카테고리 시트에서 data-ci 하나로 통일(설정의 키즈·취미·스포츠·카페 아이콘 누락 수정) · 설정 하단에 버전·기준일·소개·사용 안내 통합(별도 도움말·앱 정보 화면 제거) · 개인정보 처리방침을 새 창(target=_blank) 대신 앱 안 패널(privacyDoc)로 인라인 표시(Android WebView 재진입 내비게이션 충돌로 앱이 튕기던 문제 제거) · 쇼핑몰로 이동 중간 확인 시트 제거(상세·할인받는 방법·브랜드 공식몰 방문·입점 신청 바로 이동) · 브랜드 상세 정리(영문명·분류 칩만, 도메인 중복 제거, 소개 문장은 데이터 있을 때만) · v73: 12-31 어제(12-30) 설정·안내 정리(633ee5f)를 build.py 원본에 이식해 데일리 갱신 재빌드에도 되돌아가지 않게 함 — 추천 기준 메뉴·manual 패널 제거·도움말 축약·홈 하단 중복 버튼·반복 면책 정리·진동 피드백 설명 제거·개인정보/앱 정보 축약·알림 문구 실제 정책 반영 · v72: 12-31 '새로운 할인 보기'(#newLink) 버튼 클릭 시 신규 할인 자동 읽음 처리 · v71: 12-30 v70 도감 브랜드명 접미사 정리 전면 원복 — 548곳 원래 이름 복원(검색창 브랜드명 매칭·결과 순서 영향 방지) · target 필드 유지로 분류 v69 동일 · 도감 21,334 · 로고 18,313 · wide 9,282 · 이벤트 44건 무변경 · v69: 12-30 3차 커버리지 스윕 — 신규 547곳·정리 7곳(도감 20,794→21,334 · 로고 +365 · 시각검수 47개 제외·자동제외 78) · 탈락풀 재검토 208·키워드 꼬리+디렉터리 339 · 명칭/분류 교정(게임페이·COST COFFEE→카페·23스토어→스포츠·접미사 9건 제거) · 접속 불가 6곳·비쇼핑몰 1곳 정리 · v68: 12-29 밤 2차 커버리지 스윕 — 신규 2,762곳(도감 18,032→20,794 · 로고 +1,732 · 시각검수 244개 제외·자동제외 372) · 미채택 풀 재검토 2,002중 1,763 · 새 질의 2,707개→999 · v66: 12-29 저녁 커버리지 스윕 — 신규 1,100곳(도감 16,932→18,032 · 로고 +823, 시각검수 142개 제외) · 새 검색질의 2,073개+미사용 키워드 632개 · v65: 12-29 오후 브랜드 추가 발굴 — 신규 648곳(도감 16,284→16,932 · 로고 +430) · v64: 12-29 전 카테고리 브랜드 전수조사·보강 — 신규 491곳(도감 15,795→16,284 · 로고 +365) · 디지털 +31 · 카페 +29 · 반려동물 +47 · 스포츠 +81 · 식품 +72 · 뷰티 +68 · 생활 +57 · 패션 +44 · 키즈·취미 +28 · 잡화 +24 · 가전 +8 · 중복 도메인 정리(다코다스튜디오·루크루크스튜디오 중복 각 1곳 제거, CUBE Entertainment 도메인 교정) · v63: 12-28 빈약 카테고리 4곳 보강 — 디지털 +83 · 카페 +76 · 반려동물 +97 · 스포츠 +144 = 신규 400곳(도감 15,395→15,795 · 로고 +296) · v62: 12-28 세일 카드 로고 누락 3곳(HNF·마티·세인트새틴) + 신규 워치리스트 35곳 중 34곳 로고 추가 · (v61: 12-27 첫 진입 알림 프리프롬프트 모달 — 브라우저 첫 방문 + 권한 미결정일 때 V5.0 카드 한 번 안내(알림 받기→enablePush, 닫으면 somun.pushask.v1) · (v60: 12-25 접속 불가(해외 차단·타임아웃) 173곳 + 다니엘 웰링턴 중복 1곳 정리 — 15,479 → 15,305곳 · v59: 12-25 도감 미매칭 로고 80곳 추가 · v58: 12-25 수정 5건 — 카페↔디지털 자리 교체·더보기 3칸(키즈·취미·스포츠·카페) 3D 아이콘 타일 통일·미선택 ✓ 버그 수정·스크롤 접기 튕김/진동 수정·종료일 미정 표기 v56 복구·홈 1위 행 연보라 음영 · v57: 12-25 V5.0 전면 개편 — 카테고리 5×2 아이콘 그리드·멀티/접기·필터 초안·추천순·오늘 마감·가격기록 없는 기능 숨김·상세/찜 실행취소·브랜드별 알림 · v56: 12-25 V4.0 A안 2차 전수 재검토 반영 — 카테고리 탭 밑줄·previousVisitAt 세션 고정·일괄 읽음 실행 취소 스냅샷 복원 버그 3건, 홈 tail 마무리 영역(모든 공고 확인 문구·입점 신청 행·정보 기준과 안내 행·맨 위로), partner 페이지, 기간 필터 종료된 할인·행사 유형/초성 전체 행, 검색 결과 브랜드 보기·필터 변경 행, new/read/설정/permission/관심 브랜드 시안 문구, 시트 스와이프 닫기·필터 초안 폐기 확인·포커스 처리 · 브랜드 기준 재적용(후보 5삭제·복원 5곳: DDP디자인스토어·가온동물병원·MMCA 미술가게·서울대 기념품몰·예산꿈빛학교) · v55: 12-25 브랜드 도감에서 브랜드(공식몰)가 아닌 등재 141곳 정리 — 15,582 → 15,441곳, 로고 132개 삭제 · v54: 12-25 브랜드 도감 검색창 X 하나로(네이티브 지우기 숨김) · 알림 탭 문구 최소화(상태만·빈 상태 제목만·버튼 하나) · 퍼피즈(PPZ) 명칭·카테고리 수정 + 카테고리 전수 점검 재분류 · v53: 12-24 브랜드·조사 개수 문구 제거 — 서비스 규모 숫자 대신 '대량의 브랜드' 표현 · v52: 12-24 앱(WebView · SomunApp) 알림 카드 — 웹 푸시 대신 앱 로컬 알림(하루 3번 아침·점심·저녁) 상태·권한 요청 브릿지(window.SomunNotify) 연동 · v51: 12-24 웹 푸시 — 알림 탭 ‘새 세일 알림 받기’ 구독 UI + push/notificationclick 핸들러(push-hub Worker) · v50: 12-24 오늘 종료 연한 빨간 알약 배지 — 목록·간편형·PC 3열·사진형·찜한 할인 · v49: 12-24 기본 글자 크기 축소 — 본문 17→15px·크게 17.5px·아주 크게 20px, 목록 로고 48px·행 높이 72px 로 밀도 개선 · v48: 12-24 V4.0 A안 개편 라이브 배포 — 로고형 목록·브랜드 도감·알림함·설정 개편 + 마감 날짜 한 줄 표기 수정 · v47: 12-24 데일리 갱신 — 바잘·에포니·라이프펫 세일 3건 + 워치리스트 +28곳·신규 로고 13곳 반영 · v46: 12-23 종료일 없는 이벤트성 세일(end_note 「선착순 마감」) 표기 + 데이(THEY) Holiday Big Sale 등재 · v45: 12-23 데일리 갱신 — 워치리스트 +40곳·신규 로고 14곳·세일 3건 반영 · v44: 헤더 로고·저해상도 보정 로고 776곳 보강 반영 + 100K 정방향 로고 캐시 갱신 · v43: PC 레이아웃 정리 + 로고 WebP 전환 + 브랜드 도감 점진 렌더링)

   화면(navigation)은 네트워크 우선, 실패하면 캐시된 index.html.
   데이터(brands.json 등 .json)도 네트워크 우선 — 데일리 갱신이 캐시에 가리지 않게 한다.
   4xx·5xx 오류 응답은 캐시에 넣지 않고, 캐시가 있으면 그걸 돌려준다.
   https 배포 시에만 등록된다(build.py 의 index.html 참고).
   푸시 페이로드: push-hub Worker 가 보낸 {title, body?, url?, tag?} JSON. */
const CACHE = "somun-v76";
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
  "./categories.webp",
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
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((cache) => cache.put("./index.html", copy));
            return res;
          }
          return caches.match("./index.html").then((hit) => hit || res);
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
            if (res && res.ok) {
              const copy = res.clone();
              caches.open(CACHE).then((cache) => cache.put(req, copy));
              return res;
            }
            return hit || res;                    // 오류 응답이면 캐시가 있으면 그걸 우선
          })
          .catch(() => hit);                     // 오프라인이면 마지막 캐시(brands.json 등)
      })
    );
  }
});

/* ───────── 웹 푸시 ───────── */
/* 알림 click 시 열 주소. 기본 배포 주소(somun-kr.pages.dev)로 적힌 링크를
   이 서비스워커의 scope 안 주소로 옮긴다 — arista-network.github.io/somun/ 에서도 ?e=ID 직링크가 그대로 동작한다. */
function pushTargetUrl(raw){
  const scope = new URL(self.registration.scope);
  let u;
  try { u = new URL(raw || "./", scope.href); } catch (_) { return scope.href; }
  if (u.origin === scope.origin) return u.href;
  if ((u.protocol === "https:" || u.protocol === "http:") && (u.pathname === "/" || u.pathname === "/index.html")){
    return scope.href + (u.search || "") + (u.hash || "");
  }
  return u.href;
}

self.addEventListener("push", (event) => {
  let d = {};
  try { d = event.data ? event.data.json() : {}; } catch (_) { try { d = { body: event.data ? event.data.text() : "" }; } catch (__) { d = {}; } }
  if (!d || typeof d !== "object") d = {};
  const opts = {
    body: d.body || "",
    icon: "./icons/icon-192.png",
    badge: "./icons/icon-192.png",
    data: { url: d.url || "./" }
  };
  if (d.tag) opts.tag = String(d.tag);
  event.waitUntil(self.registration.showNotification(d.title || "소문 새 세일", opts));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = pushTargetUrl(event.notification.data && event.notification.data.url);
  event.waitUntil((async () => {
    const scope = self.registration.scope;
    let all = [];
    try { all = await clients.matchAll({ type: "window", includeUncontrolled: true }); } catch (_) { all = []; }
    for (const c of all){
      if (typeof c.url === "string" && c.url.indexOf(scope) === 0){
        try { if ("navigate" in c) await c.navigate(target); } catch (_) {}
        try { await c.focus(); } catch (_) {}
        return;
      }
    }
    try { await clients.openWindow(target); } catch (_) {}
  })());
});
