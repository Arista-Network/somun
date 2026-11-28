# 소문 (SOMUN)

> 안 알려주던 세일, 여기서만 소문.

브랜드 **공식몰**에서 진행 중인 할인·기획전을 한 화면에 모아 보여주는 모바일 PWA입니다.
중간 수수료 없이 공식몰 직링크로만 연결합니다.

- 서비스: <https://arista-network.github.io/somun/>
- 홈 화면에 추가하면 앱처럼 열립니다(standalone·오프라인 앱 셸).
- 시그니처 컬러: 딥 라벤더 네이비 `#2E294E` + 파스텔 라벤더 `#8B5CF6` + 세일 레드 `#EF4444` (연보라 쿨그레이 배경 `#F6F5FA` · 카드 `#FFFFFF` + `#EAE6F8` 경계)

## 화면

- **홈** — 마감 임박 순 세일 카드. 브랜드, 행사명, 최대 할인율, 조건 태그, D-day, 공식몰 바로가기
- **마감임박** — 3일 안에 끝나는 세일만
- **카테고리** — 패션 · 뷰티 · 라이프 · 잡화 · 가전·디지털 · 키즈·취미
- **찜한 세일** — 하트로 저장(브라우저 localStorage)
- 검색, 카테고리/유형 칩 필터

## 데이터

- `events.json` — 발행 중인 세일 목록(공식몰에서 직접 확인한 값). `as_of`가 기준일입니다.
- 카드의 `공식몰 바로가기`는 상품 상세나 기획전 주소가 아니라 **그 브랜드 공식몰 메인**으로 연결됩니다.
  확인에 쓴 상세 페이지 주소는 `evidence_url`에만 남습니다.
- 할인율은 **품목별 최대치**이고, 재고·쿠폰 조건에 따라 달라질 수 있습니다. 구매 전 공식몰에서 확인하세요.
- `end`가 지난 세일은 매일 자동으로 목록에서 내려갑니다(아카이브 보관).
- `notice`, `check` 필드는 검증 흔적입니다. `check.verdict`가 `blocked`/`error`인 건은 페이지 접근이
  막혀 있었을 뿐 세일이 끝났다는 뜻이 아닙니다.

## 구성

| 파일 | 설명 |
|---|---|
| `index.html` | 앱 셸 (데이터가 안에 심겨 있어 file:// 로도 열림) |
| `manifest.json` | PWA 매니페스트 — 아이콘 192/512, maskable 512, SVG |
| `sw.js` | 서비스 워커 — 화면은 네트워크 우선, 실패 시 캐시 |
| `icons/` | 파스텔 라벤더(#C4B5FD) 바탕 + 딥 라벤더 네이비(#2E294E) 주아체 `소문` + 세일 레드(#EF4444) 점 아이콘 세트 |
| `fonts/` | Pretendard(본문) · Jua(앱 이름) 셀프 호스팅 woff2 |
| `events.json` | 발행 데이터 |

## 갱신

이 저장소의 파일은 운영자의 수집 파이프라인이 매일 다시 만듭니다.
`index.html`·`manifest.json`·`events.json`을 손으로 고치면 다음 갱신에서 덮어써집니다.

- 수집·만료·빌드: `update_daily.py` (기준 문서 `CRAWL_SPEC.md`)
- 빌드: `build.py` — `events.json` → `index.html` + `manifest.json`

## 폰트 라이선스

- **Pretendard** — SIL Open Font License 1.1
- **Jua(주아체)** — SIL Open Font License 1.1, © Woowahan Brothers / Google Fonts

두 폰트 모두 OFL 1.1에 따라 재배포합니다.
