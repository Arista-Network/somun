#!/usr/bin/env python3
"""소문(SOMUN) 일일 갱신 파이프라인.

하루 1회 실행해서 다음을 한다.
  1) 만료 정리 — end < 오늘(KST) 인 세일과 end(종료일)가 없는 세일을 events.json 에서 archive/ 로
     옮긴다(2026-12-20 사용자 지시: "기간이 없는 경우는 사실 빼는 게 맞는 것 같아" — 기간 미표기·상시 세일 금지).
     예외(2026-12-23 사용자 지시): 종료일만 표기되지 않은 이벤트성·시즌 한정 할인행사는 end_note
     (예: "선착순 마감")를 적어 두면 end 가 null 이어도 유지한다. end_note 없는 end-null 레코드는 그대로 내린다.
  1-1) 링크 점검 — 카드 링크(events[].url)는 '그 세일 내용이 실제로 보이는 공식 세일·기획전·이벤트'
     안내 페이지를 쓴다(events[].link_kind = "sale"). 단품 상품 상세 URL 만 금지하고, 그런 페이지가
     없을 때만 공식몰 메인(link_kind = "home")을 쓴다. 상세 URL 이 상품 페이지면 메인으로 되돌리고
     그 주소는 evidence_url 로 보관한다.
  1-2) 플랫폼 딜 — 사용자 지시 예외 소스(유튜버 딜 플랫폼: 스룩페이 제이제이 핫딜 스토어)의
     진행 중 핫딜을 platform_sources.json 의 목록 API(GetGoodsList)로 읽어 events.json 에 upsert 한다.
     sources.json(공식몰 워치리스트)에는 넣지 않는다. CRAWL_SPEC.md 원칙 1·4의 명시 예외.
  2) 공식몰 점검 — 남은 세일의 공식 페이지를 확인해 상태(ok/blocked/ended_suspected)와
     최종 URL 을 events[].check 에 기록한다. 페이지에서 할인 표기(%), 증정·쿠폰·특가가
     하나도 안 보이면 check.discount_seen 을 비우고 log.no_discount 에 올린다(원칙 2).
     같은 페이지 본문에서 기간(종료일·~M.D·M월 D일까지 등)이 보이는지는 check.period_seen 에
     남기고, 안 보이면 log.no_period 에 올린다(배너 이미지 안에만 있는 경우가 많아 자동 삭제는
     하지 않고 검토 대상으로만 남긴다).
     차단·타임아웃만으로는 지우지 않는다.
  3) 신규 후보 — (a) sources.json 의 세일 페이지에서 공식 도메인 안의 세일 링크를 뽑고,
     (b) 워치리스트 밖의 새 세일을 뉴스 RSS·커뮤니티에서 찾아 candidates/ 에 쌓는다.
     기본은 후보 저장만이고, --auto-add 면 (a) 후보 중 점수 3점 이상이면서 **종료일이 명시된**
     기간 한정 세일만 자동 반영한다(종료일 미확인·상시·단순 쿠폰팩/신규가입 쿠폰 제외).
     (b) 는 공식몰 주소 확인 전 단서라 자동 반영하지 않는다.
     워치리스트가 커지면 (a) 를 --scan-chunk K/N 으로 나눠 돌리고 --finalize 로 병합한다.
  4) 빌드 — build.py 로 index.html · manifest.json · sw.js 를 다시 만든다.
  5) 배포 — --push 면 배포 저장소(somun-site)로 동기화하고 커밋·푸시한다.

기준 문서: CRAWL_SPEC.md
사용법:
  python3 update_daily.py --dry-run            # 판정만(파일 안 씀)
  python3 update_daily.py --apply              # 갱신 + 빌드
  python3 update_daily.py --apply --push       # 갱신 + 빌드 + 커밋·푸시

워치리스트가 1,400곳을 넘어 전 구간을 한 번에 훑으면 쉘 1회 300초 제한에 걸린다.
새벽 배치(04:30)는 청크로 나눠 돌린다 — 각 호출이 300초 안에 끝난다.

  # 1) 워치리스트를 N등분해 한 구간씩 스캔 (후보만 .tmp/chunk-YYYY-MM-DD-K.json 에 쌓임)
  python3 update_daily.py --scan-chunk 1/3 --apply
  python3 update_daily.py --scan-chunk 2/3 --apply
  python3 update_daily.py --scan-chunk 3/3 --apply
  # 2) 청크 병합 + 만료·링크 점검·공식몰 점검·뉴스 발굴·빌드·배포를 한 번에
  python3 update_daily.py --finalize --merge-chunks 3 --apply --push --deploy-dir ../somun-site

  # 한 구간이 300초를 넘을 것 같으면 --time-budget(기본 240초)에서 끊고 남은 소스를 기록한다.
  # 같은 --scan-chunk 명령을 다시 실행하면 그 남은 소스부터 이어서 스캔한다.
  python3 update_daily.py --scan-chunk 3/3 --apply --time-budget 200
"""
from __future__ import annotations

import argparse
import difflib
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))

EVENTS = HERE / "events.json"
ARCHIVE = HERE / "archive" / "events_archive.json"
SOURCES = HERE / "sources.json"
CANDIDATES_DIR = HERE / "candidates"
REVIEW_DIR = HERE / "review"
LOGS_DIR = HERE / "logs"

DEFAULT_DEPLOY = Path("../somun-site")
SITE_FILES = ("index.html", "manifest.json", "sw.js", "robots.txt", "sitemap.xml", "og-image.png",
              "brands.json")
SITE_DIRS = ("icons", "fonts")

UA = (
    "Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.6",
}
TIMEOUT = 12
WORKERS = 6

# 봇 차단으로 보는 응답 코드. requests 가 이 코드를 주면 아래 폴백을 차례로 시도한다.
# 418 은 Akamai·Imperva 계열이 봇에게 돌려주는 신호(2026-12-07 언더아머 실측).
BLOCK_CODES = (401, 403, 418, 429)
# 1차 폴백: curl 의 HTTP/2 + 브라우저(navigation) 헤더. requests 의 HTTP/1.1 기본 헤더로
# 막는 Akamai·Cloudflare 계열 WAF 를 상당수 통과한다(2026-12-07 추가).
CURL_BIN = shutil.which("curl")
BROWSER_FETCH_HEADERS = {
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
               "image/webp,*/*;q=0.8"),
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.6",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
    "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"',
    "sec-ch-ua-mobile": "?1",
    "sec-ch-ua-platform": '"Android"',
}
# 2차 폴백: JS 챌린지(_abck 등)로 curl 도 막히는 곳은 렌더링 프록시의 본문 텍스트만 받아 판정한다.
# 공개 페이지만 읽고, 결과에는 via="reader" 로 남긴다. --no-reader 로 끌 수 있다.
READER_PREFIX = "https://r.jina.ai/"

# 페이지가 "이 행사는 끝났다"고 분명히 말하는 문구만. 목록 페이지의 지난 행사 문구와
# 섞이므로 이 판정은 자동 삭제가 아니라 검토 큐(review/)로만 보낸다.
END_MARKERS = (
    "이벤트가 종료되었습니다",
    "이벤트가 종료 되었습니다",
    "이벤트 종료 안내",
    "종료된 이벤트입니다",
    "본 이벤트는 종료",
    "행사가 종료되었습니다",
    "행사 기간이 종료",
    "판매가 종료되었습니다",
    "이벤트 기간이 종료",
    "event has ended",
)
SALE_WORDS = ("세일", "할인", "특가", "기획전", "블프", "블랙프라이데이", "이벤트",
              "sale", "event", "deal", "campaign", "blackfriday")
NAV_WORDS = ("로그인", "회원가입", "장바구니", "고객센터", "배송", "교환", "반품",
             "매장", "about", "이용약관", "개인정보", "공지", "faq", "브랜드관")

PCT_RE = re.compile(r"(\d{1,3})\s*%")
# 페이지 본문에서 '실제 할인 사실'을 보여주는 표기. 원칙 2(확인한 것만 쓴다)를 코드로 강제한다.
DISCOUNT_RE = re.compile(
    r"(최대\s*\d{1,3}\s*%|UP\s*TO\s*\d{1,3}\s*%|~\s*\d{1,3}\s*%|\d{1,3}\s*%\s*(?:OFF|할인)?|"
    r"\d{1,3}\s*%\s*SALE|증정|쿠폰|특가|할인가)",
    re.I,
)
PERIOD_RE = re.compile(
    r"(\d{2,4})[.\-/](\d{1,2})[.\-/](\d{1,2})\s*[~\-–]\s*(\d{2,4})?[.\-/]?(\d{1,2})[.\-/](\d{1,2})"
)
# 페이지 본문에서 보이는 '기간' 표기(기간 한정 확인용 — check.period_seen).
PERIOD_TEXT_RE = re.compile(
    r"(?:20\d{2}\s*[.\-/]\s*)?\d{1,2}\s*[./]\s*\d{1,2}\s*\(?[월화수목금토일]?\)?\s*(?:[~\-–—]|부터)\s*"
    r"(?:20\d{2}\s*[.\-/]\s*)?\d{1,2}\s*[./]\s*\d{1,2}"
    r"|20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}\s*[~\-–—]?\s*(?:20\d{2}\s*[.\-/]\s*)?\d{1,2}\s*[.\-/]\s*\d{1,2}"
    r"|\d{1,2}\s*월\s*\d{1,2}\s*일\s*(?:[~\-–—]|까지|부터)"
    r"|(?:~|까지|종료까지|마감)\s*(?:20\d{2}\s*[.\-/]\s*)?\d{1,2}\s*[./]\s*\d{1,2}"
    r"|20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}"
    r"|\d{1,2}\s*월\s*한정|단\s*\d+\s*일|D-\s*\d+"
)
# 단순 회원 쿠폰팩·신규가입 쿠폰만 있는 홍보인지 가릅니다(2026-12-20 사용자 지시).
COUPON_PACK_RE = re.compile(r"(쿠폰\s*팩|쿠폰팩|신규\s*가입|신규\s*회원|웰컴|가입\s*쿠폰|회원가입\s*쿠폰|쿠폰\s*증정)")
FULL_DATE_RE = re.compile(r"(20\d{2})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})")
MD_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[./]\s*(\d{1,2})(?!\d)")
KR_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일")
TAG_RE = re.compile(r"<[^>]+>")
ANCHOR_RE = re.compile(r"<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
HREF_RE = re.compile(r"<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)(?:</a>|$)", re.I | re.S)
BRACKET_RE = re.compile(r"[\[\(【]([^\]\)】]{2,20})[\]\)】]")
MALL_RE = re.compile(r"([가-힣A-Za-z0-9&\.]{2,20})\s*(?:공식몰|자사몰|공식 온라인몰|공식온라인몰)")
GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?hl=ko&gl=KR&ceid=KR:ko&q={q}"


# ───────────────────────────── 공용 ─────────────────────────────
def now_kst() -> datetime:
    return datetime.now(KST)


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", TAG_RE.sub(" ", html))


def plain(s: str) -> str:
    s = TAG_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


# ────────────────────── 링크 규칙(카드 링크 = 세일 안내 페이지 우선) ──────────────────────
def home_of(source: dict) -> str | None:
    """sources.json 한 곳의 공식몰 메인 주소. home 이 없으면 sale_page 의 첫 화면을 쓴다."""
    home = (source.get("home") or "").strip()
    if home:
        return home
    p = urlparse(source.get("sale_page") or "")
    if p.scheme and p.netloc:
        return f"{p.scheme}://{p.netloc}/"
    return None


def homes_by_id(sources: list[dict]) -> dict[str, str]:
    out = {}
    for s in sources:
        h = home_of(s)
        if h:
            out[s["id"]] = h
    return out


def home_for_event(event: dict, homes: dict[str, str]) -> str | None:
    """이벤트 id → 브랜드 메인. 한 브랜드에 행사가 여러 개면 id 에 -2 가 붙으므로 접두로도 찾는다."""
    if homes.get(event.get("id")):
        return homes[event["id"]]
    base = re.sub(r"-\d+$", "", event.get("id") or "")
    return homes.get(base)


# 단품 상품 상세로 보는 경로. cafe24 의 project.html(기획전)·list.html(카테고리)은 제외한다.
PRODUCT_PATTERNS = (
    re.compile(r"/product/(?!list\.html|project\.html|project[^/?]*_event[^/?]*\.html)[^/?]+\.html", re.I),
    re.compile(r"/product/detail\.html", re.I),
    re.compile(r"/goods/goods_view\.php", re.I),
    re.compile(r"/shop/item\.php", re.I),
    re.compile(r"/products/[\w-]+$", re.I),
)


def looks_like_product_detail(url: str) -> bool:
    """카드 링크로 쓰면 안 되는 단품 상품 상세 주소인가."""
    path = urlparse(url or "").path or ""
    return any(rx.search(path) for rx in PRODUCT_PATTERNS)


def same_page(a: str, b: str) -> bool:
    pa, pb = urlparse(a or ""), urlparse(b or "")
    return (pa.netloc or "").lower() == (pb.netloc or "").lower() \
        and (pa.path or "/").rstrip("/") == (pb.path or "/").rstrip("/")


def apply_link_policy(events: list[dict], homes: dict[str, str]) -> list[dict]:
    """카드 링크 규칙(1-4).

    세일·기획전·이벤트·세일 카테고리 안내 페이지는 그대로 둔다(link_kind="sale").
    금지되는 것은 단품 상품 상세 URL 뿐이고, 그때만 공식몰 메인으로 되돌린다(link_kind="home").
    별도 세일 페이지가 없는 브랜드는 메인을 쓴다. 이미 정한 링크를 매일 메인으로 덮어쓰지 않는다.
    """
    changed = []
    for e in events:
        home = home_for_event(e, homes)
        url = (e.get("url") or "").strip()
        if not url:
            if home:
                e["url"] = home
                e["link_kind"] = "home"
                changed.append({"id": e["id"], "brand": e["brand"], "to": home,
                                "reason": "카드 링크 없음 → 공식몰 메인"})
            continue
        if looks_like_product_detail(url):
            if e.get("evidence_url") != url:
                e["evidence_url"] = url  # 근거로만 보관
            if home and not same_page(url, home):
                e["url"] = home
                e["link_kind"] = "home"
                changed.append({"id": e["id"], "brand": e["brand"], "to": home,
                                "reason": "단품 상품 상세 URL → 공식몰 메인"})
            else:
                e["link_kind"] = "home"
            continue
        e["link_kind"] = "home" if (home and same_page(url, home)) else "sale"
    return changed


# ───────────────────────── 1) 만료 정리 ─────────────────────────
def expire(events: list[dict], today: date) -> tuple[list[dict], list[dict]]:
    """유지할 세일과 내릴 세일을 가른다.

    2026-12-20 사용자 지시: 명시적 종료일(end)이 확인된 기간 한정 세일만 유지한다.
      - end < 오늘  → archive_reason="end_date_passed"
      - end 없음/형식 오류 → archive_reason="no_end_date" (기간 미표기·상시 세일)
    2026-12-23 사용자 지시 예외: 공식몰 배너에서 할인은 확인되지만 종료일만 표기되지 않은
      이벤트성·시즌 한정 할인행사는 end_note(예: "선착순 마감")를 적어 두면 end=null 이어도 유지한다.
      end_note 가 없는 end-null 레코드는 지금처럼 no_end_date 로 내린다.
    """
    kept, moved = [], []
    for e in events:
        end = e.get("end")
        if not end:
            if (e.get("end_note") or "").strip():
                kept.append(e)     # 2026-12-23 예외 — 종료일 대신 end_note 표기(이벤트성 세일)
                continue
            rec = dict(e)
            rec["_archive_reason"] = "no_end_date"
            moved.append(rec)
            continue
        try:
            end_d = date.fromisoformat(end)
        except ValueError:
            e.setdefault("check", {})["note"] = f"end 값 형식 오류: {end!r}"
            rec = dict(e)
            rec["_archive_reason"] = "no_end_date"
            moved.append(rec)
            continue
        if end_d < today:
            rec = dict(e)
            rec["_archive_reason"] = "end_date_passed"
            moved.append(rec)
            continue
        kept.append(e)
    return kept, moved


def archive_events(archive: dict, moved: list[dict], today: date) -> int:
    """아카이브에 옮겨 담는다(같은 id·같은 종료일은 한 번만). 삭제가 아니라 이동."""
    store = archive.setdefault("events", [])
    seen = {(e.get("id"), e.get("end")) for e in store}
    added = 0
    for e in moved:
        key = (e.get("id"), e.get("end"))
        if key in seen:
            continue
        rec = dict(e)
        reason = rec.pop("_archive_reason", None) or "end_date_passed"
        rec["archived_at"] = now_kst().isoformat(timespec="seconds")
        rec["archive_reason"] = reason
        store.append(rec)
        seen.add(key)
        added += 1
    archive["updated_at"] = now_kst().isoformat(timespec="seconds")
    return added


# ───────────── 1-2) 유튜버 딜 스토어(플랫폼 예외 소스) 동기화 ─────────────
# 2026-12-18 사용자 지시로 편입한 유튜버 딜 플랫폼(스룩페이 제이제이 핫딜)만을 위한 예외 소스.
# sources.json(공식몰 워치리스트)에는 넣지 않고 platform_sources.json 으로 따로 둔다.
# 원칙 1(공식몰만)과 4(단품 상세 금지)의 명시 예외다 — 이 스토어의 /Detail/{mg_code} 핫딜 페이지가 카드 링크가 된다.
PLATFORM_SOURCES = HERE / "platform_sources.json"


def _platform_norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def match_platform_brand(name: str, sources: list[dict]) -> dict | None:
    """딜 상품명(mg_name)과 sources.json 브랜드를 맞춘다. 앞부분 일치를 먼저, 그다음 포함 일치. 긴 이름 우선."""
    n = _platform_norm(name)
    if not n:
        return None
    best, best_len = None, 0
    for prefix_only in (True, False):
        for s in sources:
            for key in ("brand", "brand_en"):
                b = _platform_norm(s.get(key) or "")
                if len(b) < 2:
                    continue
                hit = n.startswith(b) if prefix_only else b in n
                if hit and len(b) > best_len:
                    best, best_len = s, len(b)
        if best:
            return best
    return None


def _store_dt(value) -> datetime | None:
    """스룩페이 API 시각 문자열(예 2026-12-26T00:00:00, KST)을 datetime 으로."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=KST)


def _sale_end_date(end_dt: datetime) -> str:
    """종료 시각이 00:00 이면 그날 0시에 끝나는 것 — 마지막 판매일(전날)을 end 로 적는다(3-4 기간 규칙)."""
    if end_dt.hour == 0 and end_dt.minute == 0:
        return (end_dt.date() - timedelta(days=1)).isoformat()
    return end_dt.date().isoformat()


def _platform_post(session, url: str, data: dict, referer: str = ""):
    headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
    }
    if referer:
        headers["Referer"] = referer
    return session.post(url, data=data, headers=headers, timeout=TIMEOUT, allow_redirects=True)


def _platform_detail(session, ps: dict, mg_code: str) -> dict | None:
    """딜 상세 API(GetGoods) — 옵션·구성 요약용. 실패해도 목록 정보만으로 카드를 만든다."""
    api = ps.get("detail_api") or ""
    if not api:
        return None
    referer = (ps.get("store_url") or "").rstrip("/") + "/Category/" + str(ps.get("category_active") or "")
    try:
        r = _platform_post(session, api, {"mg_code": mg_code}, referer)
        if r.status_code != 200:
            return None
        d = r.json()
        if not isinstance(d, dict) or d.get("code") != "success":
            return None
        gl = ((d.get("data") or {}).get("goods_list") or [])
        return gl[0] if gl else None
    except Exception:
        return None


def _platform_detail_summary(goods: dict | None) -> dict:
    """상세 응답에서 옵션 그룹·개수·가격대를 뽑는다."""
    out = {"groups": [], "options": 0, "addons": 0, "min": None, "max": None}
    if not goods:
        return out
    for grp in goods.get("option") or []:
        for it in grp.get("data") or []:
            if it.get("is_invisible"):
                continue
            if grp.get("type") == "option_addition":
                out["addons"] += 1
            else:
                out["options"] += 1
                gname = str(it.get("value1") or it.get("value") or "").strip()
                if gname and gname not in out["groups"]:
                    out["groups"].append(gname)
            p = it.get("price")
            if isinstance(p, (int, float)) and p > 0:
                p = int(p)
                out["min"] = p if out["min"] is None else min(out["min"], p)
                out["max"] = p if out["max"] is None else max(out["max"], p)
    return out


def _platform_event(g: dict, goods: dict | None, ps: dict, src: dict, today: date) -> dict:
    """GetGoodsList 항목 1건 → events.json 레코드(work/srookpay_1218.md 4-4 매핑)."""
    code = str(g.get("mg_code") or "")
    mg_name = str(g.get("mg_name") or "").strip()
    price = int(g.get("mg_price") or 0)
    display = int(g.get("mg_display_price") or 0)
    pct = max(0, 100 - round(price / display * 100)) if display > 0 and price > 0 else 0
    sdt = _store_dt(g.get("mg_sales_period_start"))
    edt = _store_dt(g.get("mg_sales_period_end"))
    start_date = sdt.date().isoformat()
    end_date = _sale_end_date(edt)
    start_raw = str(g.get("mg_sales_period_start") or "").replace("T", " ")[:16]
    end_raw = str(g.get("mg_sales_period_end") or "").replace("T", " ")[:16]
    period_txt = f"{start_raw} ~ {end_raw}"
    ps_name = ps.get("name") or "핫딜"
    store = ps.get("store") or "스룩페이"
    store_path = re.sub(r"^https?://", "", (ps.get("store_url") or "")).rstrip("/")
    seller = ps.get("seller") or ""
    ds = _platform_detail_summary(goods)
    url = (ps.get("detail_url_tpl") or "").format(mg_code=code)

    parts = [f"{mg_name}({ps_name}·{store})"]
    if ds["options"]:
        grp_txt = "/".join(ds["groups"][:4])
        parts.append(f"{grp_txt} 등 {ds['options']}개 옵션" if grp_txt else f"{ds['options']}개 옵션")
    if display > price > 0:
        parts.append(f"대표 {display:,}→{price:,}원({pct}%)")
    elif price:
        parts.append(f"판매가 {price:,}원")
    if ds["min"] is not None and ds["max"] is not None:
        parts.append(f"옵션가 {ds['min']:,}~{ds['max']:,}원" if ds["min"] != ds["max"]
                     else f"옵션가 {ds['min']:,}원")
    parts.append(period_txt)

    end_d = date.fromisoformat(end_date)
    tags = [ps_name, f"{pct}%" if pct > 0 else "핫딜", f"~{end_d.month}/{end_d.day}"]
    price_txt = (f"{display:,}→{price:,}원({pct}%)" if display > price > 0 else f"판매가 {price:,}원")
    evidence = (f"{store_path} 핫딜 진행중 상품 — {mg_name} {price_txt}, 판매기간 {period_txt} "
                f"({today.isoformat()} GetGoodsList API 확인" + (f", 판매자 {seller}" if seller else "") + ")")
    found_via = (f"{ps_name} 스토어({store_path}) GetGoodsList API(cateno={ps.get('category_active')})"
                 + (" → GetGoods 확인" if goods else ""))
    return {
        "brand": src.get("brand") or "",
        "brand_en": src.get("brand_en") or (src.get("brand") or "").upper(),
        "category": src.get("category") or "라이프",
        "types": ["핫딜"],
        "title": f"{mg_name} — {ps_name}",
        "benefit": f"{pct}%" if pct > 0 else "핫딜",
        "benefit_detail": " · ".join(parts),
        "tags": tags,
        "start": start_date,
        "end": end_date,
        "url": url,
        "link_kind": "sale",
        "evidence_url": url,
        "note_link": ps.get("note_link") or f"{ps_name} 스토어 핫딜 상품 페이지(유튜버 딜 플랫폼 예외 소스)",
        "found_via": found_via,
        "evidence": evidence,
        "note": ps.get("note") or f"유튜버 딜 플랫폼({store}) 소스 — 소문 원칙(공식몰만)의 사용자 지시 예외",
        "platform": ps.get("platform") or ps.get("id"),
        "goods_code": code,
        "short_url": g.get("mg_surl_goods") or (goods or {}).get("short_url") or "",
    }


def sync_platform_deals(events: list[dict], today: date, apply: bool, sources: list[dict],
                        offline: bool = False) -> dict:
    """유튜버 딜 스토어(platform_sources.json)의 진행 중 핫딜을 events 에 upsert 한다.

    - `--offline` 이거나 드라이런(apply=False)이면 네트워크를 건드리지 않는다.
    - `mg_status == "2"` · 판매기간 내(now) · `mg_stock_num > 0` 인 딜만 반영한다.
    - 종료 시각이 00:00 이면 마지막 판매일(전날)을 end 로 쓴다.
    - 통신 실패 시 기존 이벤트를 지우지 않는다(차단≠종료 원칙). API 성공 응답에서 사라진 기존 딜은
      지우지 않고 note 에 '목록에서 사라짐'만 남긴다(다음 공식몰 점검에서 판정).
    """
    summary = {"platform_synced": 0, "platform_added": [], "platform_updated": [],
               "platform_errors": [], "platform_missing": []}
    psrcs = (read_json(PLATFORM_SOURCES, {}) or {}).get("sources") or []
    if not psrcs:
        return summary
    if offline or not apply:
        print(f"[1-2] 플랫폼 딜 — 건너뜀({'--offline' if offline else '드라이런'})")
        return summary
    import requests
    session = make_session()
    now = now_kst()
    for ps in psrcs:
        list_api = ps.get("list_api") or ""
        if not list_api:
            continue
        ps_name = ps.get("name") or ps.get("id") or "플랫폼"
        pl = ps.get("platform") or ps.get("id")
        cateno = ps.get("category_active") or 0
        referer = (ps.get("store_url") or "").rstrip("/") + f"/Category/{cateno}"
        try:
            resp = _platform_post(session, list_api, {
                "page": 1, "pagesize": 50, "keyword": "",
                "cateno": cateno, "mg_code_list": "", "sort": "edit_date",
            }, referer)
            doc = resp.json()
            if resp.status_code != 200 or not isinstance(doc, dict) or doc.get("code") != "success":
                raise ValueError(f"HTTP {resp.status_code} code={doc.get('code') if isinstance(doc, dict) else '?'}")
        except (requests.RequestException, ValueError) as exc:
            msg = f"{ps_name} 목록 API 오류: {type(exc).__name__}: {str(exc)[:140]}"
            summary["platform_errors"].append(msg)
            print(f"[1-2] 플랫폼 딜 — {msg}")
            continue

        deals = doc.get("data") or []
        active_codes: set[str] = set()
        added_before, updated_before = len(summary["platform_added"]), len(summary["platform_updated"])
        for g in deals:
            code = str(g.get("mg_code") or "")
            if not code or str(g.get("mg_status")) != "2":
                continue
            try:
                if g.get("mg_stock_num") is not None and int(g.get("mg_stock_num")) <= 0:
                    continue
            except (TypeError, ValueError):
                continue
            sdt = _store_dt(g.get("mg_sales_period_start"))
            edt = _store_dt(g.get("mg_sales_period_end"))
            if not sdt or not edt or not (sdt <= now < edt):
                continue
            mg_name = str(g.get("mg_name") or "").strip()
            src = match_platform_brand(mg_name, sources)
            if not src:
                msg = f"{ps_name} 브랜드 매칭 실패: {mg_name} ({code})"
                summary["platform_errors"].append(msg)
                print(f"      ! {msg}")
                continue
            active_codes.add(code)
            goods = _platform_detail(session, ps, code)
            rec = _platform_event(g, goods, ps, src, today)
            existing = next((e for e in events
                             if e.get("platform") == pl and e.get("goods_code") == code), None)
            if existing is None:
                existing = next((e for e in events
                                 if (e.get("url") or "").rstrip("/") == rec["url"].rstrip("/")), None)
            if existing is None:
                base_id = src.get("id") or re.sub(r"[^a-z0-9]+", "-", ps.get("id") or "platform").strip("-")
                have = {e.get("id") for e in events}
                eid, n = base_id, 2
                while eid in have:
                    eid, n = f"{base_id}-{n}", n + 1
                rec = {"id": eid, "first_seen": today.isoformat(), **rec}
                events.append(rec)
                summary["platform_added"].append(eid)
            else:
                keep_id = existing.get("id")
                keep_first = existing.get("first_seen")
                keep_check = existing.get("check")
                existing.update(rec)
                existing["id"] = keep_id
                if keep_first:
                    existing["first_seen"] = keep_first
                if keep_check is not None:
                    existing["check"] = keep_check
                existing.pop("platform_missing", None)
                if existing["id"] not in summary["platform_updated"]:
                    summary["platform_updated"].append(existing["id"])
        summary["platform_synced"] += len(active_codes)

        # API 성공 응답에 더 이상 없는 기존 플랫폼 딜 — 지우지 말고 표시만 남긴다.
        missing_before = len(summary["platform_missing"])
        for e in events:
            if e.get("platform") != pl or e.get("goods_code") in active_codes:
                continue
            end = e.get("end")
            if end:
                try:
                    if date.fromisoformat(end) < today:
                        continue
                except ValueError:
                    pass
            e["platform_missing"] = today.isoformat()
            note = e.get("note") or ""
            if "목록에서 사라짐" not in note:
                e["note"] = (note + " · " if note else "") + "목록에서 사라짐(API 진행 목록에 없음) — 종료 여부 확인 필요"
            if e.get("id") not in summary["platform_missing"]:
                summary["platform_missing"].append(e.get("id"))
        print(f"[1-2] 플랫폼 딜 — {ps_name}: 진행 {len(active_codes)}건 · "
              f"추가 {len(summary['platform_added']) - added_before} · "
              f"갱신 {len(summary['platform_updated']) - updated_before} · "
              f"사라짐 {len(summary['platform_missing']) - missing_before} · "
              f"오류 {len(summary['platform_errors'])}")
    return summary


# ───────────────────────── 2) 공식몰 점검 ─────────────────────────
def make_session():
    import requests
    from requests.adapters import HTTPAdapter

    s = requests.Session()
    s.headers.update(HEADERS)
    s.mount("https://", HTTPAdapter(max_retries=0, pool_maxsize=WORKERS * 2))
    return s


def fetch(session, url: str):
    return session.get(url, timeout=TIMEOUT, allow_redirects=True)


class FetchedPage:
    """requests 응답과 폴백 응답을 같은 모양(status_code·url·content·text)으로 다루는 얇은 래퍼."""

    def __init__(self, status_code, url, content=b"", headers=None, via="requests",
                 rendered=False, note=""):
        self.status_code = status_code
        self.url = url
        self.content = content or b""
        self.headers = headers or {}
        self.via = via
        self.rendered = rendered
        self.note = note

    @property
    def text(self) -> str:
        enc = "utf-8"
        m = re.search(r"charset=([\w-]+)", (self.headers.get("content-type") or "").lower())
        if m:
            enc = m.group(1)
        try:
            return self.content.decode(enc, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    @classmethod
    def of(cls, resp, via: str = "requests") -> "FetchedPage":
        """requests 응답을 같은 모양으로 감싼다(헤더는 dict 로 복사)."""
        return cls(resp.status_code, resp.url, resp.content or b"",
                   dict(resp.headers or {}), via=via)


def curl_get(url: str, timeout: int | None = None, http2: bool = True) -> FetchedPage | None:
    """curl + 브라우저 헤더로 1회 재조회한다. 실행할 수 없으면 None."""
    if not CURL_BIN:
        return None
    timeout = timeout or (TIMEOUT + 8)
    with tempfile.TemporaryDirectory(prefix="somun-curl-") as td:
        body = Path(td) / "body"
        cmd = [CURL_BIN, "-sL", "--http2" if http2 else "--http1.1", "--compressed",
               "--max-time", str(timeout),
               "-A", UA, "-o", str(body), "-w", "%{http_code}\n%{url_effective}"]
        for k, v in BROWSER_FETCH_HEADERS.items():
            cmd += ["-H", f"{k}: {v}"]
        cmd.append(url)
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 15)
        except (subprocess.TimeoutExpired, OSError):
            return None
        lines = (p.stdout or "").strip().splitlines()
        if len(lines) < 2:
            return None
        try:
            code = int(lines[0].strip())
        except ValueError:
            return None
        if code <= 0:
            return None
        effective = lines[1].strip() or url
        content = body.read_bytes() if body.is_file() else b""
        return FetchedPage(code, effective, content, via="curl-http2" if http2 else "curl-http1",
                           note=f"requests 차단 → curl HTTP/2 재조회 {code}" if http2
                           else f"requests 차단 → curl HTTP/1.1 재조회 {code}")


def reader_get(url: str, timeout: int | None = None) -> FetchedPage | None:
    """렌더링 프록시에서 본문 텍스트만 받아온다. JS 챌린지로 curl 까지 막힌 곳의 마지막 수단."""
    import requests

    timeout = timeout or (TIMEOUT + 20)
    try:
        r = requests.get(READER_PREFIX + url, timeout=timeout,
                         headers={"User-Agent": UA, "Accept": "text/plain",
                                  "Accept-Language": "ko-KR,ko;q=0.9"})
    except requests.RequestException:
        return None
    if r.status_code != 200 or not r.content:
        return None
    return FetchedPage(200, url, r.content,
                       {"content-type": "text/plain; charset=utf-8"},
                       via="reader", rendered=True,
                       note="렌더링 텍스트 폴백으로 확인(HTTP 200)")


def fetch_with_fallback(session, url: str, allow_reader: bool = True) -> FetchedPage:
    """점검용 조회: requests → (봇 차단 코드) curl HTTP/2 → (그래도 차단) 렌더링 텍스트.

    차단은 세일 종료가 아니다. 최대한 실제 페이지를 읽어 판정하고, 끝까지 막히면 마지막
    차단 응답을 그대로 돌려줘 judge 가 blocked 로 기록하게 한다.
    """
    resp = fetch(session, url)
    if resp.status_code not in BLOCK_CODES:
        return FetchedPage.of(resp)
    second = curl_get(url)
    if second is None:
        # HTTP/2 자체가 거부되는 서버도 있다. 프로토콜만 내려서 한 번 더.
        second = curl_get(url, http2=False)
    if second is not None and second.status_code not in BLOCK_CODES:
        return second
    if allow_reader:
        third = reader_get(url)
        if third is not None:
            third.note = (
                f"requests HTTP {resp.status_code}"
                f" · curl {second.status_code if second else '실패'}"
                " → 렌더링 텍스트 폴백 200")
            return third
    first = FetchedPage.of(resp)
    first.note = (f"requests·curl 폴백 모두 차단(HTTP {resp.status_code})"
                  + (" · 렌더링 폴백 실패" if allow_reader else " · 렌더링 폴백 꺼짐"))
    return first


def discount_evidence(text: str, limit: int = 3) -> list[str]:
    """페이지 본문에서 할인 사실을 보여주는 문구를 추린다(비면 '할인 미확인')."""
    out, seen = [], set()
    for m in DISCOUNT_RE.finditer(text or ""):
        s = re.sub(r"\s+", " ", m.group(1)).strip()
        if s in seen:
            continue
        seen.add(s)
        out.append(s)
        if len(out) >= limit:
            break
    return out


def period_evidence(text: str, limit: int = 3) -> list[str]:
    """페이지 본문에서 기간(종료일) 표기를 추린다(비면 '기간 미확인' — 배너 이미지 안에만 있을 수 있음)."""
    out, seen = [], set()
    for m in PERIOD_TEXT_RE.finditer(text or ""):
        s = re.sub(r"\s+", " ", m.group(0)).strip()
        if s in seen or len(s) < 3:
            continue
        seen.add(s)
        out.append(s)
        if len(out) >= limit:
            break
    return out


def coupon_pack_only(text: str) -> bool:
    """단순 회원 쿠폰팩·신규가입/웰컴 쿠폰만 있는 문구인가(실제 상품 할인 없음)."""
    t = text or ""
    if not COUPON_PACK_RE.search(t) and "쿠폰" not in t:
        return False
    # 쿠폰 문구 옆에 붙은 '할인·세일'은 쿠폰 혜택이므로, 쿠폰과 무관한 할인·세일·특가가 따로 있을 때만 세일로 본다.
    for m in re.finditer(r"(세일|할인|특가|핫딜|기획전|SALE|OFF|1\s*\+\s*1)", t, re.I):
        if "쿠폰" in t[max(0, m.start() - 14):m.end() + 14]:
            continue
        return False
    return True


def parse_period_end(text: str, today: date) -> date | None:
    """텍스트에 적힌 기간의 마지막 날짜를 종료일로 본다. 날짜가 없거나 잘못됐으면 None."""
    t = text or ""
    found: list[tuple[int, tuple[int | None, int, int]]] = []
    # 24/01/02 처럼 두 자리 연도로 적힌 날짜(20~29년만) — 2자리 연도 힌트로 쓴다.
    for m in list(re.finditer(r"(?<!\d)(\d{2})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{1,2})(?!\d)", t)):
        if int(m.group(1)) >= 20:
            found.append((m.start(), (2000 + int(m.group(1)), int(m.group(2)), int(m.group(3)))))
            t = t[:m.start()] + " " * len(m.group(0)) + t[m.end():]
    for m in FULL_DATE_RE.finditer(t):
        found.append((m.start(), (int(m.group(1)), int(m.group(2)), int(m.group(3)))))
    t2 = FULL_DATE_RE.sub(lambda m: " " * len(m.group(0)), t)
    for rx in (MD_DATE_RE, KR_DATE_RE):
        for m in rx.finditer(t2):
            found.append((m.start(), (None, int(m.group(1)), int(m.group(2)))))
        t2 = rx.sub(lambda m: " " * len(m.group(0)), t2)
    years = [y for _, (y, _, _) in found if y]
    year_hint = max(years) if years else None
    for _, (y, mo, d) in sorted(found, key=lambda x: x[0], reverse=True):
        try:
            if y is None:
                if year_hint is not None:
                    cand = date(year_hint, mo, d)
                else:
                    cand = date(today.year, mo, d)
                    if (today - cand).days > 1:   # 지난 날짜면 내년으로 — 단, 연말에 적힌 내년 1월 마감(1.4 등)만
                        cand = date(today.year + 1, mo, d)
                        if (cand - today).days > 92:
                            continue   # 오래된 글의 지난 날짜(예: 5/16~5/22)는 버린다
            else:
                cand = date(y, mo, d)
        except ValueError:
            continue
        return cand
    return None


def judge(resp, original_url: str, via: str | None = None) -> dict:
    """응답을 ok / blocked / shell / ended_suspected / error 로 나눈다."""
    via = via or getattr(resp, "via", "requests")
    rendered = bool(getattr(resp, "rendered", False))
    out = {
        "http": resp.status_code,
        "final_url": resp.url,
        "bytes": len(resp.content or b""),
        "verdict": "ok",
        "via": via,
        "note": "",
    }
    final_path = urlparse(resp.url).path or "/"
    orig_path = urlparse(original_url).path or "/"

    if resp.status_code in BLOCK_CODES:
        out["verdict"] = "blocked"
        out["note"] = f"봇 차단/접근 제한(HTTP {resp.status_code})"
        if getattr(resp, "note", ""):
            out["note"] += " · " + resp.note
        return out
    if resp.status_code >= 400:
        out["verdict"] = "error"
        out["note"] = f"HTTP {resp.status_code}"
        return out

    low_url = resp.url.lower()
    if "challenge" in low_url or "captcha" in low_url:
        out["verdict"] = "blocked"
        out["note"] = "봇 확인(challenge) 페이지로 이동"
        return out

    body = text_of(resp.text or "")
    hits = [m for m in END_MARKERS if m in body]
    if hits:
        out["verdict"] = "ended_suspected"
        out["note"] = "종료 문구: " + ", ".join(hits[:2])

    if rendered:
        # 렌더링 폴백은 페이지 전체 HTML 이 아니라 본문 텍스트만 받으므로 분량으로 shell 판정하지 않는다.
        if not getattr(resp, "note", ""):
            out["note"] = "렌더링 폴백으로 확인"
    elif out["bytes"] < 2500 and out["verdict"] == "ok":
        out["verdict"] = "shell"
        out["note"] = "본문이 거의 없음(스크립트 렌더 의심)"
    elif out["bytes"] < 2500:
        out["note"] += " · 본문이 거의 없음(스크립트 렌더 의심)"

    if final_path in ("", "/", "/index.html") and orig_path not in ("", "/", "/index.html") and final_path != orig_path:
        out["verdict"] = "dead_link"
        out["note"] = (out["note"] + " · " if out["note"] else "") + "행사 URL 이 첫 화면으로 리다이렉트"
    if getattr(resp, "note", ""):
        out["note"] = resp.note + (" · " + out["note"] if out["note"] else "")
    return out


def verify(events: list[dict], today: date, limit: int | None,
           allow_reader: bool = True) -> tuple[dict, list, list]:
    """각 세일의 공식 페이지를 확인한다. 반환: (id→결과, 종료의심, 죽은링크)."""
    import requests

    session = make_session()
    targets = events[: limit] if limit else events
    results: dict[str, dict] = {}
    ended, dead = [], []

    def work(e):
        body = ""
        try:
            resp = fetch_with_fallback(session, e["url"], allow_reader=allow_reader)
            body = text_of(resp.text or "")
            res = judge(resp, e["url"], via=resp.via)
        except requests.RequestException as exc:
            res = {"http": None, "final_url": e["url"], "bytes": 0, "via": "requests",
                   "verdict": "error", "note": f"{type(exc).__name__}: {str(exc)[:120]}"}
        if res["verdict"] == "dead_link" and e.get("link_kind") != "sale":
            # 공식몰 메인으로 거는 카드는 첫 화면 이동이 정상이다.
            res["verdict"] = "ok"
            res["note"] = (res["note"] + " · " if res["note"] else "") + "메인 링크라 첫 화면 이동은 정상"
        res["checked_at"] = now_kst().isoformat(timespec="seconds")
        # 원칙 2: 페이지에서 할인 사실이 확인되는지 남긴다(비면 검토 대상).
        seen = discount_evidence(body) if body else []
        res["discount_seen"] = seen
        res["period_seen"] = period_evidence(body) if body else []
        if not seen and res["verdict"] in ("ok", "shell"):
            res["note"] = (res["note"] + " · " if res["note"] else "") + "할인 표기 미확인"
        if not res["period_seen"] and res["verdict"] in ("ok", "shell"):
            res["note"] = (res["note"] + " · " if res["note"] else "") + "기간 표기 미확인"
        return e, res

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for e, res in pool.map(work, targets):
            results[e["id"]] = res
            if res["verdict"] == "ended_suspected":
                ended.append({"id": e["id"], "brand": e["brand"], "url": e["url"], "note": res["note"]})
            elif res["verdict"] == "dead_link":
                dead.append({"id": e["id"], "brand": e["brand"], "url": e["url"],
                             "final_url": res["final_url"], "note": res["note"]})
    return results, ended, dead


def apply_checks(events: list[dict], results: dict[str, dict]) -> None:
    for e in events:
        res = results.get(e["id"])
        if not res:
            continue
        e["check"] = res
        # 카드 링크는 사람이 정한 값(세일 안내 페이지 또는 공식몰 메인)이 기준이다.
        # 사이트가 다른 주소로 보내더라도(모바일 전환 등) e["url"] 을 최종 주소로 바꾸지 않는다.
        # 최종 주소는 check.final_url 에만 남긴다.


# ───────────────────────── 3) 신규 후보 ─────────────────────────
def score_candidate(text: str, href: str) -> int:
    score = 1  # 같은 공식 도메인
    blob = f"{text} {href}"
    if PCT_RE.search(blob):
        score += 1
    if PERIOD_RE.search(blob):
        score += 1
    if any(w in blob.lower() for w in SALE_WORDS):
        score += 1
    return score


def discover(sources: list[dict], events: list[dict], today: date, seen: set,
             session=None, deadline: float | None = None,
             progress: dict | None = None) -> list[dict]:
    """워치리스트의 sale_page 를 훑어 같은 도메인의 세일 링크를 후보로 뽑는다.

    session·deadline·progress 는 청크 분할 실행(--scan-chunk)을 위한 선택 인자다.
    deadline(monotonic 초)을 넘기면 배치 경계에서 멈추고, 남은 소스 id 를 progress["remaining"] 에
    남긴다. 쉘 1회 300초 제한 안에서 안전하게 끊기 위한 장치이며, 기본값(None)이면 끝까지 훑는다.
    """
    import requests

    session = session or make_session()
    # 카드 링크는 이제 브랜드 메인이라, 중복 판정은 후보 URL(상세)과 evidence_url 로 한다.
    known = {u.rstrip("/") for e in events for u in (e.get("url"), e.get("evidence_url")) if u}
    # 같은 브랜드의 이미 등록된 행사와 제목이 비슷하면 후보에서 뺀다(주소만 다른 중복).
    known_titles: dict[str, list[str]] = {}
    for e in events:
        known_titles.setdefault(e["brand"], []).append(e["title"])
    out = []

    def record_status(st):
        # 소스별 스캔 결과(HTTP 코드·오류)를 progress 에 남긴다 — 매트릭스 diff 의 blocked/실패 목록용.
        if progress is not None:
            progress.setdefault("statuses", []).append(st)

    def work(src):
        found = []
        st = {"id": src["id"], "brand": src["brand"], "domain": src.get("domain", ""),
              "sale_page": src.get("sale_page", ""), "http": None, "error": None}
        try:
            resp = fetch(session, src["sale_page"])
            st["http"] = resp.status_code
            if resp.status_code != 200:
                record_status(st)
                return found
            html = resp.text or ""
        except requests.RequestException as exc:
            st["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            record_status(st)
            return found
        for href, inner in ANCHOR_RE.findall(html):
            label = plain(inner)
            if not (4 <= len(label) <= 80):
                continue
            if any(n in label.lower() for n in NAV_WORDS):
                continue
            low = (href + " " + label).lower()
            if not any(w in low for w in SALE_WORDS):
                continue
            url = urljoin(src["sale_page"], href)
            host = urlparse(url).netloc.lower()
            if not host.endswith(src["domain"]):
                continue
            if url.rstrip("/") in known or url in seen:
                continue
            if any(difflib.SequenceMatcher(None, label, t).ratio() >= 0.6
                   for t in known_titles.get(src["brand"], [])):
                continue
            found.append({
                "brand": src["brand"],
                "source_id": src["id"],
                "category": src["category"],
                "title": label,
                "url": url,
                "discount": (PCT_RE.search(label) or [None])[0],
                "period": (PERIOD_RE.search(label).group(0) if PERIOD_RE.search(label) else None),
                "score": score_candidate(label, url),
                "found_at": now_kst().isoformat(timespec="seconds"),
            })
        # 같은 URL 하나만, 점수 높은 순 6개
        uniq, keys = [], set()
        for c in sorted(found, key=lambda c: -c["score"]):
            if c["url"] in keys:
                continue
            keys.add(c["url"])
            uniq.append(c)
        record_status(st)
        return uniq[:6]

    batch_size = WORKERS * 4
    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for start in range(0, len(sources), batch_size):
            batch = sources[start:start + batch_size]
            for res in pool.map(work, batch):
                out.extend(res)
                done += 1
            if progress is not None:
                progress["done"] = done
            # 배치 경계에서만 시간을 본다 — 진행 중인 요청을 잘라 중간 상태를 만들지 않는다.
            if deadline and start + batch_size < len(sources) and time.monotonic() > deadline:
                rest = [s["id"] for s in sources[start + batch_size:]]
                if progress is not None:
                    progress["stopped_early"] = True
                    progress["remaining"] = rest
                print(f"      · 시간 예산 초과 — {done}/{len(sources)}곳까지만 스캔"
                      f"(남은 {len(rest)}곳은 다음 실행에서 이어서)")
                break
    return out


SECTION_WORDS = ("트렌드", "Q&A", "단독", "속보", "포토", "영상", "종합", "이슈", "칼럼",
                 "인터뷰", "리뷰", "유통", "경제", "산업", "생활", "패션", "뷰티", "리빙", "테크",
                 "IT", "부동산", "증권", "연예", "스포츠", "오늘의", "주간", "월간", "기획", "현장",
                 "분석", "특집", "포커스", "단신", "공지", "이벤트", "세일", "할인")
GENERIC_WORDS = ("가을맞이", "겨울맞이", "봄맞이", "여름맞이", "연말", "연초", "추석", "설날",
                 "블랙프라이데이", "블프", "신제품", "신상품", "오픈", "리뉴얼", "창립", "기념",
                 "공식", "자사", "국내", "해외", "온라인", "오늘", "내일", "이번", "올해", "최대",
                 "제약사", "브랜드", "업체", "기업", "유통업계", "소비자", "고객")


def brand_guess(title: str) -> str:
    """기사·게시글 제목에서 브랜드로 보이는 토큰을 뽑는다(확정 아님, 단서).

    대괄호 브랜드 표기 → 머리말(콤마 앞) → 'OO 공식몰' 순으로 보고, 섹션명·시기 표현은 건진다.
    """
    t = plain(html.unescape(title))
    if not t:
        return ""
    # 1) [브랜드] 형태 — 섹션명은 건진다
    for m in BRACKET_RE.finditer(t):
        cand = m.group(1).strip(" ·,.'\"")
        if 2 <= len(cand) <= 14 and not any(w in cand for w in SECTION_WORDS):
            return cand
    # 2) 머리말 콤마 앞 — '[섹션] 브랜드, 공식몰 …' 형태
    rest = BRACKET_RE.sub(" ", t).strip()
    head = re.split(r"[,，]|…|\.\.\.", rest)[0].strip(" \u2018\u2019\u201c\u201d'\"")
    head = re.sub(r"\([^)]*\)", " ", head).strip()
    head = re.sub(r"(?:공식몰|자사몰|공식 온라인몰)$", "", head).strip()
    if 2 <= len(head) <= 14 and not any(w in head for w in GENERIC_WORDS) \
            and not head.endswith(("부터", "까지", "에서", "으로", "로")) \
            and not re.search(r"\d$", head) and not re.search(r"단\s", head):
        return head
    # 3) 'OO 공식몰' 형태
    m = MALL_RE.search(rest)
    if m:
        cand = m.group(1).strip(" ·,.'\"")
        if not any(w in cand for w in GENERIC_WORDS) and not cand.endswith(("부터", "까지", "에서")):
            return cand
    return ""


def fetch_rss(session, url: str) -> list[dict]:
    resp = fetch(session, url)
    if resp.status_code != 200 or not resp.content:
        return []
    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError:
        return []
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        out.append({
            "title": html.unescape(title),
            "link": (it.findtext("link") or "").strip(),
            "published": (it.findtext("pubDate") or "").strip(),
            "source": html.unescape((it.findtext("source") or "").strip()),
        })
    return out


def fetch_board(session, src: dict) -> list[dict]:
    """공개 커뮤니티 게시판 목록에서 글 제목·링크를 뽑는다."""
    resp = fetch(session, src["url"])
    if resp.status_code != 200:
        return []
    body = resp.text or ""
    link_re = re.compile(src.get("link_re", r"view"), re.I)
    out, seen = [], set()
    for href, inner in HREF_RE.findall(body):
        if not link_re.search(html.unescape(href)):
            continue
        label = plain(html.unescape(inner))
        if not (6 <= len(label) <= 110):
            continue
        url = urljoin(src["url"], html.unescape(href))
        if url in seen:
            continue
        seen.add(url)
        out.append({"title": label, "link": url, "published": "", "source": src["name"]})
    return out


def discover_new_sales(sources: dict, events: list[dict], seen_urls: set, seen_titles: dict) -> dict:
    """워치리스트 밖의 새 공식몰 세일을 뉴스 RSS·커뮤니티에서 찾아 후보로 만든다.

    기사·게시글은 단서일 뿐이라 후보에만 넣고 events 에는 넣지 않는다.
    공식몰 페이지에서 행사·할인율·기간을 직접 확인한 뒤에만 수동 반영한다.
    """
    import requests

    disc = (sources or {}).get("discovery") or {}
    feeds = disc.get("news_rss") or []
    boards = disc.get("community") or []
    if not feeds and not boards:
        return {"candidates": [], "sources_ok": 0, "sources_all": 0}

    session = make_session()
    watch = {s["brand"] for s in (sources or {}).get("sources", [])}
    known_titles = [t for ts in seen_titles.values() for t in ts]
    found, ok_count, errors = [], 0, []

    def keep(item, kind, feed_name):
        title = item["title"]
        low = title.lower()
        if not any(w in low for w in SALE_WORDS + ("공식몰", "자사몰", "패밀리세일")):
            return
        brand = brand_guess(title)
        score = 1
        if PCT_RE.search(title):
            score += 1
        if PERIOD_RE.search(title):
            score += 1
        if brand:
            score += 1
        if brand and brand not in watch:
            score += 1  # 워치리스트에 없는 브랜드일수록 새 발굴
        key = item["link"].rstrip("/")
        if key in seen_urls:
            return
        if any(difflib.SequenceMatcher(None, title, t).ratio() >= 0.75 for t in known_titles):
            return
        seen_urls.add(key)
        seen_titles.setdefault(brand or "?", []).append(title)
        found.append({
            "brand": brand,
            "known_brand": brand in watch if brand else False,
            "title": title[:120],
            "link": item["link"],
            "kind": kind,
            "source": item.get("source") or feed_name,
            "published": item.get("published", ""),
            "discount": (PCT_RE.search(title) or [None])[0],
            "period": (PERIOD_RE.search(title).group(0) if PERIOD_RE.search(title) else None),
            "score": score,
            "found_at": now_kst().isoformat(timespec="seconds"),
            "note": "기사·게시글 단서 — 공식몰 페이지에서 행사·기간 확인 필요",
        })

    def work_feed(feed):
        url = GOOGLE_NEWS_RSS.format(q=requests.utils.quote(feed["q"]))
        try:
            return feed, fetch_rss(session, url)
        except requests.RequestException as exc:
            return feed, exc

    def work_board(board):
        try:
            return board, fetch_board(session, board)
        except requests.RequestException as exc:
            return board, exc

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        jobs = [(work_feed, f) for f in feeds] + [(work_board, b) for b in boards]
        results = list(pool.map(lambda j: j[0](j[1]), jobs))
    for src_cfg, res in results:
        if isinstance(res, Exception):
            errors.append(f"{src_cfg['name']}: {type(res).__name__}")
            continue
        ok_count += 1
        for item in res:
            keep(item, "news" if "q" in src_cfg else "community", src_cfg["name"])

    uniq, keys = [], set()
    for c in sorted(found, key=lambda c: -c["score"]):
        if c["link"] in keys:
            continue
        keys.add(c["link"])
        uniq.append(c)
    return {"candidates": uniq, "sources_ok": ok_count, "sources_all": len(feeds) + len(boards),
            "errors": errors}


def merge_candidates(path: Path, new: list[dict], meta: dict) -> int:
    """같은 날 여러 번 돌려도 후보를 덮어쓰지 않는다. 기존 + 새 후보를 링크 기준으로 합친다."""
    old = read_json(path, {}) or {}
    prev = old.get("candidates", []) or []
    seen = {c.get("url") or c.get("link") for c in prev}
    added = 0
    for c in new:
        key = c.get("url") or c.get("link")
        if key in seen:
            continue
        prev.append(c)
        seen.add(key)
        added += 1
    doc = dict(meta)
    doc["candidates"] = prev
    write_json(path, doc)
    return added


def source_for_url(url: str, sources: list[dict]) -> dict | None:
    """후보 URL 의 호스트로 sources.json 의 어느 브랜드인지 찾는다(www·m 접두 무시)."""
    def host_of(v: str) -> str:
        h = (urlparse(v or "").netloc or "").lower().split(":")[0]
        return re.sub(r"^(www\d*|m)\.", "", h)

    host = host_of(url)
    if not host:
        return None
    for s in sources:
        d = host_of(s.get("home") or "") or re.sub(r"^(www\d*|m)\.", "", (s.get("domain") or "").lower())
        if d and (host == d or host.endswith("." + d)):
            return s
    return None


def auto_add(events: list[dict], candidates: list[dict], today: date,
             homes: dict[str, str] | None = None,
             sources: list[dict] | None = None) -> list[dict]:
    """점수 3점 이상(공식 도메인+할인율+기간) 후보만 자동 반영한다.

    원칙 2: 후보 문구에 실제 할인 표기(할인율·증정·쿠폰·특가)가 없으면 자동 반영하지 않는다.
    카드 링크(url)는 후보의 세일 안내 페이지를 쓴다. 그 URL 이 단품 상품 상세면 공식몰 메인을 쓰고,
    상세 주소는 evidence_url 로 남긴다(1-4 규칙).
    """
    homes = homes or {}
    sources = sources or []
    added = []
    have = {e["id"] for e in events} | {e["url"].rstrip("/") for e in events}
    for c in candidates:
        if c["score"] < 3 or c["url"].rstrip("/") in have:
            continue
        if not discount_evidence(f"{c.get('title','')} {c.get('discount') or ''}"):
            # 할인 사실이 문구에서 확인되지 않는 후보는 반영하지 않는다(추측 유지 금지).
            continue
        label = f"{c.get('title','')} {c.get('discount') or ''}"
        if coupon_pack_only(label):
            # 단순 회원 쿠폰팩·신규가입/웰컴 쿠폰만 있는 후보는 세일 행사가 아니다(2026-12-20).
            continue
        if "상시" in (c.get("title") or ""):
            # 상시 운영은 기간 한정 세일이 아니다.
            continue
        end_d = parse_period_end(f"{c.get('period') or ''} {c.get('title','')}", today) if c.get("period") else None
        if end_d is None:
            # 후보 제목에서 기간다운 표기(범위·~·까지·한정·단 N일·전체 날짜)만 뽑는다.
            # '4.9 리뷰' 같은 숫자를 날짜로 잘못 읽지 않기 위해서다.
            pm = PERIOD_TEXT_RE.search(c.get("title") or "")
            if pm:
                end_d = parse_period_end(pm.group(0), today)
        if not end_d or end_d < today:
            # 명시적 종료일이 확인되는 기간 한정 세일만 등록한다(기간 미표기 금지, 2026-12-20).
            # 2026-12-23 end_note 예외(선착순 마감 등)는 수동 검증 등재용이라 자동 등재에서는 허용하지 않는다.
            continue
        src = source_for_url(c["url"], sources)
        home = home_of(src) if src else None
        if not home:
            # 워치리스트에 없는 브랜드라도 카드 링크는 사이트 첫 화면으로 둔다(상품 상세 URL 금지).
            p = urlparse(c["url"])
            home = f"{p.scheme}://{p.netloc}/" if p.scheme and p.netloc else None
        slug = (src["id"] if src
                else re.sub(r"[^a-z0-9]+", "-", c["url"].split("://")[-1].split("/")[0]).strip("-"))
        eid, n = slug, 2
        while eid in have:
            eid, n = f"{slug}-{n}", n + 1
        events.append({
            "id": eid,
            "brand": (src["brand"] if src else c["brand"]),
            "brand_en": (src["brand"] if src else c["brand"]).upper(),
            "category": (src["category"] if src else c["category"]),
            "types": ["자사몰 단독"],
            "title": c["title"][:70],
            "benefit": c["discount"] or "할인 진행",
            "benefit_detail": "",
            "tags": [],
            "start": None,
            "end": end_d.isoformat(),
            "url": (home if (looks_like_product_detail(c["url"]) and home) else c["url"]),
            "link_kind": ("home" if (looks_like_product_detail(c["url"]) and home) else "sale"),
            "found_via": "공식몰 이벤트 목록 자동 수집",
            "evidence": c["url"],
            "evidence_url": c["url"],
            "note": "자동 수집 · 조건 확인 필요",
            "auto": True,
            "first_seen": today.isoformat(),   # NEW 배지·최신순 정렬의 등록일
            "verified_at": now_kst().isoformat(timespec="seconds"),
        })
        have.add(eid)
        have.add(c["url"].rstrip("/"))
        added.append(eid)
    if homes:
        apply_link_policy(events, homes)
    return added


# ───────────────────────── 4) 빌드 ─────────────────────────
def build() -> tuple[bool, str]:
    p = subprocess.run([sys.executable, str(HERE / "build.py")], cwd=HERE,
                       capture_output=True, text=True)
    return p.returncode == 0, (p.stdout or p.stderr).strip()


# ───────────────────────── 5) 배포 ─────────────────────────
def site_files() -> list[Path]:
    files = [HERE / f for f in SITE_FILES]
    icons = HERE / "icons"
    if icons.is_dir():
        files += [p for p in sorted(icons.iterdir()) if p.suffix in (".png", ".svg") and p.name != "icon-1024.png"]
    fonts = HERE / "fonts"
    if fonts.is_dir():
        files += [p for p in sorted(fonts.iterdir()) if p.suffix == ".woff2"]
    # 브랜드 로고 배지 이미지(logos/*.webp|svg, 예전 png도 허용) — 빌드가 cards 에 물리는 정적 자산
    logos = HERE / "logos"
    if logos.is_dir():
        files += [p for p in sorted(logos.iterdir()) if p.suffix.lower() in (".png", ".svg", ".webp")]
    return [p for p in files if p.is_file()]


def sync_deploy(deploy_dir: Path) -> list[str]:
    changed = []
    deploy_dir.mkdir(parents=True, exist_ok=True)
    for src in site_files():
        rel = src.relative_to(HERE)
        dst = deploy_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_file() and dst.read_bytes() == src.read_bytes():
            continue
        shutil.copy2(src, dst)
        changed.append(str(rel))
    # 로고 확장자가 바뀌거나 파일이 빠지면(예: PNG → WebP 2026-12-21) 배포 저장소에 남은 옛 로고도 지운다.
    logos_src, logos_dst = HERE / "logos", deploy_dir / "logos"
    if logos_src.is_dir() and logos_dst.is_dir():
        keep = {p.name for p in logos_src.iterdir()
                if p.is_file() and p.suffix.lower() in (".png", ".svg", ".webp")}
        for old in sorted(logos_dst.iterdir()):
            if old.is_file() and old.suffix.lower() in (".png", ".svg", ".webp") and old.name not in keep:
                old.unlink()
                changed.append(f"-logos/{old.name}")
    # 생성된 데이터 원본도 같이 둔다(사람이 확인할 수 있게).
    data = HERE / "events.json"
    dst_data = deploy_dir / "events.json"
    if data.is_file() and (not dst_data.is_file() or dst_data.read_bytes() != data.read_bytes()):
        shutil.copy2(data, dst_data)
        changed.append("events.json")
    return changed


def git_push(deploy_dir: Path, message: str, push: bool) -> tuple[bool, str]:
    def run(*args):
        return subprocess.run(["git", *args], cwd=deploy_dir, capture_output=True, text=True)

    st = run("status", "--porcelain")
    if st.returncode != 0:
        return False, st.stderr.strip()
    if not st.stdout.strip():
        return True, "변경 없음(커밋 생략)"
    run("add", "-A")
    c = run("-c", "user.name=somun-bot", "-c", "user.email=somun-bot@users.noreply.github.com",
            "commit", "-m", message)
    if c.returncode != 0:
        return False, c.stdout + c.stderr
    if not push:
        return True, "커밋만 함(푸시 생략)"
    # 작업 환경의 git 은 gh 자격증명으로 로그인되어 있다. 그대로 push 하면 403 이 나는 경우가 있어
    # gh credential helper 를 붙여서 한 번, 그래도 실패하면 기본 설정으로 한 번 더 시도한다.
    p = run("-c", "credential.helper=!gh auth git-credential", "push", "origin", "HEAD")
    if p.returncode != 0:
        p2 = run("push", "origin", "HEAD")
        if p2.returncode == 0:
            p = p2
    ok = p.returncode == 0
    return ok, (p.stdout + p.stderr).strip()[-400:]


# ───────────────────────── 실행 ─────────────────────────
CHUNK_DIR = HERE / ".tmp"


def parse_chunk_spec(spec: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", (spec or "").strip())
    if not m:
        raise SystemExit("--scan-chunk 는 K/N 형식이어야 합니다 (예: --scan-chunk 1/3)")
    k, n = int(m.group(1)), int(m.group(2))
    if not (1 <= n <= 50) or not (1 <= k <= n):
        raise SystemExit(f"--scan-chunk 범위가 잘못됐습니다: {spec} (1 <= K <= N)")
    return k, n


def split_chunks(items: list[dict], n: int) -> list[list[dict]]:
    """id 순으로 결정적으로 N등분한다. 남는 곳은 앞쪽 청크가 하나씩 더 가진다(합 = 전체)."""
    items = sorted(items, key=lambda s: s.get("id") or "")
    base, rem = divmod(len(items), n)
    out, start = [], 0
    for i in range(n):
        size = base + (1 if i < rem else 0)
        out.append(items[start:start + size])
        start += size
    return out


def chunk_path(today: date, k: int) -> Path:
    return CHUNK_DIR / f"chunk-{today.isoformat()}-{k}.json"


def load_seen() -> tuple[set, dict]:
    """이미 저장된 후보(모든 날짜)의 URL·제목 — 같은 후보를 다시 쌓지 않는다."""
    seen, seen_titles = set(), {}
    if CANDIDATES_DIR.is_dir():
        for f in sorted(CANDIDATES_DIR.glob("*.json")):
            for c in (read_json(f, {}) or {}).get("candidates", []):
                if c.get("link"):
                    seen.add(c["link"].rstrip("/"))
                if c.get("url"):
                    seen.add(c["url"].rstrip("/"))
                if c.get("title"):
                    seen_titles.setdefault(c.get("brand") or "?", []).append(c["title"])
    return seen, seen_titles


def write_log(apply: bool, started: datetime, suffix: str, log: dict) -> None:
    """실행 로그. 같은 분에 여러 번 돌면(청크 3개 등) 덮어쓰지 않고 -2, -3 을 붙인다."""
    log["finished_at"] = now_kst().isoformat(timespec="seconds")
    if not apply:
        return
    LOGS_DIR.mkdir(exist_ok=True)
    base = started.strftime("%Y-%m-%d-%H%M") + suffix
    p = LOGS_DIR / f"{base}.json"
    n = 2
    while p.exists():
        p = LOGS_DIR / f"{base}-{n}.json"
        n += 1
    write_json(p, log)


def step_expire_links(events: list[dict], today: date, apply: bool,
                      homes: dict[str, str]) -> tuple[list, list, dict, int, list]:
    before = len(events)
    kept, moved = expire(events, today)
    archive = read_json(ARCHIVE, {"updated_at": None, "events": []}) or {"updated_at": None, "events": []}
    print(f"[1/5] 만료 정리 — 전체 {before}건 · 오늘({today}) 기준 만료 {len(moved)}건")
    for e in moved:
        print(f"      - {e['brand']:12} {e.get('end')}  {e['title'][:40]}")
    archived_added = archive_events(archive, moved, today) if apply else len(moved)
    events = kept
    url_fixed = apply_link_policy(events, homes)
    sale_links = sum(1 for e in events if e.get("link_kind") == "sale")
    print(f"[1-1] 링크 점검 — 세일·기획전 직링크 {sale_links}건 · 공식몰 메인 "
          f"{len(events) - sale_links}건 · 수정 {len(url_fixed)}건")
    for c in url_fixed:
        print(f"      ~ {c['brand']}: {c['to']}")
    return events, moved, archive, archived_added, url_fixed


def step_verify(events: list[dict], today: date, args, log: dict) -> tuple[dict, list, list, dict]:
    results, ended, dead, fallbacks = {}, [], [], {}
    if args.offline:
        print("[2/5] 공식몰 점검 — 건너뜀(--offline)")
        return results, ended, dead, fallbacks
    t0 = time.time()
    results, ended, dead = verify(events, today, args.limit, allow_reader=not args.no_reader)
    counts = {}
    for r in results.values():
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    for r in results.values():
        via = r.get("via") or "requests"
        if via != "requests":
            fallbacks[via] = fallbacks.get(via, 0) + 1
    print(f"[2/5] 공식몰 점검 — {len(results)}건 · {time.time() - t0:.1f}s · "
          + " · ".join(f"{k} {v}" for k, v in sorted(counts.items()))
          + (" · 폴백 " + ", ".join(f"{k} {v}" for k, v in sorted(fallbacks.items()))
             if fallbacks else ""))
    for r in results.values():
        if r["verdict"] in ("blocked", "error", "shell"):
            print(f"      ! {r['verdict']:8} {r.get('http')} {r['note'][:60]}")
    # 원칙 2: 페이지에서 할인 표기가 하나도 안 보이는 카드는 검토 대상으로 남긴다(자동 삭제 없음).
    no_discount = [{"id": e["id"], "brand": e["brand"], "url": e["url"]}
                   for e in events
                   if (results.get(e["id"]) or {}).get("verdict") in ("ok", "shell")
                   and not (results.get(e["id"]) or {}).get("discount_seen")]
    print(f"      · 할인 표기 미확인 {len(no_discount)}건"
          + (" — " + ", ".join(x["brand"] for x in no_discount[:8]) if no_discount else ""))
    log["no_discount"] = no_discount
    # 기간 표기 미확인 — 배너·팝업 이미지 안에만 있는 경우가 많아 자동 삭제하지 않고 검토 큐에 남긴다.
    # end_note 로 종료일 대신 문구를 표기한 이벤트성 세일(2026-12-23)은 종료일이 없는 것이 의도라 뺀다.
    no_period = [{"id": e["id"], "brand": e["brand"], "url": e["url"]}
                 for e in events
                 if (results.get(e["id"]) or {}).get("verdict") in ("ok", "shell")
                 and not (results.get(e["id"]) or {}).get("period_seen")
                 and not e.get("end_note")]
    print(f"      · 기간 표기 미확인 {len(no_period)}건"
          + (" — " + ", ".join(x["brand"] for x in no_period[:8]) if no_period else ""))
    log["no_period"] = no_period
    return results, ended, dead, fallbacks


def step_discover_full(sources_doc: dict, events: list[dict], today: date) -> tuple[list, dict]:
    """(a) 워치리스트 (b) 뉴스·커뮤니티 후보를 한 번에 수집한다(기존 방식)."""
    sources = sources_doc.get("sources", [])
    seen, seen_titles = load_seen()
    t0 = time.time()
    candidates = discover(sources, events, today, seen)
    print(f"[3/5] 신규 후보 (a) 워치리스트 — {len(sources)}곳 · 후보 {len(candidates)}건 · {time.time() - t0:.1f}s")
    for c in sorted(candidates, key=lambda c: -c["score"])[:8]:
        print(f"      · {c['score']}점 {c['brand']:10} {c['title'][:44]}")
    t0 = time.time()
    discovered = discover_new_sales(sources_doc, events, seen, seen_titles)
    dc = discovered["candidates"]
    print(f"[3/5] 신규 후보 (b) 뉴스·커뮤니티 — {discovered['sources_ok']}/{discovered['sources_all']}소스 응답 · "
          f"후보 {len(dc)}건 · {time.time() - t0:.1f}s")
    for e in discovered.get("errors", []):
        print(f"      ! {e}")
    for c in [c for c in dc if c["brand"] and not c["known_brand"]][:10]:
        print(f"      + {c['score']}점 {c['brand']:10} {c['title'][:42]}")
    return candidates, discovered


def collect_chunks(today: date, expected: int | None) -> tuple[list[dict], dict]:
    """--scan-chunk 가 남긴 `.tmp/chunk-YYYY-MM-DD-K.json` 을 모아 후보를 합친다."""
    found: dict[int, dict] = {}
    for f in sorted(CHUNK_DIR.glob(f"chunk-{today.isoformat()}-*.json")):
        m = re.search(r"-(\d+)\.json$", f.name)
        if not m:
            continue
        found[int(m.group(1))] = read_json(f, {}) or {}
    missing = [i for i in range(1, (expected or len(found)) + 1) if i not in found]
    incomplete = [i for i, doc in sorted(found.items()) if doc.get("complete") is False]
    uniq, keys = [], set()
    for i in sorted(found):
        for c in found[i].get("candidates", []) or []:
            key = c.get("url") or c.get("link")
            if not key or key in keys:
                continue
            keys.add(key)
            c.setdefault("chunk", f"{i}/{expected or len(found)}")
            uniq.append(c)
    info = {"expected": expected, "found": sorted(found), "missing": missing,
            "incomplete": incomplete,
            "per_chunk": {str(i): len(found[i].get("candidates", []) or []) for i in sorted(found)},
            "scanned_sources": sum(doc.get("scanned_sources") or 0 for doc in found.values())}
    print(f"[3/5] 청크 병합 — 파일 {len(found)}개 {info['found']}"
          + (f" · 누락 {missing}" if missing else "")
          + (f" · 미완료 {incomplete}" if incomplete else "")
          + f" · 후보 {len(uniq)}건(중복 제거 후)")
    for i in sorted(found):
        doc = found[i]
        print(f"      · {i}번 {doc.get('chunk', '?')} {doc.get('chunk_sources', '?')}곳 · "
              f"후보 {len(doc.get('candidates', []) or [])}건 · {doc.get('elapsed_s', '?')}s"
              + ("  ← 미완료" if doc.get("complete") is False else ""))
    return uniq, info


def write_state(data: dict, events: list[dict], archive: dict, today: date, apply: bool,
                candidates: list[dict], discovered: dict, ended: list[dict], dead: list[dict],
                stats_extra: dict | None = None) -> dict:
    """events.json·아카이브·후보·검토 큐를 실제로 쓴다(apply 일 때만)."""
    data["as_of"] = today.isoformat()
    data["as_of_time"] = now_kst().isoformat(timespec="seconds")
    # 등록일(first_seen) — NEW 배지·최신순 정렬의 기준. 손으로 넣은 세일도 빠지지 않게 채워 준다.
    for e in events:
        if not (e.get("first_seen") or e.get("added_at")):
            e["first_seen"] = today.isoformat()
    data["notice"] = (
        f"각 브랜드 공식몰과 보도자료를 {today.isoformat()}에 점검한 값입니다. "
        "할인율은 품목별 최대치이며, 재고·쿠폰 조건에 따라 달라질 수 있습니다. "
        "종료일이 공식몰에 명시된 기간 한정 할인 행사만 싣습니다"
        "(종료일이 표기되지 않은 이벤트성 할인 행사는 '선착순 마감' 등으로 표시)."
    )
    data["events"] = events
    stats = {
        "events": len(events),
        "new_candidates": len(candidates),
        "discovered_candidates": len(discovered.get("candidates", [])),
    }
    stats.update(stats_extra or {})
    data["stats"] = stats
    if not apply:
        return stats
    write_json(EVENTS, data)
    write_json(ARCHIVE, archive)
    if candidates:
        merge_candidates(CANDIDATES_DIR / f"candidates-{today.isoformat()}.json", candidates,
                         {"date": today.isoformat()})
    if discovered.get("candidates"):
        merge_candidates(CANDIDATES_DIR / f"discovered-{today.isoformat()}.json",
                         discovered["candidates"],
                         {"date": today.isoformat(),
                          "reason": "워치리스트 밖 공식몰 세일 발굴(뉴스 RSS·커뮤니티) — 공식몰 확인 필요",
                          "sources_ok": discovered["sources_ok"],
                          "sources_all": discovered["sources_all"],
                          "errors": discovered.get("errors", [])})
    if ended:
        write_json(REVIEW_DIR / f"ended-{today.isoformat()}.json",
                   {"date": today.isoformat(),
                    "reason": "종료 문구 감지 · 확인 후 --archive-suspected", "items": ended})
    if dead:
        write_json(REVIEW_DIR / f"dead-links-{today.isoformat()}.json",
                   {"date": today.isoformat(), "reason": "행사 URL 이 첫 화면으로 리다이렉트",
                    "items": dead})
    return stats


def step_build(args, apply: bool) -> bool:
    if args.no_build:
        print("[4/5] 빌드 — 건너뜀")
        return False
    if not apply:
        print("[4/5] 빌드 — 드라이런이라 건너뜀")
        return False
    built, out = build()
    print(f"[4/5] 빌드 — {'성공' if built else '실패'} · {out}")
    return built


def step_deploy(args, today: date, events: list[dict], moved: list, results: dict,
                added: list) -> tuple[str, list]:
    if not args.push:
        print("[5/5] 배포 — 건너뜀")
        return "건너뜀", []
    deploy_dir = Path(args.deploy_dir) if args.deploy_dir else DEFAULT_DEPLOY
    if not deploy_dir.is_absolute():
        deploy_dir = (HERE / deploy_dir).resolve()
    if not (deploy_dir / ".git").is_dir():
        note = f"배포 저장소가 아님: {deploy_dir}"
        print(f"[5/5] 배포 — {note}")
        return note, []
    changed = sync_deploy(deploy_dir)
    msg = (f"chore: daily update {today.isoformat()} "
           f"(events {len(events)}, expired {len(moved)}, checked {len(results)}, new {len(added)})")
    ok, out = git_push(deploy_dir, msg, push=True)
    note = f"{'푸시 완료' if ok else '푸시 실패'} · 변경 {len(changed)}개 · {out[:200]}"
    print(f"[5/5] 배포 — {note}")
    return note, changed


# ─────────────── 모드 1: 청크 스캔 (`.tmp/chunk-YYYY-MM-DD-K.json`) ───────────────
def run_scan_chunk(args, today: date, data: dict, sources_doc: dict) -> int:
    k, n = parse_chunk_spec(args.scan_chunk)
    if args.offline:
        raise SystemExit("--scan-chunk 는 네트워크 스캔이라 --offline 과 함께 쓸 수 없습니다.")
    apply = args.apply and not args.dry_run
    started = now_kst()
    sources = sources_doc.get("sources", [])
    if not sources:
        print("sources.json 에 워치리스트가 없습니다.", file=sys.stderr)
        return 2
    chunks = split_chunks(sources, n)
    chunk = chunks[k - 1]
    path = chunk_path(today, k)
    prev = read_json(path, {}) or {}
    resume_ids = set(prev.get("remaining_ids") or []) if prev.get("complete") is False else set()
    if resume_ids:
        chunk = [s for s in chunk if s["id"] in resume_ids]
        print(f"      · 이전 실행 미완료 {len(chunk)}곳만 이어서 스캔")
    span = f"{chunk[0]['id']} ~ {chunk[-1]['id']}" if chunk else "-"
    print(f"[청크 {k}/{n}] 워치리스트 {len(sources)}곳 → 이번 구간 {len(chunk)}곳 ({span})")

    log = {"mode": "scan-chunk", "started_at": started.isoformat(timespec="seconds"),
           "date": today.isoformat(), "apply": apply, "chunk": f"{k}/{n}",
           "chunk_sources": len(chunks[k - 1]), "scanned_sources": len(chunk),
           "time_budget": args.time_budget}
    seen, _ = load_seen()
    progress: dict = {}
    t0 = time.time()
    cands = discover(chunk, data.get("events", []), today, seen,
                     deadline=(time.monotonic() + args.time_budget), progress=progress)
    elapsed = time.time() - t0
    # 소스별 상태 집계 — 매트릭스 diff 가 신규/제거 의심/차단(401·403·418·429)/실패를 가른다.
    statuses = progress.get("statuses") or []
    remaining_ids = progress.get("remaining") or []
    ok_ids = sorted({st["id"] for st in statuses if st.get("http") == 200})
    ok_set = set(ok_ids)
    blocked_map = {st["id"]: {"id": st["id"], "brand": st["brand"], "domain": st.get("domain", ""),
                              "http": st.get("http")}
                   for st in statuses
                   if st.get("http") in BLOCK_CODES and st["id"] not in ok_set}
    failed_map = {st["id"]: {"id": st["id"], "brand": st["brand"], "domain": st.get("domain", ""),
                             "http": st.get("http"), "error": st.get("error")}
                  for st in statuses
                  if st.get("http") != 200 and st.get("http") not in BLOCK_CODES and st["id"] not in ok_set}
    if resume_ids and prev:
        # 이어서 스캔한 실행이면 이전 실행의 소스 상태와 합쳐 청크 전체 상태로 남긴다.
        for item in (prev.get("blocked") or []):
            blocked_map.setdefault(item["id"], item)
        for item in (prev.get("failed") or []):
            failed_map.setdefault(item["id"], item)
        ok_set |= {sid for sid in (prev.get("ok_ids") or [])}
        for sid in ok_set:
            blocked_map.pop(sid, None)
            failed_map.pop(sid, None)
        ok_ids = sorted(ok_set)
    meta = {
        "date": today.isoformat(), "chunk": f"{k}/{n}", "chunk_index": k, "chunk_count": n,
        "sources_total": len(sources), "chunk_sources": len(chunks[k - 1]),
        "scanned_sources": len(chunks[k - 1]) - len(remaining_ids),
        "first_id": span.split(" ~ ")[0], "last_id": span.split(" ~ ")[-1],
        "complete": not progress.get("stopped_early"),
        "remaining_ids": remaining_ids,
        "status_counts": {"ok": len(ok_ids), "blocked": len(blocked_map), "failed": len(failed_map)},
        "ok_ids": ok_ids,
        "blocked": list(blocked_map.values()),
        "failed": list(failed_map.values()),
        "scanned_at": now_kst().isoformat(timespec="seconds"),
        "elapsed_s": round(elapsed, 1),
    }
    added = 0
    if apply:
        added = merge_candidates(path, cands, meta)
        print(f"[청크 {k}/{n}] 후보 {len(cands)}건 → 파일 저장 +{added}건 · {path.relative_to(HERE)} · {elapsed:.1f}s")
    else:
        print(f"[청크 {k}/{n}] 후보 {len(cands)}건 · {elapsed:.1f}s (드라이런 — 파일 쓰지 않음)")
    for c in sorted(cands, key=lambda c: -c["score"])[:6]:
        print(f"      · {c['score']}점 {c['brand']:10} {c['title'][:44]}")
    if not meta["complete"]:
        print(f"      ! 시간 예산 {args.time_budget}s 초과 — 남은 {len(meta['remaining_ids'])}곳은"
              f" 같은 명령을 다시 실행하면 이어서 스캔합니다.")
    log.update({"candidates": len(cands), "added": added, "complete": meta["complete"],
                "remaining": len(meta["remaining_ids"]), "elapsed_s": round(elapsed, 1),
                "status": meta["status_counts"]})
    write_log(apply, started, f"-chunk{k}", log)
    print(f"\n결과: 청크 {k}/{n} · {meta['scanned_sources']}/{meta['chunk_sources']}곳 스캔 · 후보 {len(cands)}건"
          + (" · 미완료" if not meta["complete"] else ""))
    return 0


# ─────────────── 모드 2: 마무리(만료·점검·발굴·병합·빌드·배포) ───────────────
def run_finalize(args, today: date, data: dict, sources_doc: dict) -> int:
    apply = args.apply and not args.dry_run
    started = now_kst()
    log = {"mode": "finalize", "started_at": started.isoformat(timespec="seconds"),
           "date": today.isoformat(), "apply": apply, "push": args.push,
           "offline": args.offline, "no_discount": [], "no_period": []}
    events = data.get("events", [])
    before = len(events)
    homes = homes_by_id(sources_doc.get("sources", []))

    events, moved, archive, archived_added, url_fixed = step_expire_links(events, today, apply, homes)
    plat = sync_platform_deals(events, today, apply, sources_doc.get("sources", []), offline=args.offline)
    results, ended, dead, fallbacks = step_verify(events, today, args, log)

    # (b) 워치리스트 밖 발굴은 청크와 무관하므로 여기서 한 번만 돈다.
    discovered = {"candidates": [], "sources_ok": 0, "sources_all": 0}
    if args.offline or args.no_discover:
        print("[3/5] 신규 후보 (b) — 건너뜀")
    else:
        seen, seen_titles = load_seen()
        t0 = time.time()
        discovered = discover_new_sales(sources_doc, events, seen, seen_titles)
        dc = discovered["candidates"]
        print(f"[3/5] 신규 후보 (b) 뉴스·커뮤니티 — {discovered['sources_ok']}/"
              f"{discovered['sources_all']}소스 응답 · 후보 {len(dc)}건 · {time.time() - t0:.1f}s")
        for e in discovered.get("errors", []):
            print(f"      ! {e}")
        for c in [c for c in dc if c["brand"] and not c["known_brand"]][:10]:
            print(f"      + {c['score']}점 {c['brand']:10} {c['title'][:42]}")

    candidates, chunk_info = collect_chunks(today, args.merge_chunks)

    added = []
    if args.auto_add and candidates:
        added = auto_add(events, candidates, today, homes, sources_doc.get("sources", []))
        print(f"      → 자동 반영 {len(added)}건: {', '.join(added) if added else '없음'}")

    if args.archive_suspected and ended:
        ids = {x["id"] for x in ended}
        susp = [e for e in events if e["id"] in ids]
        for e in susp:
            e["_archive_reason"] = "ended_suspected"
        events = [e for e in events if e["id"] not in ids]
        archived_added += archive_events(archive, susp, today) if apply else len(susp)
        print(f"      → 종료 문구 확인 {len(susp)}건 아카이브")
        ended = [x for x in ended if x["id"] not in ids]

    if results and apply:
        apply_checks(events, results)

    stats = write_state(data, events, archive, today, apply, candidates, discovered, ended, dead,
                        {"archived_today": len(moved), "checked": len(results),
                         "auto_added": len(added), "chunks": chunk_info,
                         "platform_synced": plat["platform_synced"],
                         "platform_added": len(plat["platform_added"])})
    built = step_build(args, apply)
    deploy_note, changed = step_deploy(args, today, events, moved, results, added)

    log.update({"before": before, "after": len(events), "expired": len(moved),
                "archived_added": archived_added, "checked": len(results),
                "ended_suspected": len(ended), "dead_links": len(dead), "fallbacks": fallbacks,
                "url_fixed": url_fixed, "candidates": len(candidates), "auto_added": added,
                "discovered": len(discovered["candidates"]),
                "discovered_sources": f"{discovered['sources_ok']}/{discovered['sources_all']}",
                "chunks": chunk_info, "built": built, "deploy": deploy_note, "changed": changed,
                "platform_synced": plat["platform_synced"], "platform_added": plat["platform_added"],
                "platform_updated": plat["platform_updated"], "platform_errors": plat["platform_errors"],
                "platform_missing": plat["platform_missing"]})
    write_log(apply, started, "-final", log)
    print(f"\n결과: {before} → {len(events)}건 (만료 {len(moved)} · 종료의심 {len(ended)} · "
          f"죽은링크 {len(dead)} · 청크후보 {len(candidates)} · 발굴 {len(discovered['candidates'])})")
    return 0


# ─────────────── 모드 3: 기존 방식(전체를 한 번에) ───────────────
def run_full(args, today: date, data: dict, sources_doc: dict) -> int:
    apply = args.apply and not args.dry_run
    started = now_kst()
    log = {"started_at": started.isoformat(timespec="seconds"), "date": today.isoformat(),
           "apply": apply, "push": args.push, "offline": args.offline, "no_discount": [],
           "no_period": []}
    events = data.get("events", [])
    before = len(events)
    homes = homes_by_id(sources_doc.get("sources", []))

    events, moved, archive, archived_added, url_fixed = step_expire_links(events, today, apply, homes)
    plat = sync_platform_deals(events, today, apply, sources_doc.get("sources", []), offline=args.offline)
    results, ended, dead, fallbacks = step_verify(events, today, args, log)

    candidates, discovered = [], {"candidates": [], "sources_ok": 0, "sources_all": 0}
    if args.offline or args.no_discover:
        print("[3/5] 신규 후보 — 건너뜀")
    else:
        candidates, discovered = step_discover_full(sources_doc, events, today)

    added = []
    if args.auto_add and candidates:
        added = auto_add(events, candidates, today, homes, sources_doc.get("sources", []))
        print(f"      → 자동 반영 {len(added)}건: {', '.join(added) if added else '없음'}")

    if args.archive_suspected and ended:
        ids = {x["id"] for x in ended}
        susp = [e for e in events if e["id"] in ids]
        events = [e for e in events if e["id"] not in ids]
        archived_added += archive_events(archive, susp, today) if apply else len(susp)
        print(f"      → 종료 문구 확인 {len(susp)}건 아카이브")
        ended = [x for x in ended if x["id"] not in ids]

    if results and apply:
        apply_checks(events, results)

    write_state(data, events, archive, today, apply, candidates, discovered, ended, dead,
                {"archived_today": len(moved), "checked": len(results),
                 "auto_added": len(added), "platform_synced": plat["platform_synced"],
                 "platform_added": len(plat["platform_added"])})
    built = step_build(args, apply)
    deploy_note, changed = step_deploy(args, today, events, moved, results, added)

    log.update({"before": before, "after": len(events), "expired": len(moved),
                "archived_added": archived_added, "checked": len(results),
                "ended_suspected": len(ended), "dead_links": len(dead), "fallbacks": fallbacks,
                "url_fixed": url_fixed, "candidates": len(candidates), "auto_added": added,
                "discovered": len(discovered["candidates"]),
                "discovered_sources": f"{discovered['sources_ok']}/{discovered['sources_all']}",
                "built": built, "deploy": deploy_note, "changed": changed,
                "platform_synced": plat["platform_synced"], "platform_added": plat["platform_added"],
                "platform_updated": plat["platform_updated"], "platform_errors": plat["platform_errors"],
                "platform_missing": plat["platform_missing"]})
    write_log(apply, started, "", log)
    print(f"\n결과: {before} → {len(events)}건 (만료 {len(moved)} · 종료의심 {len(ended)} · "
          f"죽은링크 {len(dead)} · 후보 {len(candidates)} · 발굴 {len(discovered['candidates'])})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="소문(SOMUN) 일일 갱신")
    ap.add_argument("--apply", action="store_true", help="파일을 실제로 갱신")
    ap.add_argument("--dry-run", action="store_true", help="판정만 (기본값)")
    ap.add_argument("--push", action="store_true", help="배포 저장소 동기화 + 커밋·푸시")
    ap.add_argument("--deploy-dir", default=None, help="배포 저장소 경로")
    ap.add_argument("--date", default=None, help="오늘로 쓸 날짜 YYYY-MM-DD (테스트)")
    ap.add_argument("--offline", action="store_true", help="네트워크 점검 생략")
    ap.add_argument("--no-discover", action="store_true", help="신규 후보 수집 생략")
    ap.add_argument("--auto-add", action="store_true", help="점수 3점 이상 후보 자동 반영")
    ap.add_argument("--archive-suspected", action="store_true", help="종료 문구 확인 건도 아카이브")
    ap.add_argument("--limit", type=int, default=None, help="점검할 세일 수 제한(테스트)")
    ap.add_argument("--no-build", action="store_true", help="빌드 생략(테스트)")
    ap.add_argument("--no-reader", action="store_true",
                    help="봇 차단 시 마지막 렌더링 텍스트 폴백(r.jina.ai) 생략")
    ap.add_argument("--scan-chunk", default=None, metavar="K/N",
                    help="워치리스트를 N등분해 K번째 구간만 스캔하고 "
                         ".tmp/chunk-YYYY-MM-DD-K.json 에 저장(만료·점검·빌드·푸시 없음)")
    ap.add_argument("--finalize", action="store_true",
                    help="청크 결과를 병합해 마무리 — 만료·링크 점검·공식몰 점검·뉴스 발굴·"
                         "병합·빌드·(--push 면) 배포")
    ap.add_argument("--merge-chunks", type=int, default=None, metavar="N",
                    help="--finalize 에서 기대하는 청크 수(누락 점검용). 생략하면 있는 파일만 쓴다")
    ap.add_argument("--time-budget", type=int, default=240, metavar="SEC",
                    help="--scan-chunk 한 번에 쓸 시간 예산(기본 240초). 넘으면 다음 실행에서 이어서")
    args = ap.parse_args()

    apply = args.apply and not args.dry_run
    if args.push and not apply:
        print("--push 는 --apply 와 함께 써야 합니다.", file=sys.stderr)
        return 2
    if args.scan_chunk and args.finalize:
        print("--scan-chunk 와 --finalize 는 함께 쓸 수 없습니다.", file=sys.stderr)
        return 2
    today = date.fromisoformat(args.date) if args.date else now_kst().date()

    data = read_json(EVENTS)
    if not data:
        print("events.json 을 읽지 못했습니다.", file=sys.stderr)
        return 2
    sources_doc = read_json(SOURCES, {}) or {}

    if args.scan_chunk:
        return run_scan_chunk(args, today, data, sources_doc)
    if args.finalize:
        return run_finalize(args, today, data, sources_doc)
    return run_full(args, today, data, sources_doc)


if __name__ == "__main__":
    sys.exit(main())
