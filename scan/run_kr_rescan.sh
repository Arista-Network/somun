#!/data/data/com.termux/files/usr/bin/bash
# 소문 공기계(Termux, 한국 IP) 국내IP 재스캔 원클릭 래퍼 (kr_rescan.py v3)
#   1) main 브랜치의 최신 kr_rescan.py 로 자동 갱신(curl)
#   2) kr_rescan.py --auto 실행 (인자는 그대로 전달)
# 예) bash ~/somun/run_kr_rescan.sh            # 기본(--auto, 최대 500곳, 30분 상한)
#     bash ~/somun/run_kr_rescan.sh --max-items 50 --dry-run --no-push
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR" || exit 1

RAW="https://raw.githubusercontent.com/Arista-Network/somun/main/scan"
if curl -fsSL --max-time 30 "$RAW/kr_rescan.py" -o "$DIR/kr_rescan.py.new" 2>/dev/null; then
  mv "$DIR/kr_rescan.py.new" "$DIR/kr_rescan.py"
  chmod +x "$DIR/kr_rescan.py"
else
  rm -f "$DIR/kr_rescan.py.new"
  echo "경고: kr_rescan.py 최신본 받기 실패 - 받아 둔 파일로 진행"
fi

termux-wake-lock 2>/dev/null || true
python3 "$DIR/kr_rescan.py" --auto "$@"
RC=$?
termux-wake-unlock 2>/dev/null || true
exit $RC
