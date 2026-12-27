#!/usr/bin/env python3
"""
공기계(Termux, 한국 가정용 IP)용 소문 2차 재스캔 스크립트.
- GitHub Actions가 scan-state 브랜치에 올려 둔 최신 diff의 blocked + failed만
  한국 IP로 다시 조회해 candidates/kr-rescan-YYYY-MM-DD-XX.json 으로 업로드한다.
- sale_page 우선 조회 + curl_cffi 브라우저 TLS 프로파일 순환(설치된 경우) +
  중간 인증서 누락(SSL) 폴백을 지원한다.
"""
import base64
import concurrent.futures
import datetime as dt
import json
import os
import re
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

try:
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except Exception:
    cffi_requests = None
    HAS_CFFI = False

REPO = "Arista-Network/somun"
BRANCH = "scan-state"
MAIN_BRANCH = "main"
TOKEN_PATH = os.path.expanduser("~/.somun_token")
MAX_WORKERS = 10
TIMEOUT = 12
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


def load_token():
    tok = os.environ.get("SOMUN_TOKEN", "").strip()
    if not tok and os.path.exists(TOKEN_PATH):
        with open(TOKEN_PATH, "r", encoding="utf-8") as f:
            tok = f.read().strip()
    if not tok:
        sys.exit(f"ERROR: GitHub 토큰이 없습니다. {TOKEN_PATH} 에 저장하세요.")
    return tok


def gh_api(method, path, token, payload=None):
    url = f"https://api.github.com/repos/{REPO}/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "somun-kr-rescan/2.0",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gh_get_raw_json(rel_path, token, ref=BRANCH):
    meta = gh_api("GET", f"contents/{rel_path}?ref={ref}", token)
    content = meta.get("content", "")
    if not content and meta.get("download_url"):
        req = urllib.request.Request(
            meta["download_url"],
            headers={"Authorization": f"Bearer {token}", "User-Agent": "somun-kr-rescan/2.0"},
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    raw = base64.b64decode(content)
    return json.loads(raw.decode("utf-8"))


def gh_put_json(rel_path, obj, message, token):
    sha = None
    try:
        existing = gh_api("GET", f"contents/{rel_path}?ref={BRANCH}", token)
        sha = existing.get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    payload = {
        "message": message,
        "content": base64.b64encode(raw).decode("ascii"),
        "branch": BRANCH,
    }
    if sha:
        payload["sha"] = sha
    return gh_api("PUT", f"contents/{rel_path}", token, payload)


def load_sale_page_map(token):
    try:
        data = gh_get_raw_json("scan/sources.json", token, ref=MAIN_BRANCH)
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


def main():
    token = load_token()
    now_kst = dt.datetime.now(KST)
    summary = gh_get_raw_json("summary.json", token)
    diff_path = summary.get("diff_file")
    date_str = summary.get("date") or now_kst.strftime("%Y-%m-%d")
    slot = str(summary.get("slot") or "00").zfill(2)
    if not diff_path:
        sys.exit("ERROR: summary.json 에 diff_file 이 없습니다.")

    engine = f"curl_cffi({len(CFFI_PROFILES)} profiles)" if HAS_CFFI else "urllib"
    print(f"[{now_kst.strftime('%Y-%m-%d %H:%M:%S KST')}] 대상: {diff_path} / 엔진: {engine}")
    diff = gh_get_raw_json(diff_path, token)
    sale_page_map = load_sale_page_map(token)
    print(f"sale_page 맵 로드: {len(sale_page_map)}곳")

    targets = {}
    for bucket in ("blocked", "failed"):
        for it in diff.get(bucket) or []:
            d = (it.get("domain") or "").strip().lower()
            if d and d not in targets:
                targets[d] = it
    target_list = [(it, sale_page_map) for it in targets.values()]
    print(f"재스캔 대상: {len(target_list)}곳 (동시 {MAX_WORKERS})")

    results = []
    counts = {"ok": 0, "blocked": 0, "failed": 0}
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for i, res in enumerate(ex.map(check_one, target_list), 1):
            results.append(res)
            counts[res["status"]] = counts.get(res["status"], 0) + 1
            if i % 200 == 0 or i == len(target_list):
                print(f"  진행 {i}/{len(target_list)} -> ok={counts['ok']} blocked={counts['blocked']} failed={counts['failed']}")

    out_path = f"candidates/kr-rescan-{date_str}-{slot}.json"
    out_obj = {
        "schema": 2,
        "engine": engine,
        "generated_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "source_diff": diff_path,
        "date": date_str,
        "slot": slot,
        "total": len(results),
        "counts": counts,
        "recovered_with_sales": [
            r for r in results if r["status"] == "ok" and r.get("sale_hits", 0) > 0
        ],
        "results": results,
    }
    gh_put_json(out_path, out_obj, f"kr-rescan {date_str}-{slot}: ok={counts['ok']} blocked={counts['blocked']} failed={counts['failed']} ({engine})", token)
    print(f"업로드 완료: {out_path} (ok={counts['ok']} blocked={counts['blocked']} failed={counts['failed']})")


if __name__ == "__main__":
    main()
