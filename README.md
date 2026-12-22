# scan-state — 소문 GitHub Actions 매트릭스 스캔 상태

- `candidates/latest.json` — 가장 최근 스캔 스냅샷(후보 + 소스 상태 `ok_ids`·`blocked`·`failed`·`not_scanned_ids`).
- `candidates/diff-YYYY-MM-DD-HH.json` — 직전 스냅샷 대비 diff (신규 후보·제거/만료 의심·차단·실패·미스캔). 최근 60회 보관.
- `summary.json` — 최근 실행 요약(`diff_file` 경로·소요·카운트). `history/summary-*.json` 에 60회 보관.
- 2026-12-22 기준선(seed)은 로컬 스캔 `candidates-2026-12-22.json`(4,922건)으로 채웠고 `ok_ids` 는 null 이다.

생성: `.github/workflows/somun-scan.yml` (매일 00:00 · 18:00 KST, 8병렬 매트릭스) → `scan/merge_scan.py`.
읽기: `https://raw.githubusercontent.com/Arista-Network/somun/scan-state/summary.json`
