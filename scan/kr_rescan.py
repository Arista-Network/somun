#!/usr/bin/env python3
"""
공기계(Termux, 한국 가정용 IP)용 소문 2차 재스캔 스크립트.
- GitHub Actions가 scan-state 브랜치에 올려 둔 최신 diff의 blocked + failed만
  한국 IP로 다시 조회해 candidates/kr-rescan-YYYY-MM-DD-XX.json 으로 업로드한다.
- 외부 패키지 없이 Python 표준 라이브러리만 사용한다.
"""
import base64
import concurrent.futures
import datetime as dt
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request

REPO = "Arista-Network/somun"
BRANCH = "scan-state"
TOKEN_PATH = os.path.expanduser("~/.somun_token")
MAX_WORKERS = 12
TIMEOUT = 10
KST = dt.timezone(dt.timedelta(hours=9))

UA = (
    "Mozilla/5.0 (Linux; Android 14; SM-S928N) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36"
)
SALE_RE = re.compile(
    r"(세일|할인|특가|프로모션|기획전|이벤트|타임딜|클리어런스|시즌오프|\bsale\b|\boff\b|%\s*(?:할인|off))",
    re.I,
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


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
        "User-Agent": "somun-kr-rescan/1.0",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gh_get_raw_json(rel_path, token):
    meta = gh_api("GET", f"contents/{rel_path}?ref={BRANCH}", token)
    content = meta.get("content", "")
    if not content and meta.get("download_url"):
        req = urllib.request.Request(
            meta["download_url"],
            headers={"Authorization": f"Bearer {token}", "User-Agent": "somun-kr-rescan/1.0"},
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


def check_one(item):
    domain = (item.get("domain") or "").strip().lower()
    entry_id = item.get("id") or domain
    brand = item.get("brand") or domain
    if not domain:
        return {"id": entry_id, "brand": brand, "domain": domain, "status": "failed", "http": None, "error": "empty_domain"}

    ctx = ssl.create_default_context()
    last_err = None
    for scheme in ("https", "http"):
        url = f"{scheme}://{domain}/"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.5",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as resp:
                code = resp.getcode()
                body_bytes = resp.read(160_000)
                text = body_bytes.decode("utf-8", errors="replace")
                m = TITLE_RE.search(text)
                title = re.sub(r"\s+", " ", m.group(1)).strip()[:120] if m else ""
                hits = len(SALE_RE.findall(text))
                return {
                    "id": entry_id,
                    "brand": brand,
                    "domain": domain,
                    "status": "ok",
                    "http": code,
                    "final_url": resp.geturl(),
                    "title": title,
                    "sale_hits": hits,
                    "prev_http": item.get("http"),
                    "prev_candidates": item.get("prev_candidates", 0),
                }
        except urllib.error.SSLError as e:
            # 중간 인증서 누락(AIA 미제공) 한국 몰이 많아 SSL 검증 실패 시 1회 공개 HTML 폴백
            last_err = f"SSLError: {str(e)[:120]}"
            try:
                insecure_ctx = ssl._create_unverified_context()
                with urllib.request.urlopen(req, timeout=TIMEOUT, context=insecure_ctx) as resp:
                    code = resp.getcode()
                    body_bytes = resp.read(160_000)
                    text = body_bytes.decode("utf-8", errors="replace")
                    m = TITLE_RE.search(text)
                    title = re.sub(r"\s+", " ", m.group(1)).strip()[:120] if m else ""
                    hits = len(SALE_RE.findall(text))
                    return {
                        "id": entry_id,
                        "brand": brand,
                        "domain": domain,
                        "status": "ok",
                        "http": code,
                        "ssl_fallback": True,
                        "final_url": resp.geturl(),
                        "title": title,
                        "sale_hits": hits,
                        "prev_http": item.get("http"),
                        "prev_candidates": item.get("prev_candidates", 0),
                    }
            except urllib.error.HTTPError as e2:
                if e2.code in (401, 403, 406, 429, 451, 503):
                    return {
                        "id": entry_id,
                        "brand": brand,
                        "domain": domain,
                        "status": "blocked",
                        "http": e2.code,
                        "ssl_fallback": True,
                        "prev_http": item.get("http"),
                        "prev_candidates": item.get("prev_candidates", 0),
                    }
                last_err = f"SSL+HTTPError {e2.code}"
            except Exception as e2:
                last_err = f"SSL+{type(e2).__name__}: {str(e2)[:100]}"
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 406, 429, 451, 503):
                return {
                    "id": entry_id,
                    "brand": brand,
                    "domain": domain,
                    "status": "blocked",
                    "http": e.code,
                    "prev_http": item.get("http"),
                    "prev_candidates": item.get("prev_candidates", 0),
                }
            last_err = f"HTTPError {e.code}"
        except Exception as e:
            err_s = str(e)
            if "CERTIFICATE_VERIFY_FAILED" in err_s or "SSL" in type(e).__name__:
                try:
                    insecure_ctx = ssl._create_unverified_context()
                    with urllib.request.urlopen(req, timeout=TIMEOUT, context=insecure_ctx) as resp:
                        code = resp.getcode()
                        body_bytes = resp.read(160_000)
                        text = body_bytes.decode("utf-8", errors="replace")
                        m = TITLE_RE.search(text)
                        title = re.sub(r"\s+", " ", m.group(1)).strip()[:120] if m else ""
                        hits = len(SALE_RE.findall(text))
                        return {
                            "id": entry_id,
                            "brand": brand,
                            "domain": domain,
                            "status": "ok",
                            "http": code,
                            "ssl_fallback": True,
                            "final_url": resp.geturl(),
                            "title": title,
                            "sale_hits": hits,
                            "prev_http": item.get("http"),
                            "prev_candidates": item.get("prev_candidates", 0),
                        }
                except Exception as e2:
                    last_err = f"SSL+{type(e2).__name__}: {str(e2)[:100]}"
                    continue
            last_err = f"{type(e).__name__}: {err_s[:120]}"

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

    print(f"[{now_kst.strftime('%Y-%m-%d %H:%M:%S KST')}] 대상: {diff_path}")
    diff = gh_get_raw_json(diff_path, token)

    targets = {}
    for bucket in ("blocked", "failed"):
        for it in diff.get(bucket) or []:
            d = (it.get("domain") or "").strip().lower()
            if d and d not in targets:
                targets[d] = it
    target_list = list(targets.values())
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
        "schema": 1,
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
    gh_put_json(out_path, out_obj, f"kr-rescan {date_str}-{slot}: ok={counts['ok']} blocked={counts['blocked']} failed={counts['failed']}", token)
    print(f"업로드 완료: {out_path} (ok={counts['ok']} blocked={counts['blocked']} failed={counts['failed']})")


if __name__ == "__main__":
    main()
