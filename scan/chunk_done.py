#!/usr/bin/env python3
"""청크 스캔 결과(.tmp/chunk-YYYY-MM-DD-K.json)가 complete 인지 확인한다.

워크플로 scan 잡이 시간 예산(--time-budget)에 걸려 미완료로 끝났을 때 이어서 다시 돌릴지
판단하는 데 쓴다. 완료면 요약 한 줄을 찍고 종료코드 0, 미완료으면 1.

사용: python3 chunk_done.py <청크번호> [YYYY-MM-DD]
  날짜는 워크플로 gate 가 계산한 스케줄 날짜(update_daily.py --scan-chunk --date 와 같은 값).
  생략하면 현재 KST 날짜.
"""
from __future__ import annotations

import datetime
import json
import pathlib
import sys

KST = datetime.timezone(datetime.timedelta(hours=9))


def main() -> int:
    here = pathlib.Path(__file__).resolve().parent
    want = sys.argv[1] if len(sys.argv) > 1 else None
    day = (sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else
           datetime.datetime.now(KST).date().isoformat())
    tmp = here / ".tmp"
    hits = sorted(tmp.glob(f"chunk-{day}-*.json")) if tmp.is_dir() else []
    target = None
    for p in hits:
        if want is None or p.name.endswith(f"-{want}.json"):
            target = p
            break
    doc = json.loads(target.read_text("utf-8")) if target and target.is_file() else {}
    print(f"청크 {doc.get('chunk', want or '?')} · 완료 {doc.get('complete')}"
          f" · 스캔 {doc.get('scanned_sources')}/{doc.get('chunk_sources')}곳"
          f" · 상태 {doc.get('status_counts')} · 후보 {len(doc.get('candidates') or [])}건"
          f" · 남은 {len(doc.get('remaining_ids') or [])}곳 · {doc.get('elapsed_s')}s")
    return 0 if doc.get("complete") else 1


if __name__ == "__main__":
    raise SystemExit(main())
