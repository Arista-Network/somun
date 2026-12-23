#!/usr/bin/env python3
"""소문(SOMUN) GitHub Actions 매트릭스 스캔 — 청크 병합 · diff · 요약 생성.

8개 청크 잡이 남긴 `chunk-YYYY-MM-DD-K.json` 아티팩트를 모아 scan-state 브랜치 작업 폴더에
  1) 전체 스냅샷              candidates/latest.json
  2) 직전 스냅샷 대비 diff    candidates/diff-YYYY-MM-DD-HH.json
  3) 실행 요약                summary.json (같은 내용을 history/summary-*.json 에도 보관)
을 쓴다. 파일명의 날짜·회차(HH)는 실제 시작 시각이 아니라 워크플로 gate 가 예정 스케줄
(GITHUB_EVENT_SCHEDULE) 기준으로 계산해 넘긴 --date/--slot 을 쓴다(지연 실행 대비).

diff 규칙
- 신규 후보(new_candidates): 이번 스캔에서 찾은 후보 중 직전 스냅샷(candidates/latest.json)에 없던 URL.
  score 내림차순으로 정렬하고, new_by_score 로 점수별 개수를 남긴다(3점 이상이 종료일 있는 세일 후보).
  이미 events.json 카드로 등재된 URL 이면 already_in_events=true.
- 제거/만료 의심(removed_candidates): 직전 스냅샷엔 있었는데 이번에 그 소스가 정상(HTTP 200)으로
  스캔됐는데도 더 이상 sale_page 에 안 보이는 후보.
- blocked: HTTP 401/403/418/429 로 막힌 소스(국내 IP 폴백 확인 대상). prev_candidates = 직전 스냅샷에서
  그 소스가 갖고 있던 후보 수.
- failed: 타임아웃·연결오류·기타 HTTP 코드로 실패한 소스.
- not_scanned: 청크 누락·미완료로 이번 주기에 훑지 못한 소스.
- 차단·실패·미스캔 소스의 후보는 제거로 치지 않는다(없어진 게 아니라 못 본 것).

직전 스냅샷이 seed(2026-12-22 로컬 스캔 후보 목록, ok_ids=null)면 후보 URL 비교만 하고
소스 상태 비교는 하지 않는다(그래도 이번에 정상 스캔된 소스의 후보만 제거로 센다).
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from resolve_slot import nearest_slot

KST = timezone(timedelta(hours=9))
SCHEMA = 1


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj, compact: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def split_ids(ids: list[str], n: int) -> list[list[str]]:
    """update_daily.py split_chunks 와 같은 규칙(id 사전순 N등분, 남는 곳은 앞 청크부터)."""
    ids = sorted(ids)
    base, rem = divmod(len(ids), n)
    out, start = [], 0
    for i in range(n):
        size = base + (1 if i < rem else 0)
        out.append(ids[start:start + size])
        start += size
    return out


def prune_glob(folder: Path, pattern: str, keep: int) -> list[str]:
    """오래된 diff·summary 파일을 keep 개만 남기고 지운다(가장 최근 이름이 뒤)."""
    if keep <= 0 or not folder.is_dir():
        return []
    files = sorted(folder.glob(pattern))
    removed = []
    for f in files[:-keep]:
        f.unlink()
        removed.append(f.name)
    return removed


def main() -> int:
    ap = argparse.ArgumentParser(description="소문 매트릭스 스캔 병합·diff")
    ap.add_argument("--chunks-dir", required=True, help="청크 아티팩트(chunk-*.json) 폴더")
    ap.add_argument("--state-dir", required=True, help="scan-state 브랜치 체크아웃 폴더")
    ap.add_argument("--sources", required=True, help="scan/sources.json 경로")
    ap.add_argument("--events", default=None, help="events.json 경로(이미 등재된 카드 표시용)")
    ap.add_argument("--chunks", type=int, default=8, help="기대 청크 수(기본 8)")
    ap.add_argument("--slot", default=None,
                    help="예정 스케줄 기준 회차(00/18). 워크플로 gate 가 넘긴다. 생략하면 KST 시각상 가까운 회차")
    ap.add_argument("--date", default=None,
                    help="예정 스케줄 기준 날짜(YYYY-MM-DD). 워크플로 gate 가 넘긴다. 생략하면 현재 KST 날짜")
    ap.add_argument("--run-url", default="", help="워크플로 실행 링크(요약에 기록)")
    ap.add_argument("--now", default=None, help="테스트용 ISO8601 시각")
    ap.add_argument("--keep-diffs", type=int, default=60, help="보관할 diff 파일 수(기본 60)")
    args = ap.parse_args()

    now = datetime.fromisoformat(args.now) if args.now else datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    # 파일명의 날짜·회차는 실제 시작 시각(now)이 아니라 예정 스케줄 기준(--date/--slot)을 우선한다.
    # 지연 실행으로 시작 시각이 밀려도 결과가 원래 회차 파일(diff-YYYY-MM-DD-00|18.json)로 남는다.
    date_str = (args.date or "").strip() or now.strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
        ap.error("--date 는 YYYY-MM-DD 형식이어야 합니다")
    if args.slot and re.fullmatch(r"\d{2}", args.slot):
        slot = args.slot
    else:
        slot = nearest_slot(now)

    state_dir = Path(args.state_dir)
    chunks_dir = Path(args.chunks_dir)
    sources_doc = read_json(Path(args.sources), {}) or {}
    sources = sources_doc.get("sources", []) or []
    by_id = {s["id"]: s for s in sources if s.get("id")}
    chunk_ids = split_ids(list(by_id), args.chunks) if by_id else []

    # ── 청크 산출물 읽기 ───────────────────────────────────────────────
    docs: dict[int, dict] = {}
    for f in sorted(chunks_dir.rglob("chunk-*.json")):
        m = re.search(r"-(\d+)\.json$", f.name)
        doc = read_json(f, {}) or {}
        k = doc.get("chunk_index") or (int(m.group(1)) if m else None)
        if k:
            docs[int(k)] = doc
    if not docs:
        print(f"청크 산출물이 없습니다: {chunks_dir} — scan-state 를 덮어쓰지 않습니다.")
        return 1

    ok_ids: list[str] = []
    blocked: list[dict] = []
    failed: list[dict] = []
    remaining_ids: list[str] = []
    candidates: list[dict] = []
    chunk_results: list[dict] = []
    missing: list[int] = []
    incomplete: list[int] = []
    seen_cand: set[str] = set()
    dup = 0

    for k in range(1, args.chunks + 1):
        doc = docs.get(k)
        if not doc:
            missing.append(k)
            continue
        ok = doc.get("ok_ids")
        if ok is None:
            # 상태 목록이 없는 옛 형식 청크 파일: 후보에 있는 source_id 만 정상으로 본다
            ok = sorted({c.get("source_id") for c in doc.get("candidates", []) if c.get("source_id")})
        bl = doc.get("blocked") or []
        fa = doc.get("failed") or []
        rem = doc.get("remaining_ids") or []
        ok_ids.extend(ok)
        blocked.extend(bl)
        failed.extend(fa)
        remaining_ids.extend(rem)
        if doc.get("complete") is False:
            incomplete.append(k)
        for c in doc.get("candidates", []) or []:
            u = c.get("url")
            if not u or u in seen_cand:
                dup += 1
                continue
            seen_cand.add(u)
            c2 = dict(c)
            c2.setdefault("chunk", f"{k}/{args.chunks}")
            candidates.append(c2)
        chunk_results.append({
            "chunk": k, "chunk_sources": doc.get("chunk_sources"),
            "scanned_sources": doc.get("scanned_sources"), "complete": doc.get("complete"),
            "elapsed_s": doc.get("elapsed_s"), "candidates": len(doc.get("candidates") or []),
            "status": doc.get("status_counts") or {"ok": len(ok), "blocked": len(bl), "failed": len(fa)},
            "remaining": len(rem), "scanned_at": doc.get("scanned_at"),
        })

    ok_ids = sorted(set(ok_ids))
    ok_set = set(ok_ids)
    blocked = [b for b in blocked if b.get("id") and b["id"] not in ok_set]
    blocked_ids = {b["id"] for b in blocked}
    failed = [f for f in failed if f.get("id") and f["id"] not in ok_set and f["id"] not in blocked_ids]
    failed_ids = {f["id"] for f in failed}
    accounted = ok_set | blocked_ids | failed_ids
    if by_id:
        not_scanned = sorted(set(by_id) - accounted)
    else:
        not_scanned = sorted(set(remaining_ids) - accounted)
    not_scanned_set = set(not_scanned)

    def src_brief(sid: str) -> dict:
        s = by_id.get(sid, {})
        return {"id": sid, "brand": s.get("brand", ""), "domain": s.get("domain", "")}

    # ── 직전 스냅샷 ───────────────────────────────────────────────────
    latest_path = state_dir / "candidates" / "latest.json"
    prev = read_json(latest_path)
    prev_candidates = (prev or {}).get("candidates") or []
    prev_urls = {c.get("url") for c in prev_candidates if c.get("url")}
    prev_by_source: dict[str, list[dict]] = {}
    for c in prev_candidates:
        sid = c.get("source_id")
        if sid:
            prev_by_source.setdefault(sid, []).append(c)

    events_doc = read_json(Path(args.events), {}) if args.events else {}
    known_event_urls = set()
    for e in (events_doc or {}).get("events", []) or []:
        for u in (e.get("url"), e.get("evidence_url")):
            if u:
                known_event_urls.add(u.rstrip("/"))

    # ── diff 계산 ────────────────────────────────────────────────────
    curr_urls = {c["url"] for c in candidates}
    new_cands = [dict(c) for c in candidates if c["url"] not in prev_urls]
    for c in new_cands:
        if c["url"].rstrip("/") in known_event_urls:
            c["already_in_events"] = True
    new_cands.sort(key=lambda c: (-int(c.get("score") or 0), c.get("brand") or "", c.get("url") or ""))
    new_by_score: dict[str, int] = {}
    for c in new_cands:
        key = str(int(c.get("score") or 0))
        new_by_score[key] = new_by_score.get(key, 0) + 1

    removed: list[dict] = []
    if prev:
        for sid, items in prev_by_source.items():
            for c in items:
                if c.get("url") in curr_urls:
                    continue
                if sid in ok_set:
                    removed.append({
                        "brand": c.get("brand"), "source_id": sid, "category": c.get("category"),
                        "title": c.get("title"), "url": c.get("url"), "score": c.get("score"),
                        "last_seen": prev.get("date"),
                    })
                # 차단·실패·미스캔 소스의 후보는 제거로 치지 않는다(blocked/failed/not_scanned 로 남는다)
        removed.sort(key=lambda c: (-int(c.get("score") or 0), c.get("brand") or "", c.get("url") or ""))

    blocked_out = [dict(b, prev_candidates=len(prev_by_source.get(b["id"], [])))
                   for b in sorted(blocked, key=lambda x: x.get("id", ""))]
    failed_out = [dict(f, prev_candidates=len(prev_by_source.get(f["id"], [])))
                  for f in sorted(failed, key=lambda x: x.get("id", ""))]
    blocked_with_prev = sum(1 for b in blocked_out if b["prev_candidates"])

    counts = {
        "sources_total": len(sources) or None,
        "ok": len(ok_ids),
        "blocked": len(blocked_out),
        "failed": len(failed_out),
        "not_scanned": len(not_scanned),
    }

    diff = {
        "schema": SCHEMA,
        "generated_at": now.isoformat(timespec="seconds"),
        "date": date_str,
        "slot": slot,
        "baseline": prev is None,
        "prev_generated_at": prev.get("generated_at") if prev else None,
        "prev_date": prev.get("date") if prev else None,
        "prev_seed": bool(prev.get("seed")) if prev else None,
        "counts": {
            **counts,
            "candidates_total": len(candidates),
            "new": len(new_cands),
            "new_by_score": new_by_score,
            "removed": len(removed),
            "blocked_with_prev_candidates": blocked_with_prev,
            "missing_chunks": missing,
            "incomplete_chunks": incomplete,
            "duplicate_candidates": dup,
        },
        "new_candidates": new_cands,
        "removed_candidates": removed,
        "blocked": blocked_out,
        "failed": failed_out,
        "not_scanned": [src_brief(sid) for sid in not_scanned],
    }

    latest = {
        "schema": SCHEMA,
        "generated_at": now.isoformat(timespec="seconds"),
        "date": date_str,
        "slot": slot,
        "seed": False,
        "sources_total": len(sources),
        "chunks": args.chunks,
        "missing_chunks": missing,
        "incomplete_chunks": incomplete,
        "counts": counts,
        "candidates_total": len(candidates),
        "ok_ids": ok_ids,
        "blocked": blocked_out,
        "failed": failed_out,
        "not_scanned_ids": not_scanned,
        "candidates": candidates,
    }

    max_elapsed = max((r.get("elapsed_s") or 0) for r in chunk_results) if chunk_results else 0
    summary = {
        "schema": SCHEMA,
        "generated_at": now.isoformat(timespec="seconds"),
        "date": date_str,
        "slot": slot,
        "diff_file": f"candidates/diff-{date_str}-{slot}.json",
        "latest_file": "candidates/latest.json",
        "run_url": args.run_url,
        "chunks": args.chunks,
        "missing_chunks": missing,
        "incomplete_chunks": incomplete,
        "max_chunk_elapsed_s": max_elapsed,
        "chunk_results": chunk_results,
        "sources_total": len(sources),
        "counts": counts,
        "candidates_total": len(candidates),
        "new": len(new_cands),
        "new_by_score": new_by_score,
        "removed": len(removed),
        "blocked_with_prev_candidates": blocked_with_prev,
    }

    # ── 쓰기 ────────────────────────────────────────────────────────
    write_json(state_dir / "candidates" / "latest.json", latest, compact=True)
    write_json(state_dir / "candidates" / f"diff-{date_str}-{slot}.json", diff, compact=True)
    write_json(state_dir / "summary.json", summary, compact=False)
    write_json(state_dir / "history" / f"summary-{date_str}-{slot}.json", summary, compact=False)
    pruned_diffs = prune_glob(state_dir / "candidates", "diff-*.json", args.keep_diffs)
    pruned_hist = prune_glob(state_dir / "history", "summary-*.json", args.keep_diffs)

    print(f"[merge] {date_str} {slot} KST — 소스 {len(sources)}곳 · 정상 {counts['ok']} · 차단 {counts['blocked']}"
          f" · 실패 {counts['failed']} · 미스캔 {counts['not_scanned']}")
    print(f"        후보 {len(candidates)}건 (중복 {dup}) · 신규 {len(new_cands)} {new_by_score}"
          f" · 제거의심 {len(removed)} · 차단중 후보보유 {blocked_with_prev}")
    if missing:
        print(f"        ! 누락 청크: {missing}")
    if incomplete:
        print(f"        ! 미완료 청크: {incomplete}")
    if pruned_diffs:
        print(f"        오래된 diff 정리 {len(pruned_diffs)}개 · summary 정리 {len(pruned_hist)}개")
    print(f"[merge] diff → candidates/diff-{date_str}-{slot}.json · summary → summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
