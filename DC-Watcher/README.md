# DCInside 게시글 → Telegram 알림

- `targets.json`: 갤러리 ID, 말머리 `head_id`, 장애 후 누락분 검색 페이지 수
- `telegram.json`: Telegram Bot API `sendMessage` URL 및 수신 `chat_id`
- `.env`: 조회 시작 간격(초). 예: `POLL_INTERVAL_SECONDS=0.5`
- `watcher.py`: 조회 및 알림 메인 프로그램
- `state.json`: 실행 시 생성되는 최종 전송 글 번호(말머리별)
- `install_service.sh`: Linux의 systemd 서비스 설치

## 1. Telegram 준비

1. 텔레그램에서 **@BotFather**를 열어 `/newbot`으로 봇을 만들고 토큰을 받습니다.
2. 봇과의 개인 대화에서 `/start`를 전송합니다. 그룹으로 받을 경우 그룹에 봇을 초대해 주세요.
3. `https://api.telegram.org/bot<토큰>/getUpdates`에 접속해 반환 JSON의 `message.chat.id`를 확인합니다. 그룹은 보통 음수입니다. `result`가 비어 있다면 봇에게 메시지를 보내고 재확인합니다.
4. 새 설치에서는 `cp -n telegram.json.example telegram.json`으로 설정 파일을 만든 뒤, `telegram.json`에 토큰이 들어간 `webhook_url`과 `chat_id`를 입력합니다.

**주의** : 토큰은 비밀이므로 외부 저장소에 올리지 마세요.

## 2. 서버 설치

```bash
sudo apt update && sudo apt install -y python3 python3-venv
# Oracle Linux 라면: sudo dnf install -y python3 python3-pip
cd ~/dc-watcher
cp -n .env.example .env
cp -n targets.json.example targets.json
cp -n telegram.json.example telegram.json
chmod 600 telegram.json
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python watcher.py --test-telegram
.venv/bin/python watcher.py --once
./install_service.sh
```

`--once`는 초기 실행 시 이전 글 번호만 기록하고 종료합니다. 평상시에는 신규 글만 알립니다.

## 3. 확인/운영

```bash
sudo systemctl status dc-watcher
sudo journalctl -u dc-watcher -f
sudo systemctl restart dc-watcher
sudo systemctl stop dc-watcher
```

기존 설치는 서비스 중지 후 기존 설치 폴더에 수정본을 덮어쓰고 `bash install_service.sh`를 실행하세요. 배포본에는 운영 중인 `telegram.json`, `targets.json`, `state.json`, `.env`, `.venv`가 포함되지 않습니다.

`.env`에 `POLL_INTERVAL_SECONDS=0.5`처럼 양의 정수 또는 소수를 지정하세요. 설정 우선순위는 프로세스 환경 변수 → 스크립트 폴더의 `.env` → 기존 `targets.json`의 `poll_interval_seconds` → 기본값 60초입니다. 설정 변경 후 `sudo systemctl restart dc-watcher`로 적용합니다. 기존 JSON 주기를 유지하려면 `.env`를 만들지 않거나 `POLL_INTERVAL_SECONDS` 줄을 지우세요(설치 절차의 `cp -n .env.example .env`는 60초가 적힌 `.env`를 만듭니다).

정상 조회에서는 한 차례 처리 시간을 주기에서 차감하고 남은 시간만 기다립니다. 처리가 주기보다 길면 끝난 직후 다음 조회를 시작합니다. 오류 시에는 30초 이상(조회 간격의 2배 중 큰 값)에서 시작해 최대 10분까지 재시도 대기 시간을 늘립니다. 새 글이 급격히 증가하거나 장애가 길어질 때는 `max_pages_per_check`를 늘릴 수 있지만 요청 횟수도 늘어납니다.

## 4. 예외 및 중복 처리

- 첫 기동 시 예전 글에 대한 알림은 전송하지 않습니다.
- 게시글의 숫자 ID를 기준으로 신규 글만 판단하며, 성공한 알림은 `state.json`에 즉시 기록합니다.
- 사이트 또는 텔레그램 접속 오류가 발생하면 마지막 성공 번호부터 다시 처리합니다.
- 아주 짧은 네트워크 장애로 텔레그램에서 메시지는 받았지만 응답이 유실되면 동일한 메시지가 한 번 더 도착할 수 있습니다.
- 게시물 ID를 유지한 채 말머리만 변경된 기존 글은 새 글로 처리하지 않습니다.
- 디시에서 현재 IP의 접속을 차단하면 프로그램은 접근 제한을 우회하지 않습니다.
