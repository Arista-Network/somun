#!/usr/bin/env python3
"""소문(SOMUN) GitHub Actions 매트릭스 스캔 — 회차(slot) · 스케줄 날짜 계산.

GitHub Actions 의 정기 cron 은 실행이 수십 분~수 시간 지연될 수 있다
(2026-12-24 00:00 KST 정기 실행이 01:08 KST 에 시작돼 결과가 diff-2026-12-24-01.json 으로
저장된 사례, 2026-12-23 18:00 KST 정기 실행이 다음 날 05:22 KST 에 시작된 사례).
그래서 결과 파일명의 회차(slot 00/18)와 날짜(date)는 **실제 시작 시각이 아니라 정기 cron 이
예정한 시각** 기준으로 정한다.

- schedule 실행: `GITHUB_EVENT_SCHEDULE`(UTC cron 식)의 '분 시'로, now 이전(2분 이내 미래 포함)의
  가장 최근 예정 시각을 KST 로 구해 그 날짜·시를 회차로 쓴다.
  `17 15 * * *` → 00:17 KST → slot "00" · `17 9 * * *` → 18:17 KST → slot "18"
  자정을 넘겨 지연 실행돼도 원래 예정된 날짜·회차를 유지한다.
- workflow_dispatch(수동) 실행: SLOT_INPUT(00/18) 이 있으면 그것, 없거나 auto 면 KST 시각에서
  가장 가까운 회차(00 또는 18, 동률이면 00)로 폴백하고 날짜는 오늘 KST 날짜다.
- 첫 정기 실행 게이트: 정기 실행은 예정 시각이 2026-12-24 00:00 KST 이후일 때만 돈다
  (수동 실행은 언제든 돈다).

워크플로 gate 잡에서 `python3 scan/resolve_slot.py >> "$GITHUB_OUTPUT"` 으로 실행하고,
출력 key=value(run · date · slot · scheduled_at · source)가 그대로 스텝 아웃풋이 된다.
사람이 보는 로그는 stderr 로만 찍는다(GITHUB_OUTPUT 에 key=value 가 아닌 줄이 들어가지 않게).
"""
from __future__ import annotations

import argparse
import datetime
import os
import sys

KST = datetime.timezone(datetime.timedelta(hours=9))
UTC = datetime.timezone.utc

# 정기 회차의 KST 시각 (slot 이름 = 두 자리 시각)
SLOT_HOURS = (0, 18)
# 정기 실행 시작일 (이전 회차는 스킵)
START = datetime.datetime(2026, 12, 24, 0, 0, tzinfo=KST)
# GitHub 이 cron 예정 시각보다 몇 초 먼저 깨우는 경우를 흡수
EARLY_TOLERANCE = datetime.timedelta(minutes=2)

OUTPUT_KEYS = ("run", "date", "slot", "scheduled_at", "source")


def scheduled_occurrence(expr: str, now: datetime) -> datetime | None:
    """UTC cron 식('분 시 * * *')의 가장 최근 예정 시각을 KST 로 돌려준다. 해석 불가면 None."""
    parts = (expr or "").split()
    if len(parts) < 5:
        return None
    try:
        minute, hour = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not (0 <= minute < 60 and 0 <= hour < 24):
        return None
    now_utc = now.astimezone(UTC)
    cand = now_utc.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cand > now_utc + EARLY_TOLERANCE:
        cand -= datetime.timedelta(days=1)
    return cand.astimezone(KST)


def nearest_slot(now: datetime) -> str:
    """KST 시각에서 가장 가까운 회차(00/18). 동률이면 이른 회차(00)."""
    h = now.astimezone(KST).hour

    def dist(target: int) -> int:
        d = abs(h - target)
        return min(d, 24 - d)

    best = min(SLOT_HOURS, key=lambda t: (dist(t), t))
    return f"{best:02d}"


def resolve_slot(*, event: str, schedule: str = "", slot_input: str = "",
                 now: datetime | None = None) -> dict:
    now = now or datetime.datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    now = now.astimezone(KST)
    event = (event or "").strip()

    sched = scheduled_occurrence(schedule, now) if event == "schedule" else None
    if sched is not None:
        return {
            "run": "true" if sched >= START else "false",
            "date": sched.strftime("%Y-%m-%d"),
            "slot": f"{sched.hour:02d}",
            "scheduled_at": sched.isoformat(timespec="seconds"),
            "source": "schedule",
        }

    want = (slot_input or "").strip()
    if want in ("00", "0", "18"):
        slot, source = ("18" if want == "18" else "00"), "input"
    else:
        slot, source = nearest_slot(now), "nearest"
    return {
        "run": "true" if (event == "workflow_dispatch" or now >= START) else "false",
        "date": now.strftime("%Y-%m-%d"),
        "slot": slot,
        "scheduled_at": "",
        "source": source,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="소문 매트릭스 스캔 회차·날짜 계산 (GITHUB_OUTPUT 용)")
    ap.add_argument("--now", default=None, help="테스트용 KST 시각 ISO8601 (예: 2026-12-24T01:08:00+09:00)")
    args = ap.parse_args()
    now = datetime.datetime.fromisoformat(args.now) if args.now else None
    res = resolve_slot(
        event=os.environ.get("GITHUB_EVENT_NAME", ""),
        schedule=os.environ.get("GITHUB_EVENT_SCHEDULE", ""),
        slot_input=os.environ.get("SLOT_INPUT", ""),
        now=now,
    )
    for key in OUTPUT_KEYS:
        print(f"{key}={res[key]}")
    print(f"[slot] source={res['source']} date={res['date']} slot={res['slot']} "
          f"scheduled_at={res['scheduled_at'] or '-'} run={res['run']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
