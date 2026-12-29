# 소문(SOMUN) GitHub Actions 매트릭스 스캔

워치리스트 15,582곳(2026-12-24 기준)의 공식몰 세일 페이지(`sources.json`의 `sale_page`)를 **GitHub Actions 8병렬 잡**으로
매일 **00:17 · 18:17 KST** 스캔해, 이전 회차와의 **diff(신규 후보 · 제거/만료 의심 · 차단 · 실패)**만
`scan-state` 브랜치에 쌓는다. Pickle 크레딧을 쓰지 않고, Pickle 은 diff 를 보고 검증·반영만 하면 된다.

| 파일 | 역할 |
| --- | --- |
| `update_daily.py` | `salespot-proto/update_daily.py` 복사본(스캔 로직 동일). `--scan-chunk K/N` 을 쓰고, 소스별 상태(`ok_ids`·`blocked`·`failed`)를 청크 파일에 남긴다. |
| `sources.json` | 워치리스트 복사본(15,582곳, 2026-12-24 데일리 갱신 반영). |
| `resolve_slot.py` | gate 잡용 — 예정된 cron(`GITHUB_EVENT_SCHEDULE`) 기준으로 회차(`slot` 00/18)·날짜(`date`)를 계산한다. |
| `merge_scan.py` | 청크 아티팩트를 합쳐 `candidates/latest.json` · `candidates/diff-YYYY-MM-DD-HH.json` · `summary.json` 생성. `--date`·`--slot` 은 gate 가 넘긴 예정 스케줄 기준값. |
| `chunk_done.py` | 청크 파일이 `complete` 인지 확인(미완료면 같은 청크를 이어서 재실행). 스케줄 날짜를 인자로 받는다. |
| `../.github/workflows/somun-scan.yml` | 워크플로 본체. 스케줄 `17 15 * * *`(00:17 KST)·`17 9 * * *`(18:17 KST) + `workflow_dispatch`. 정기 실행 시작일 게이트는 `resolve_slot.py` 가 판단한다(2026-12-24 00:00 KST 이전 정기 실행은 스킵, 수동 실행은 예외). |

### 회차(slot) · 날짜 기준 (지연 실행 대응)

GitHub Actions 정기 cron 은 실제 시작이 수십 분(관측 68분)~수 시간(관측 11시간) 지연될 수 있다.
2026-12-24 00:00 KST 정기 실행이 01:08 KST 에 시작돼 결과가 `diff-2026-12-24-01.json` 으로 저장된 뒤,
회차를 **실제 시작 시각이 아니라 예정 스케줄 기준**으로 정하도록 바꿨다.

- `schedule` 실행: `GITHUB_EVENT_SCHEDULE` 의 '분 시'(UTC)로 가장 최근 예정 시각을 KST 로 구해
  `'17 15 * * *'` → `slot 00` · `'17 9 * * *'` → `slot 18`, 날짜도 그 예정 시각의 KST 날짜.
  자정을 넘겨 지연 실행돼도 원래 예정된 날짜·회차로 저장된다.
- `workflow_dispatch`(수동): 입력 `slot` 이 `00`/`18` 이면 그 값, `auto`(기본)면 KST 시각상 가까운 회차
  (동률이면 00), 날짜는 오늘 KST 날짜.
- gate 가 계산한 `date`·`slot` 을 scan 잡(`--date`)과 merge 잡(`--date`·`--slot`)이 그대로 쓴다.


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
--sources scan/sources.json --events events.json --chunks 8 --date 2026-12-25 --slot 00`.

회차 계산만 시험하려면(예정 00:17 실행이 01:08 에 시작된 경우 → 2026-12-25 · slot 00):

```bash
GITHUB_EVENT_NAME=schedule GITHUB_EVENT_SCHEDULE='17 15 * * *' \
  python3 scan/resolve_slot.py --now 2026-12-25T01:08:00+09:00
```

## 공기계(Termux) 국내 IP 재스캔 — `kr_rescan.py` v3

해외 러너 IP 에서 막히는 `blocked` + `failed` 를 집 안 공기계(Termux, 한국 가정용 IP)가 다시 조회해
`scan-state` 에 되돌려 놓는다. **명령 한 번(`--auto`, 기본 동작)** 으로 최신 차단 목록을 스스로 받아오고 결과까지 올린다.

| 파일 | 역할 |
| --- | --- |
| `kr_rescan.py` | v3 본체. `--auto`(기본) → `summary.json` → `diff_file` 의 `blocked`+`failed` 수집 → 국내 IP 재스캔 → 업로드 |
| `run_kr_rescan.sh` | 공기계 원클릭 래퍼 — `main` 의 최신 `kr_rescan.py` 로 자동 갱신 후 `--auto` 실행 |
| `setup_termux.sh` | 공기계 설치 — `curl -fsSL https://raw.githubusercontent.com/Arista-Network/somun/main/scan/setup_termux.sh \| bash` (cron `55 0,18 * * *` 등록) |

### 동작 (v3)

- **자동 pull 대상**: `scan-state/summary.json` → `diff_file`(예: `candidates/diff-2026-12-30-00.json`)의 `blocked` + `failed`.
  `summary` 의 `date`·`slot` 이 지금 시각 기준 가장 최근 회차(`00:00~17:59` → `00`, `18:00~23:59` → `18`)와 다르면
  최대 `--wait`(기본 900초) 동안 15초 간격으로 새 회차를 기다린 뒤, 그래도 없으면 최신 회차로 진행한다.
- **우선순위**: `events.json` 등재 도메인 → `prev_candidates > 0` → `blocked` → `failed` (동률은 `prev_candidates` 내림차순).
  `--only-important` 로 이벤트·`prev_candidates>0` 만 골라 스캔할 수 있다.
- **대량 차단 안전장치**: `--max-items`(기본 500, `--all`/`0` = 무제한) · `--time-budget`(기본 1800초, `0` = 무제한).
  같은 회차에서 다시 실행하면 이미 처리된 도메인은 건너뛰고 **남은 대상부터 이어서** 처리한다(`--retry-failed` 로 이전 `failed` 재시도).
  시간 상한으로 중단하거나 `--max-items` 로 끊어 `pending_remaining > 0` 으로 끝나면, **다음 회차(새 diff)에서도 그 회차 결과 중 이번 대상에 해당하는 것을 씨앗으로 이어받아** 다음 순위부터 계속 처리한다(같은 상위 도메인을 반복하지 않음).
  `run_kr_rescan.sh` 는 인자가 없으면 `--all`(회차 전체, 시간 상한 30분)로 돌린다. 대량 차단 2,283곳도 국내 IP 기준 보통 수 분 내에 끝난다.
  `--time-budget` 으로 중단해도 결과는 바로 업로드하므로, 다시 실행하면 이어서 처리한다.
- **업로드 경로**(`scan-state` 브랜치):
  - `kr-rescan/latest.json` — 이번 회차 **누적** 결과. `source_diff`(어느 diff 기준인지) · `counts` · `pending_remaining` · `partial` ·
    `recovered_with_sales`(도메인 문자열 목록) · `results`(도메인별 `ok`/`blocked`/`failed`, `http`, `url_kind`, `sale_hits`, `method`, `title`, `final_url`).
  - `kr-rescan/YYYY-MM-DD.json` — 그날 두 회차(00·18)를 도메인 기준으로 합친 일별 누적(`source_diffs` 에 회차 목록).
  - (구) `candidates/kr-rescan-YYYY-MM-DD-HH.json` 형식은 v3 부터 쓰지 않는다.
- **스캔 엔진(v2 그대로 유지)**: `sale_page` 우선 → `curl_cffi` 5개 TLS 프로파일 순환(+`chrome150` 재시도) → SSL 비검증 폴백 →
  Cloudflare·Akamai·DataDome 챌린지 페이지 오탐 방지. `curl_cffi` 가 없으면 `urllib` 로 자동 폴백.

### 토큰 · 보안

- 읽기: 토큰이 있으면 GitHub API, 없으면 공개 raw(`raw.githubusercontent.com`). 즉 **읽기·`--dry-run` 은 토큰 없이도 된다**.
- 쓰기(`scan-state` 업로드)에는 Fine-grained PAT **하나만** 쓰면 된다 — 저장소 `Arista-Network/somun` 만 지정, 권한은 **Contents: Read and write** 만.
- 토큰은 환경변수 `SOMUN_TOKEN` → `~/.config/somun/token`(권장) → `~/.somun_token`(v2 기존 경로) 순으로 읽는다.
  파일은 `chmod 600`, 코드·로그·커밋에 절대 남기지 않는다.

### 명령 예시 (공기계)

```bash
# 설치(=업데이트) + cron 등록 + 1회 실행
curl -fsSL https://raw.githubusercontent.com/Arista-Network/somun/main/scan/setup_termux.sh | bash

# 평소 실행 (이미 설치된 경우)
bash ~/somun/run_kr_rescan.sh

# 토큰 없이 로컬 시험 (업로드 생략)
python3 scan/kr_rescan.py --auto --max-items 10 --dry-run --no-push
```

### 로컬(diff 점검)에서 읽는 법

`https://raw.githubusercontent.com/Arista-Network/somun/scan-state/kr-rescan/latest.json` 의 `source_diff` 가 이번 회차
`summary.diff_file` 과 같으면, 그 `results` 의 `status: "ok"` 들은 국내 IP 에서 실제로 열린 것 → `blocked` 재확인을 그 결과로 대체한다.
`pending_remaining > 0` 이면 아직 다 돌지 않은 것(다음 실행에서 이어서 처리).
