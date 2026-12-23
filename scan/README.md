# 소문(SOMUN) GitHub Actions 매트릭스 스캔

워치리스트 15,555곳(2026-12-23 기준)의 공식몰 세일 페이지(`sources.json`의 `sale_page`)를 **GitHub Actions 8병렬 잡**으로
매일 **00:00 · 18:00 KST** 스캔해, 이전 회차와의 **diff(신규 후보 · 제거/만료 의심 · 차단 · 실패)**만
`scan-state` 브랜치에 쌓는다. Pickle 크레딧을 쓰지 않고, Pickle 은 diff 를 보고 검증·반영만 하면 된다.

| 파일 | 역할 |
| --- | --- |
| `update_daily.py` | `salespot-proto/update_daily.py` 복사본(스캔 로직 동일). `--scan-chunk K/N` 을 쓰고, 소스별 상태(`ok_ids`·`blocked`·`failed`)를 청크 파일에 남긴다. |
| `sources.json` | 워치리스트 복사본(15,555곳, 2026-12-23 데일리 갱신 반영). |
| `merge_scan.py` | 청크 아티팩트를 합쳐 `candidates/latest.json` · `candidates/diff-YYYY-MM-DD-HH.json` · `summary.json` 생성. |
| `chunk_done.py` | 청크 파일이 `complete` 인지 확인(미완료면 같은 청크를 이어서 재실행). |
| `../.github/workflows/somun-scan.yml` | 워크플로 본체. 스케줄 `0 15 * * *`(00:00 KST)·`0 9 * * *`(18:00 KST) + `workflow_dispatch`. **2026-12-24 00:00 KST 이전 정기 실행은 gate 잡이 건너뛴다(수동 실행은 예외).** |

> `update_daily.py`·`sources.json` 은 `salespot-proto/` 원본을 복사해 둔 것이다.
> 데일리 배치가 브랜드를 추가해 `salespot-proto/sources.json` 이 바뀌면 이 폴더의 `sources.json` 도
> 다시 복사해 커밋해야 새 브랜드까지 Actions 가 스캔한다(그 전까지는 이전 워치리스트로 계속 돈다).
> `update_daily.py` 를 고쳤을 때도 `scan/update_daily.py` 로 복사한다.
> 워크플로 파일(`.github/workflows/somun-scan.yml`)은 Pickle GitHub 연결 토큰에 `workflows` 권한이 없어
> git push 가 거부되므로 GitHub 웹 화면에서 파일을 만들어 커밋해야 한다(공공모아 때와 같은 방식).

## 스캔 잡 (8병렬)

- 행렬 `chunk: 1..8` — `sources.json` 을 id 사전순 8등분(1,940곳/청크)해 `--scan-chunk K/8 --apply --time-budget 1500`.
- `fail-fast: false`. 각 잡은 끝나면 `scan/.tmp/chunk-YYYY-MM-DD-K.json` 을 아티팩트 `chunk-K` 로 업로드.
- 시간 예산에 걸려 미완료면 같은 잡에서 최대 3회까지 남은 소스부터 이어서 스캔한다.
- 차단(401·403·418·429)은 종료가 아니라 `blocked` 로 기록만 하고, 국내 IP 폴백 확인은 Pickle 몫이다.

## merge 잡

모든 청크 아티팩트를 내려받아 `scan/merge_scan.py` 로 `scan-state` 브랜치에 쓴다.

```
scan-state (브랜치)
├── candidates/latest.json               # 이번 스캔 전체 스냅샷 (후보 + 소스 상태)
├── candidates/diff-YYYY-MM-DD-HH.json   # 직전 스냅샷 대비 diff (최근 60회 보관)
├── summary.json                         # 이번 실행 요약 (diff_file 경로 포함)
└── history/summary-YYYY-MM-DD-HH.json   # 지난 요약 (최근 60회 보관)
```

읽는 주소(main 이 아닌 `scan-state` 브랜치):
`https://raw.githubusercontent.com/Arista-Network/somun/scan-state/summary.json` ·
`.../candidates/diff-2026-12-24-00.json` · `.../candidates/latest.json`

### diff 필드

- `counts` — `sources_total` `ok` `blocked` `failed` `not_scanned` `candidates_total` `new` `new_by_score` `removed` …
- `new_candidates` — 직전 스냅샷에 없던 후보(score 내림차순). `events.json` 카드 링크면 `already_in_events: true`.
- `removed_candidates` — 직전엔 있었는데 이번에 그 소스가 **정상(200)** 으로 스캔됐는데도 안 보이는 후보(만료 의심).
  차단·실패·미스캔 소스의 후보는 제거로 치지 않는다.
- `blocked` — HTTP 401/403/418/429 소스(`prev_candidates`: 그 소스가 갖고 있던 후보 수).
- `failed` — 타임아웃·연결 오류·기타 HTTP 코드 소스.
- `not_scanned` — 청크 누락·미완료로 이번에 못 훑은 소스.
- 첫 실행 전에 `scan-state` 에 `seed` 스냅샷(2026-12-22 로컬 스캔 후보 4,922건)을 넣어 두었다
  (`ok_ids: null`, `seed: true`). 그래서 첫 실행의 diff 도 직전 후보와 비교한 실제 변화만 나온다.

## 로컬에서 돌려 보기

```bash
# 현재 저장소 루트에서 (scan-state 브랜치가 체크아웃돼 있는 상태를 흉내)
cp events.json scan/events.json
cd scan
python3 update_daily.py --scan-chunk 1/8 --apply --time-budget 1500
python3 chunk_done.py 1
```

merge 만 따로 시험하려면 `python3 scan/merge_scan.py --chunks-dir <청크폴더> --state-dir <스냅샷폴더>
--sources scan/sources.json --events events.json --chunks 8 --slot 00`.
