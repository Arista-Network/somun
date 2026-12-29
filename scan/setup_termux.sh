#!/data/data/com.termux/files/usr/bin/bash
# 소문 공기계(Termux) 국내 IP 재스캔 설치 스크립트 (kr_rescan.py v3 · 차단 자동 연동)
#   curl -fsSL https://raw.githubusercontent.com/Arista-Network/somun/main/scan/setup_termux.sh | bash
set -e

echo "=== 소문 공기계(한국 IP) 재스캔 자동 설치 (kr_rescan v3) ==="
# 토큰: ~/.config/somun/token (권장) 또는 ~/.somun_token (v2 기존 경로도 그대로 지원)
if [ ! -s "$HOME/.config/somun/token" ] && [ ! -s "$HOME/.somun_token" ]; then
  echo "오류: GitHub 토큰 파일이 없습니다."
  echo "  mkdir -p ~/.config/somun && chmod 700 ~/.config/somun"
  echo "  printf '%s' 'github_pat_...' > ~/.config/somun/token && chmod 600 ~/.config/somun/token"
  echo "  (Fine-grained PAT: Arista-Network/somun 저장소만 · Contents: Read and write)"
  exit 1
fi
if [ -e "$HOME/.config/somun/token" ]; then
  chmod 600 "$HOME/.config/somun/token" 2>/dev/null || true
fi
if [ -e "$HOME/.somun_token" ]; then
  chmod 600 "$HOME/.somun_token" 2>/dev/null || true
fi

pkg update -y >/dev/null 2>&1 || true
pkg install -y python cronie curl >/dev/null 2>&1 || true
termux-wake-lock || true

echo "curl_cffi 설치 시도 (차단 우회용, 실패 시 urllib 폴백)..."
python3 -m pip install --upgrade curl_cffi >/dev/null 2>&1 || echo "  → curl_cffi 설치 생략 (urllib + SSL 폴백으로 정상 동작)"

mkdir -p "$HOME/somun"
RAW="https://raw.githubusercontent.com/Arista-Network/somun/main/scan"
curl -fsSL "$RAW/kr_rescan.py"     -o "$HOME/somun/kr_rescan.py"     && chmod +x "$HOME/somun/kr_rescan.py"
curl -fsSL "$RAW/run_kr_rescan.sh" -o "$HOME/somun/run_kr_rescan.sh" && chmod +x "$HOME/somun/run_kr_rescan.sh"

# cronie 시작 및 매일 00:55 / 18:55 KST 실행 등록
#   (Actions 스캔 완료가 00:48·18:33 무렵 → 그 뒤에 자동으로 최신 회차 summary 를 잡고,
#    아직 없으면 kr_rescan.py --auto 가 최대 15분(--wait 900) 기다린다)
crond || true
CRON_JOB="55 0,18 * * * bash $HOME/somun/run_kr_rescan.sh >> $HOME/somun/rescan.log 2>&1"
( crontab -l 2>/dev/null | grep -v "kr_rescan" || true; echo "$CRON_JOB" ) | crontab -

echo "설치 완료! 등록된 스케줄:"
crontab -l | grep kr_rescan || true
echo ""
echo "지금 바로 1회 실행합니다..."
bash "$HOME/somun/run_kr_rescan.sh"
