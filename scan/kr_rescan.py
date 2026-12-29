#!/usr/bin/env python3
"""
공기계(Termux, 한국 가정용 IP)용 소문 2차 재스캔 스크립트 v3.

- `--auto`(기본): scan-state 의 summary.json → diff_file 의 blocked + failed 를 자동으로 받아
  한국 IP 로 다시 조회하고, 결과를 scan-state 의
  `kr-rescan/latest.json`(이번 회차 누적) · `kr-rescan/YYYY-MM-DD.json`(그날 누적)에 업로드한다.
- 우선순위: events.json 등재 도메인 → prev_candidates > 0 → blocked → failed.
- 대량 차단 안전장치: --max-items(기본 500) · --time-budget(기본 1800초).
  같은 회차에서 다시 실행하면 이미 끝난 도메인은 건너뛰고 남은 대상부터 이어서 처리한다.
- sale_page 우선 조회 + curl_cffi 브라우저 TLS 프로파일 순환 + SSL 폴백 + 챌린지 오탐 방지(v2 그대로).
- 토큰: SOMUN_TOKEN 환경변수 → ~/.config/somun/token → ~/.somun_token 순.
  토큰이 없어도 `--dry-run`(또는 `--no-push`)로 공개 읽기 + 로컬 JSON 저장만으로 시험할 수 있다.
"""
import argparse
import base64
import concurrent.futures
import datetime as dt
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except Exception:
    cffi_requests = None
    HAS_CFFI = False

VERSION = "3.0"
REPO = "Arista-Network/somun"
BRANCH = "scan-state"
MAIN_BRANCH = "main"
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}"
TOKEN_PATHS = (
    os.path.expanduser("~/.config/somun/token"),
    os.path.expanduser("~/.somun_token"),
)
MAX_WORKERS = 10
TIMEOUT = 12
DEFAULT_MAX_ITEMS = 500
DEFAULT_TIME_BUDGET = 1800
DEFAULT_WAIT = 900
UA_GH = f"somun-kr-rescan/{VERSION}"
KST = dt.timezone(dt.timedelta(hours=9))

CFFI_PROFILES = ("chrome", "chrome131_android", "chrome124", "safari180", "chrome150")
# Cloudflare가 chrome150 지문을 간헐적으로 통과시키는 곳(wrangler.com 등)이 있어
# 차단된 경우 chrome150을 조금 더 시도한다.
CFFI_RETRY_PROFILES = ("chrome150",) * 5
BLOCK_STATUSES = {401, 403, 406, 429, 451, 503}

UA = (
    "Mozilla/5.0 (Linux; Android 14; SM-S928N) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36"
)
BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.6,en;q=0.4",
}
SALE_RE = re.compile(
    r"(세일|할인|특가|프로모션|기획전|이벤트|타임딜|클리어런스|시즌오프|\bsale\b|\boff\b|%\s*(?:할인|off))",
    re.I,
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
CHALLENGE_RE = re.compile(
    r"(Just a moment\.\.\.|Attention Required! \| Cloudflare|Access Denied.*Akamai|"
    r"captcha-delivery\.com|Powered and protected by Privacy)",
    re.I,
)


# ---------------------------------------------------------------------------
# 토큰 · GitHub 읽기/쓰기
# ---------------------------------------------------------------------------

def find_token(token_file=None):
    tok = os.environ.get("SOMUN_TOKEN", "").strip()
    if tok:
        return tok
    if token_file:
        p = os.path.expanduser(token_file)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return f.read().strip()
        return ""
    for p in TOKEN_PATHS:
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                t = f.read().strip()
            if t:
                return t
    return ""


def gh_api(method, path, token, payload=None, raw=False, timeout=60):
    url = f"https://api.github.com/repos/{REPO}/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
        "User-Agent": UA_GH,
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
    if raw:
        return body
    return json.loads(body.decode("utf-8")) if body else {}


def fetch_json(rel_path, ref, token):
    """scan-state/main 의 JSON 을 읽는다. 토큰 있으면 API(신선), 없으면 공개 raw."""
    if token:
        try:
            body = gh_api("GET", f"contents/{rel_path}?ref={ref}", token, raw=True)
            return json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            # API 오류(크기 제한 등)는 raw 폴백
    raw_url = f"{RAW_BASE}/{ref}/{rel_path}"
    req = urllib.request.Request(raw_url, headers={"User-Agent": UA_GH})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_json_opt(rel_path, ref, token):
    """파일이 없으면(404) None."""
    try:
        return fetch_json(rel_path, ref, token)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def gh_put_json(rel_path, obj, message, token, retries=3):
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    last_err = None
    for attempt in range(1, retries + 1):
        sha = None
        try:
            existing = gh_api("GET", f"contents/{rel_path}?ref={BRANCH}", token)
            sha = existing.get("sha")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                last_err = e
                break
        payload = {
            "message": message,
            "content": base64.b64encode(raw).decode("ascii"),
            "branch": BRANCH,
        }
        if sha:
            payload["sha"] = sha
        try:
            return gh_api("PUT", f"contents/{rel_path}", token, payload, timeout=120)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            last_err = RuntimeError(f"HTTP {e.code} {body}")
            if e.code in (409, 422, 500, 502, 503) and attempt < retries:
                time.sleep(2 * attempt)
                continue
            raise RuntimeError(f"업로드 실패 {rel_path}: HTTP {e.code} {body}") from None
    raise RuntimeError(f"업로드 실패 {rel_path}: {last_err}")


# ---------------------------------------------------------------------------
# 대상 수집 · 우선순위
# ---------------------------------------------------------------------------

def _norm_host(url):
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower().strip(".")
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def _root_domain(host):
    """co.kr·com.au 같은 2단계 공공 접미사를 포함한 대표 도메인."""
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in (
        "co", "com", "ac", "go", "or", "ne", "re", "net", "org", "edu",
    ):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def load_event_domains(token):
    """main 브랜치 events.json 에 등재된 카드의 도메인 집합."""
    try:
        ev = fetch_json("events.json", MAIN_BRANCH, token)
    except Exception as e:
        print(f"경고: events.json 로드 실패({type(e).__name__}) - 이벤트 우선순위는 생략")
        return set()
    doms = set()
    for it in ev.get("events") or []:
        for key in ("url", "evidence_url", "note_link"):
            u = it.get(key)
            if isinstance(u, str) and u.startswith(("http://", "https://")):
                host = _norm_host(u)
                if host:
                    doms.add(host)
                    doms.add(_root_domain(host))
    return doms


def load_sale_page_map(token):
    try:
        data = fetch_json("scan/sources.json", MAIN_BRANCH, token)
        mapping = {}
        for s in data.get("sources") or []:
            d = (s.get("domain") or "").strip().lower()
            sp = (s.get("sale_page") or "").strip()
            if d and sp.startswith(("http://", "https://")):
                mapping[d] = sp
        return mapping
    except Exception as e:
        print(f"경고: scan/sources.json sale_page 로드 실패({type(e).__name__}) - 홈 URL만 사용")
        return {}


def is_event_domain(domain, event_domains):
    return domain in event_domains or _root_domain(domain) in event_domains


def collect_targets(diff, event_domains, only_important=False):
    """diff 의 blocked + failed 를 도메인 기준으로 합치고 우선순위 순으로 정렬한다."""
    targets = {}
    for bucket in ("blocked", "failed"):
        for it in diff.get(bucket) or []:
            d = (it.get("domain") or "").strip().lower()
            if not d or d in targets:
                continue
            rec = dict(it)
            rec["domain"] = d
            rec["bucket"] = bucket
            targets[d] = rec

    def sort_key(it):
        d = it["domain"]
        prev = int(it.get("prev_candidates") or 0)
        return (
            0 if is_event_domain(d, event_domains) else 1,
            0 if prev > 0 else 1,
            0 if it["bucket"] == "blocked" else 1,
            -prev,
            d,
        )

    ordered = sorted(targets.values(), key=sort_key)
    if only_important:
        ordered = [
            it for it in ordered
            if is_event_domain(it["domain"], event_domains) or int(it.get("prev_candidates") or 0) > 0
        ]

    tiers = {"events": 0, "prev>0": 0, "blocked": 0, "failed": 0}
    for it in ordered:
        d = it["domain"]
        if is_event_domain(d, event_domains):
            tiers["events"] += 1
        elif int(it.get("prev_candidates") or 0) > 0:
            tiers["prev>0"] += 1
        elif it["bucket"] == "blocked":
            tiers["blocked"] += 1
        else:
            tiers["failed"] += 1
    return ordered, tiers


# ---------------------------------------------------------------------------
# 스캔 로직 (v2 그대로: sale_page 우선 + curl_cffi 프로파일 순환 + SSL 폴백)
# ---------------------------------------------------------------------------

def parse_html_summary(text):
    m = TITLE_RE.search(text)
    title = re.sub(r"\s+", " ", m.group(1)).strip()[:120] if m else ""
    hits = len(SALE_RE.findall(text))
    is_challenge = bool(CHALLENGE_RE.search(text[:8000])) and len(text) < 40000
    return title, hits, is_challenge


def build_candidates(domain, item, sale_page_map):
    urls = []
    seen = set()
    sp = (item.get("sale_page") or sale_page_map.get(domain) or "").strip()
    if sp.startswith(("http://", "https://")):
        urls.append(("sale_page", sp))
        seen.add(sp)
    hosts = [domain]
    # apex 도메인이 NXDOMAIN이고 www.만 응답하는 곳(예: bbcearthapparel.com) 폴백.
    # DNS가 풀리는 도메인에는 후보를 늘리지 않는다(실패 소스의 재시도 시간을 줄이기 위해).
    if not domain.startswith("www.") and domain.count(".") <= 2:
        try:
            socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM)
        except OSError:
            hosts.append(f"www.{domain}")
    for scheme in ("https", "http"):
        for host in hosts:
            u = f"{scheme}://{host}/"
            if u not in seen:
                urls.append(("home_www" if host != domain else "home", u))
                seen.add(u)
    return urls


def cffi_follow_manual(url, profile, verify_ssl):
    """curl_cffi가 상대/비정규 Location을 못 풀 때("No host present") 직접 리다이렉트를 따라간다."""
    cur = url
    for _ in range(5):
        resp = cffi_requests.get(
            cur,
            impersonate=profile,
            headers=BASE_HEADERS,
            timeout=TIMEOUT,
            allow_redirects=False,
            verify=verify_ssl,
        )
        code = resp.status_code
        loc = (resp.headers.get("location") or "").strip()
        if 300 <= code < 400 and loc:
            nxt = urllib.parse.urljoin(cur, loc)
            if not urllib.parse.urlparse(nxt).netloc:
                raise ValueError(f"redirect without host: {loc[:80]}")
            cur = nxt
            continue
        return resp, cur
    raise ValueError("too many redirects")


def try_cffi(url_kind, url, item, entry_id, brand, domain):
    last_blocked_code = None
    last_err = None
    for profile in CFFI_PROFILES + CFFI_RETRY_PROFILES:
        for verify_ssl in (True, False):
            try:
                try:
                    resp = cffi_requests.get(
                        url,
                        impersonate=profile,
                        headers=BASE_HEADERS,
                        timeout=TIMEOUT,
                        allow_redirects=True,
                        verify=verify_ssl,
                    )
                except Exception as e0:
                    err0 = str(e0)
                    if ("redirect target URL could not be parsed" in err0
                            or "No host present" in err0
                            or type(e0).__name__ == "InvalidURL"):
                        resp, _final = cffi_follow_manual(url, profile, verify_ssl)
                    else:
                        raise
                code = resp.status_code
                if code in BLOCK_STATUSES:
                    last_blocked_code = code
                    # SSL 비검증 재시도는 SSL 에러일 때만 의미 있음
                    break
                if 200 <= code < 400:
                    text = resp.text[:160_000]
                    title, hits, is_challenge = parse_html_summary(text)
                    if is_challenge:
                        last_blocked_code = code
                        break
                    out = {
                        "id": entry_id,
                        "brand": brand,
                        "domain": domain,
                        "status": "ok",
                        "http": code,
                        "url_kind": url_kind,
                        "method": f"curl_cffi:{profile}",
                        "final_url": str(getattr(resp, "url", url)),
                        "title": title,
                        "sale_hits": hits,
                        "prev_http": item.get("http"),
                        "prev_candidates": item.get("prev_candidates", 0),
                    }
                    if not verify_ssl:
                        out["ssl_fallback"] = True
                    return out, None, None
                last_err = f"HTTPError {code}"
                break
            except Exception as e:
                err_s = str(e)
                is_ssl = ("SSL" in type(e).__name__) or ("certificate" in err_s.lower()) or ("ssl" in err_s.lower())
                last_err = f"cffi:{profile}:{type(e).__name__}: {err_s[:100]}"
                if is_ssl and verify_ssl:
                    continue
                break
    return None, last_blocked_code, last_err


def try_urllib(url_kind, url, item, entry_id, brand, domain):
    req = urllib.request.Request(
        url,
        headers={**BASE_HEADERS, "User-Agent": UA},
    )
    ctx = ssl.create_default_context()
    for verify_ssl in (True, False):
        use_ctx = ctx if verify_ssl else ssl._create_unverified_context()
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=use_ctx) as resp:
                code = resp.getcode()
                text = resp.read(160_000).decode("utf-8", errors="replace")
                title, hits, is_challenge = parse_html_summary(text)
                if is_challenge:
                    return None, code, None
                out = {
                    "id": entry_id,
                    "brand": brand,
                    "domain": domain,
                    "status": "ok",
                    "http": code,
                    "url_kind": url_kind,
                    "method": "urllib",
                    "final_url": resp.geturl(),
                    "title": title,
                    "sale_hits": hits,
                    "prev_http": item.get("http"),
                    "prev_candidates": item.get("prev_candidates", 0),
                }
                if not verify_ssl:
                    out["ssl_fallback"] = True
                return out, None, None
        except urllib.error.HTTPError as e:
            if e.code in BLOCK_STATUSES:
                return None, e.code, None
            return None, None, f"HTTPError {e.code}"
        except Exception as e:
            err_s = str(e)
            is_ssl = ("CERTIFICATE_VERIFY_FAILED" in err_s) or ("SSL" in type(e).__name__)
            if is_ssl and verify_ssl:
                continue
            return None, None, f"{type(e).__name__}: {err_s[:120]}"
    return None, None, "unknown"


def check_one(args):
    item, sale_page_map = args
    domain = (item.get("domain") or "").strip().lower()
    entry_id = item.get("id") or domain
    brand = item.get("brand") or domain
    if not domain:
        return {"id": entry_id, "brand": brand, "domain": domain, "status": "failed", "http": None, "error": "empty_domain"}

    candidates = build_candidates(domain, item, sale_page_map)
    last_blocked = None
    last_err = None

    for url_kind, url in candidates:
        if HAS_CFFI:
            ok_res, b_code, err = try_cffi(url_kind, url, item, entry_id, brand, domain)
            if ok_res:
                return ok_res
            if b_code is not None:
                last_blocked = b_code
            if err:
                last_err = err
        else:
            ok_res, b_code, err = try_urllib(url_kind, url, item, entry_id, brand, domain)
            if ok_res:
                return ok_res
            if b_code is not None:
                last_blocked = b_code
            if err:
                last_err = err

    if last_blocked is not None:
        return {
            "id": entry_id,
            "brand": brand,
            "domain": domain,
            "status": "blocked",
            "http": last_blocked,
            "prev_http": item.get("http"),
            "prev_candidates": item.get("prev_candidates", 0),
        }
    return {
        "id": entry_id,
        "brand": brand,
        "domain": domain,
        "status": "failed",
        "http": None,
        "error": last_err or "unknown",
        "prev_http": item.get("http"),
        "prev_candidates": item.get("prev_candidates", 0),
    }


# ---------------------------------------------------------------------------
# 실행 · 집계 · 업로드
# ---------------------------------------------------------------------------

def expected_round(now_kst):
    """지금 시각 기준으로 가장 최근에 이미 돌았어야 할 회차 (00:17·18:17 KST 트리거)."""
    slot = "00" if now_kst.hour < 18 else "18"
    return now_kst.strftime("%Y-%m-%d"), slot


def run_checks(target_list, sale_page_map, workers, time_budget_s):
    results = []
    total = len(target_list)
    budget_hit = False
    deadline = (time.monotonic() + time_budget_s) if time_budget_s and time_budget_s > 0 else None
    run_counts = {"ok": 0, "blocked": 0, "failed": 0}

    ex = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    try:
        it = iter(target_list)
        pending = {}
        exhausted = False

        def submit_next():
            nonlocal exhausted
            if exhausted:
                return
            try:
                item = next(it)
            except StopIteration:
                exhausted = True
                return
            pending[ex.submit(check_one, (item, sale_page_map))] = item

        for _ in range(min(workers, total)):
            submit_next()

        while pending:
            timeout = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    budget_hit = True
                    break
                timeout = remaining
            done, _ = concurrent.futures.wait(
                pending, timeout=timeout, return_when=concurrent.futures.FIRST_COMPLETED
            )
            if not done:
                budget_hit = True
                break
            for fut in done:
                item = pending.pop(fut)
                try:
                    res = fut.result()
                except Exception as e:
                    res = {
                        "id": item.get("id") or item.get("domain"),
                        "brand": item.get("brand") or item.get("domain"),
                        "domain": item.get("domain"),
                        "status": "failed",
                        "http": None,
                        "error": f"worker:{type(e).__name__}: {str(e)[:120]}",
                        "prev_http": item.get("http"),
                        "prev_candidates": item.get("prev_candidates", 0),
                    }
                results.append(res)
                run_counts[res["status"]] = run_counts.get(res["status"], 0) + 1
                n = len(results)
                if n % 100 == 0 or n == total:
                    print(
                        f"  진행 {n}/{total} -> ok={run_counts['ok']} blocked={run_counts['blocked']} failed={run_counts['failed']}",
                        flush=True,
                    )
                submit_next()
    finally:
        try:
            ex.shutdown(wait=False, cancel_futures=True)
        except TypeError:  # Python < 3.9
            ex.shutdown(wait=False)
    return results, budget_hit


def count_status(rows):
    c = {"ok": 0, "blocked": 0, "failed": 0}
    for r in rows:
        s = r.get("status") or "failed"
        c[s] = c.get(s, 0) + 1
    return c


def parse_args(argv):
    p = argparse.ArgumentParser(
        description="소문 공기계(국내 IP) 재스캔 v3 — scan-state 의 blocked+failed 를 자동으로 받아 재조회·업로드"
    )
    p.add_argument("--auto", action="store_true", help="(기본 동작) summary.json → diff_file 의 blocked+failed 자동 수집")
    p.add_argument("--diff-file", default=None, help="수동 지정: candidates/diff-YYYY-MM-DD-HH.json (로컬 파일 경로도 가능)")
    p.add_argument("--max-items", type=int, default=DEFAULT_MAX_ITEMS, help=f"이번 실행 최대 재스캔 수 (기본 {DEFAULT_MAX_ITEMS}, 0=무제한)")
    p.add_argument("--all", action="store_true", help="--max-items 무제한 (전체 대상)")
    p.add_argument("--only-important", action="store_true", help="events.json 등재 도메인 + prev_candidates>0 만 대상")
    p.add_argument("--retry-failed", action="store_true", help="같은 회차에서 이전에 failed 로 끝난 도메인도 다시 시도")
    p.add_argument("--wait", type=int, default=DEFAULT_WAIT, help=f"최신 회차 summary 대기 최대 초 (기본 {DEFAULT_WAIT}, 0=대기 안 함)")
    p.add_argument("--time-budget", type=int, default=DEFAULT_TIME_BUDGET, help=f"이번 실행 스캔 시간 상한 초 (기본 {DEFAULT_TIME_BUDGET}, 0=무제한)")
    p.add_argument("--workers", type=int, default=MAX_WORKERS, help=f"동시 요청 수 (기본 {MAX_WORKERS})")
    p.add_argument("--timeout", type=float, default=TIMEOUT, help=f"요청 타임아웃 초 (기본 {TIMEOUT})")
    p.add_argument("--dry-run", action="store_true", help="업로드 생략, 로컬 JSON만 저장")
    p.add_argument("--no-push", action="store_true", help="GitHub 업로드 생략(로컬 JSON 저장)")
    p.add_argument("--out", default=None, help="--dry-run/--no-push 로컬 저장 경로")
    p.add_argument("--token-file", default=None, help="GitHub 토큰 파일 경로 (기본 ~/.config/somun/token 또는 ~/.somun_token)")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv if argv is not None else sys.argv[1:])
    global TIMEOUT
    TIMEOUT = args.timeout
    no_push = args.dry_run or args.no_push

    token = find_token(args.token_file)
    if args.token_file and not token:
        sys.exit(f"ERROR: 토큰 파일이 없거나 비어 있습니다: {args.token_file}")
    if not token and not no_push:
        sys.exit(
            "ERROR: GitHub 토큰이 없습니다. ~/.config/somun/token(권장) 또는 ~/.somun_token 에 저장하거나 "
            "SOMUN_TOKEN 환경변수를 쓰세요. 토큰 없이 시험하려면 --dry-run --no-push."
        )
    if not token:
        print("토큰 없음 → 공개 읽기(raw.githubusercontent.com) + 업로드 생략 모드")

    now_kst = dt.datetime.now(KST)
    summary = {}
    diff_path = None

    if args.diff_file:
        if os.path.exists(args.diff_file):
            with open(args.diff_file, "r", encoding="utf-8") as f:
                diff = json.load(f)
            diff_path = args.diff_file
        else:
            diff_path = args.diff_file
            diff = fetch_json(diff_path, BRANCH, token)
        m = re.search(r"diff-(\d{4}-\d{2}-\d{2})-(\d{2})\.json", os.path.basename(diff_path))
        date_str, slot = (m.group(1), m.group(2)) if m else (now_kst.strftime("%Y-%m-%d"), "00")
    else:
        exp_date, exp_slot = expected_round(now_kst)
        deadline = time.monotonic() + max(0, args.wait)
        while True:
            try:
                summary = fetch_json("summary.json", BRANCH, token)
            except Exception as e:
                print(f"  summary.json 읽기 실패: {type(e).__name__}: {e}")
                summary = {}
            cur = (summary.get("date"), str(summary.get("slot") or "").zfill(2)) if summary else None
            if cur == (exp_date, exp_slot):
                break
            if args.wait <= 0 or time.monotonic() >= deadline:
                break
            got = f"{cur[0]} {cur[1]}" if cur else "없음"
            print(f"  최신 회차({exp_date} {exp_slot}) summary 대기 중… 현재 {got} (남은 대기 {int(deadline - time.monotonic())}초)", flush=True)
            time.sleep(15)
        if not summary:
            sys.exit("ERROR: scan-state summary.json 을 읽지 못했습니다.")
        cur_date = summary.get("date")
        cur_slot = str(summary.get("slot") or "00").zfill(2)
        if (cur_date, cur_slot) != (exp_date, exp_slot):
            print(f"경고: 최신 summary 는 {cur_date} {cur_slot} 회차입니다(기대 {exp_date} {exp_slot}). 이 회차로 진행합니다.")
        diff_path = summary.get("diff_file")
        if not diff_path:
            sys.exit("ERROR: summary.json 에 diff_file 이 없습니다.")
        date_str, slot = str(cur_date), cur_slot
        diff = fetch_json(diff_path, BRANCH, token)

    # 로컬 파일 경로(--diff-file)로 시험할 때도 scan-state 기록과 같은 모양이 되도록 라벨 정규화
    diff_label = os.path.basename(diff_path) if os.path.isabs(diff_path) else diff_path

    # 같은 회차의 이전 국내IP 재스캔 결과(이어하기용) — 없으면 새 회차
    prev_state = None
    try:
        prev_state = fetch_json_opt("kr-rescan/latest.json", BRANCH, token)
    except Exception as e:
        print(f"경고: kr-rescan/latest.json 읽기 실패({type(e).__name__}) - 새로 시작")
    same_round = bool(
        prev_state and prev_state.get("schema") == 3 and prev_state.get("source_diff")
        and os.path.basename(str(prev_state.get("source_diff"))) == os.path.basename(diff_label)
    )
    prev_results = (prev_state.get("results") or []) if same_round else []

    done_domains = set()
    for r in prev_results:
        if r.get("status") == "failed" and args.retry_failed:
            continue
        d = (r.get("domain") or "").strip().lower()
        if d:
            done_domains.add(d)

    event_domains = load_event_domains(token)
    all_targets, tiers = collect_targets(diff, event_domains, only_important=args.only_important)

    # 이전 회차가 미완료(pending_remaining>0)였다면, 그 회차 결과 중 이번 대상에 해당하는 것을 씨앗으로 이어받는다.
    # → 같은 상위 도메인만 반복하지 않고 다음 순위부터 계속하며, latest.json 결과에는 이어서 함께 남는다.
    carried_from = None
    carried_count = 0
    if (
        not same_round and prev_state and prev_state.get("schema") == 3
        and int(prev_state.get("pending_remaining") or 0) > 0
    ):
        target_doms = {it["domain"] for it in all_targets}
        seed = []
        for r in prev_state.get("results") or []:
            if r.get("status") == "failed" and args.retry_failed:
                continue
            d = (r.get("domain") or "").strip().lower()
            if d and d in target_doms and d not in done_domains:
                seed.append(r)
                done_domains.add(d)
        if seed:
            prev_results = seed
            carried_from = prev_state.get("source_diff")
            carried_count = len(seed)

    pending = [it for it in all_targets if it["domain"] not in done_domains]

    engine = f"curl_cffi({len(CFFI_PROFILES)} profiles)" if HAS_CFFI else "urllib"
    print(f"[{now_kst.strftime('%Y-%m-%d %H:%M:%S KST')}] kr_rescan v{VERSION} · 회차: {diff_label} ({date_str} {slot}) · 엔진: {engine}")
    if summary:
        print(f"  summary generated_at={summary.get('generated_at')} · run={summary.get('run_url')}")
    dcounts = diff.get("counts") or {}
    print(
        f"  diff counts: ok={dcounts.get('ok')} blocked={dcounts.get('blocked')} failed={dcounts.get('failed')} "
        f"→ 대상 {len(all_targets)}곳 (이벤트 {tiers['events']} · prev>0 {tiers['prev>0']} · blocked {tiers['blocked']} · failed {tiers['failed']})"
    )
    if same_round:
        note_s = " (같은 회차 이어하기)"
    elif carried_count:
        note_s = f" (이전 미완료 회차 {carried_from} 에서 이어받음)"
    else:
        note_s = " (새 회차)"
    print(f"  이미 처리된 도메인: {len(done_domains)}곳" + note_s)
    print(f"  남은 대상: {len(pending)}곳")

    if not pending:
        print("이번 회차에 재스캔할 남은 대상이 없습니다. (이미 모두 처리됨)")
        return

    limit = len(pending) if (args.all or args.max_items <= 0) else min(args.max_items, len(pending))
    batch = pending[:limit]
    print(f"  이번 실행: 상위 {len(batch)}곳 재스캔 (동시 {args.workers}, 시간상한 {args.time_budget or '무제한'}초)")

    sale_page_map = load_sale_page_map(token)
    print(f"  sale_page 맵 로드: {len(sale_page_map)}곳")

    new_results, budget_hit = run_checks(batch, sale_page_map, args.workers, args.time_budget)
    for r in new_results:
        r["source_diff"] = diff_label

    merged = {}
    for r in prev_results:
        d = (r.get("domain") or "").strip().lower()
        if d:
            merged[d] = r
    for r in new_results:
        merged[(r.get("domain") or "").strip().lower()] = r
    merged_list = list(merged.values())

    done_after = set(done_domains) | {(r.get("domain") or "").strip().lower() for r in new_results}
    remaining = sum(
        1 for it in pending if (it.get("domain") or "").strip().lower() not in done_after
    )

    counts = count_status(merged_list)
    run_counts = count_status(new_results)
    recovered_sales = [
        r.get("domain") for r in merged_list
        if r.get("status") == "ok" and (r.get("sale_hits") or 0) > 0
    ]
    now_iso = dt.datetime.now(KST).isoformat(timespec="seconds")

    latest_obj = {
        "schema": 3,
        "version": VERSION,
        "engine": engine,
        "generated_at": now_iso,
        "first_run_at": (prev_state.get("first_run_at") if same_round and prev_state.get("first_run_at") else now_iso),
        "source_diff": diff_label,
        "source_diff_generated_at": summary.get("generated_at"),
        "summary_run_url": summary.get("run_url"),
        "date": date_str,
        "slot": slot,
        "targets_total": len(all_targets),
        "targets_filter": "only_important" if args.only_important else "all",
        "carried_from": carried_from,
        "carried_count": carried_count,
        "attempted": len(merged_list),
        "attempted_this_run": len(new_results),
        "pending_remaining": remaining,
        "partial": remaining > 0,
        "time_budget_hit": budget_hit,
        "counts": counts,
        "counts_this_run": run_counts,
        "recovered_with_sales": recovered_sales,
        "results": merged_list,
    }

    ok_rate = (counts["ok"] / len(merged_list) * 100.0) if merged_list else 0.0
    print(f"  이번 실행 결과: ok={run_counts['ok']} blocked={run_counts['blocked']} failed={run_counts['failed']}")
    print(f"  회차 누적: ok={counts['ok']} blocked={counts['blocked']} failed={counts['failed']} (복구율 {ok_rate:.1f}%, {len(merged_list)}/{len(all_targets)}곳)")
    if budget_hit:
        print("  시간 상한 도달로 중단됨 - 다시 실행하면 남은 대상부터 이어서 진행합니다.")
    if remaining > 0:
        print(f"  남은 대상 {remaining}곳 - 다음 실행에서 이어서 처리")

    if no_push:
        out_path = args.out or f"kr-rescan-dryrun-{date_str}-{slot}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(latest_obj, f, ensure_ascii=False, indent=2)
        print(f"[dry-run/no-push] 업로드 생략 · 로컬 저장: {out_path} ({os.path.getsize(out_path)} bytes)")
        preview = {k: v for k, v in latest_obj.items() if k not in ("results", "recovered_with_sales")}
        preview["recovered_with_sales_count"] = len(recovered_sales)
        preview["results_preview"] = [
            {k: r.get(k) for k in ("domain", "status", "http", "url_kind", "method", "sale_hits", "prev_http")}
            for r in new_results[:10]
        ]
        print(json.dumps(preview, ensure_ascii=False, indent=2))
        return

    # 일별 누적 파일 (그날 두 회차 병합)
    daily_path = f"kr-rescan/{date_str}.json"
    daily_prev = None
    try:
        daily_prev = fetch_json_opt(daily_path, BRANCH, token)
    except Exception as e:
        print(f"경고: {daily_path} 읽기 실패({type(e).__name__}) - 새로 작성")
    daily_map = {}
    for r in (daily_prev or {}).get("results") or []:
        d = (r.get("domain") or "").strip().lower()
        if d:
            daily_map[d] = r
    for r in new_results:
        daily_map[(r.get("domain") or "").strip().lower()] = r
    daily_list = list(daily_map.values())
    daily_diffs = sorted(set(((daily_prev or {}).get("source_diffs") or []) + [diff_label]))
    daily_obj = {
        "schema": 3,
        "version": VERSION,
        "engine": engine,
        "date": date_str,
        "updated_at": now_iso,
        "source_diffs": daily_diffs,
        "counts": count_status(daily_list),
        "total": len(daily_list),
        "results": daily_list,
    }

    msg = (
        f"kr-rescan v3 {date_str}-{slot}: +{len(new_results)} "
        f"(이번 ok={run_counts['ok']} blocked={run_counts['blocked']} failed={run_counts['failed']}) · "
        f"회차 누적 ok={counts['ok']} blocked={counts['blocked']} failed={counts['failed']} · 남은 {remaining}곳"
    )
    print(f"업로드 중: kr-rescan/latest.json ({len(json.dumps(latest_obj, ensure_ascii=False)):,} chars)")
    gh_put_json("kr-rescan/latest.json", latest_obj, msg, token)
    print(f"업로드 중: {daily_path} ({len(daily_list)}곳)")
    gh_put_json(daily_path, daily_obj, msg + f" · 일별 누적 {len(daily_list)}곳", token)
    print(f"업로드 완료: kr-rescan/latest.json · {daily_path}")


if __name__ == "__main__":
    main()
