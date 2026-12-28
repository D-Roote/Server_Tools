# DCInside 게시글 → Telegram 알림

지정한 갤러리·말머리의 새 글을 주기적으로 조회해 Telegram으로 알림을 보내는 서비스입니다.

## 디렉토리 구조

```text
DC-Watcher/
├── watcher.py              # 조회·파싱·알림 메인 프로그램
├── install_service.sh      # systemd 서비스 설치 스크립트
├── requirements.txt        # Python 의존성
├── targets.json.example    # 조회 대상 예시 (갤러리, 말머리, 페이지 수)
├── telegram.json.example   # Telegram Bot API 설정 예시
├── .env.example            # 조회 간격 예시
├── tests/
│   ├── test_watcher.py     # 파싱·상태·Telegram 전송 테스트
│   └── test_interval.py    # 조회 간격·재시도 대기 테스트
├── targets.json            # 말머리별 조회 대상 설정 (배포본 미포함)
├── telegram.json           # webhook_url, chat_id 설정 (배포본 미포함)
├── .env                    # POLL_INTERVAL_SECONDS 설정 (배포본 미포함)
└── state.json              # 실행 시 생성되는 말머리별 마지막 전송 글 번호
```

## 설정 파일

- `targets.json`: `max_pages_per_check`(1~10, 기본 3)와 `targets` 목록을 지정합니다. 각 대상은 `gallery_id`, `gallery_type`(`mgallery` | `board` | `mini`, 기본 `mgallery`), `head_id`(숫자 말머리 ID), `head_name`(선택)으로 구성됩니다.
- `telegram.json`: `webhook_url`은 `https://api.telegram.org/bot<TOKEN>/sendMessage` 형식, `chat_id`는 수신 채팅 ID입니다.
- `.env`: `POLL_INTERVAL_SECONDS`에 0보다 큰 초 단위 숫자를 지정합니다. 우선순위는 프로세스 환경 변수 → `.env` → 기본값 60초입니다.
- `state.json`: 말머리별(`gallery_type:gallery_id:head_id`) 마지막으로 전송한 게시글 번호를 저장합니다. 직접 수정하지 않습니다.

## 작동 메커니즘

1. 각 대상의 글 목록을 1페이지부터 `max_pages_per_check` 페이지까지 조회합니다.
2. `search_head`로 걸러진 목록에서 공지·광고 행을 제외하고, 숫자 게시글 번호가 `state.json`의 마지막 번호보다 큰 글만 신규 글로 판정합니다.
3. 첫 실행이거나 상태가 없는 대상은 기존 글을 알리지 않고 현재 최고 번호만 기록합니다.
4. 신규 글은 번호 오름차순으로 Telegram `sendMessage`에 전송하고, 성공할 때마다 `state.json`에 즉시 기록합니다. 전송이 실패하면 다음 주기에 마지막 성공 번호 다음부터 다시 처리합니다.
5. Telegram이 429를 반환하면 `retry_after`만큼 기다린 뒤 최대 3회까지 재전송합니다.
6. 정상 조회 시에는 처리에 걸린 시간을 주기에서 차감하고 남은 시간만큼 대기합니다. 오류 시에는 30초 이상(조회 간격의 2배 중 큰 값)에서 시작해 최대 10분까지 재시도 대기를 2배씩 늘립니다.
7. 갤러리 페이지 요청은 브라우저 TLS 지문을 사용하는 `curl_cffi`(`impersonate="chrome"`)로 보냅니다.

## 서비스 실행

### 1. Telegram 준비

1. 텔레그램에서 **@BotFather**를 열어 `/newbot`으로 봇을 만들고 토큰을 받습니다.
2. 봇과의 개인 대화에서 `/start`를 전송합니다. 그룹으로 받을 경우 그룹에 봇을 초대합니다.
3. `https://api.telegram.org/bot<토큰>/getUpdates`에서 반환 JSON의 `message.chat.id`를 확인합니다. 그룹은 보통 음수입니다. `result`가 비어 있으면 봇에게 메시지를 보낸 뒤 다시 확인합니다.

### 2. 서버 설치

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

- `--test-telegram`: 텔레그램 연결 확인 메시지를 전송하고 종료합니다.
- `--once`: 게시글을 한 번만 확인하고 종료합니다. 설정이 정상이라면 첫 실행 시 기존 글 번호만 기록합니다.
- `install_service.sh`: 일반 사용자로 실행하며, `dc-watcher.service`를 등록·활성화하고 시작합니다.

### 3. 확인/운영

```bash
sudo systemctl status dc-watcher
sudo journalctl -u dc-watcher -f
sudo systemctl restart dc-watcher
sudo systemctl stop dc-watcher
```

### 4. 테스트

```bash
python3 -m unittest discover -s tests
```
