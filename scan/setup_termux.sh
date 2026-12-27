#!/data/data/com.termux/files/usr/bin/bash
set -e

echo "=== 소문 공기계(한국 IP) 재스캔 자동 설치 ==="
if [ ! -f "$HOME/.somun_token" ]; then
  echo "오류: ~/.somun_token 파일이 없습니다. 먼저 토큰을 저장하세요."
  exit 1
fi

pkg update -y >/dev/null 2>&1 || true
pkg install -y python cronie >/dev/null 2>&1 || true
termux-wake-lock || true

echo "curl_cffi 설치 시도 (차단 우회용, 실패 시 urllib 폴백)..."
python3 -m pip install --upgrade curl_cffi >/dev/null 2>&1 || echo "  → curl_cffi 설치 생략 (urllib + SSL 폴백으로 정상 동작)"

mkdir -p "$HOME/somun"
curl -fsSL "https://raw.githubusercontent.com/Arista-Network/somun/main/scan/kr_rescan.py" -o "$HOME/somun/kr_rescan.py"
chmod +x "$HOME/somun/kr_rescan.py"

# cronie 시작 및 매일 00:40 / 18:40 KST (UTC+9 -> 기기 KST 기준) 실행 등록
crond || true
CRON_JOB="40 0,18 * * * python3 $HOME/somun/kr_rescan.py >> $HOME/somun/rescan.log 2>&1"
( crontab -l 2>/dev/null | grep -v "kr_rescan.py" || true; echo "$CRON_JOB" ) | crontab -

echo "설치 완료! 등록된 스케줄:"
crontab -l | grep kr_rescan.py || true
echo ""
echo "지금 바로 1회 테스트 실행합니다..."
python3 "$HOME/somun/kr_rescan.py"
