# OCI Monitor

Oracle Cloud 프리티어 Ampere A1 인스턴스의 자원 사용량을 감시하고, 등록한 소유자의 텔레그램 개인 채팅으로 경보와 일일 보고를 보냅니다.

## 주요 기능

- **사용량 조회** · CPU, 메모리, 루트 디스크 사용률과 네트워크 송수신 속도를 1분마다 측정합니다. OCI Monitoring의 CPU·메모리 지표는 5분마다 조회합니다.
- **이상 감지** · 기본 경보 기준은 CPU 85%, 메모리 90%, 디스크 85%, 송신 10 MiB/s입니다. 기준에 3회 연속 도달하면 경보를 보내고, 복구 조건을 충족하면 다시 알립니다.
- **보고와 이력** · 매일 오전 9시(한국시간)에 최근 24시간 요약을 보냅니다. 측정값과 이벤트는 SQLite에 30일간 보관하며, 채팅에서 변경한 설정은 재시작 후에도 유지됩니다.

## 텔레그램 명령어

| 명령 | 기능 |
| --- | --- |
| `/start`, `/help` | 명령 목록. `/help set`으로 설정 문법과 예시 확인 |
| `/status` | 최근 서버 사용량과 활성 경보 조회 |
| `/oci` | 최근 OCI 측정값과 측정 시각 조회 |
| `/docker`, `/docker 2` | 실행 중인 Docker 컨테이너별 CPU 사용률과 RAM 사용량을 페이지로 조회 |
| `/docker nginx` | 이름 또는 목록에 표시된 ID로 CPU, RAM, 네트워크, 블록 I/O 상세 조회 |
| `/report`, `/events` | 각각 최근 24시간 요약, 최근 이벤트 10개 조회 |
| `/settings` | 현재 경보·복구 기준과 일일 보고 시각 조회 |
| `/set cpu 90 75 4` | CPU 90% 이상이면 경보, 75% 이하면 복구. 각각 4회 연속 적용 |
| `/set daily 08:30`, `/set daily off` | 일일 보고 시각 변경(한국시간) 또는 자동 보고 중지 |
| `/reset cpu` | 지정한 항목만 기본값으로 복원. 보고 시각은 `/reset daily` |
| `/mute 60`, `/resume` | 새 경보·복구 알림을 60분간 정지하거나 즉시 재개. 수집과 일일 보고는 계속 |

경보 설정 형식은 `/set <항목> <경보값> <복구값> <연속 횟수>`입니다. `cpu`, `ram`, `disk`는 %, `tx`는 MiB/s를 사용합니다.

## 설치와 실행 가이드

Ubuntu 서버(OCI Ampere A1)에서 Docker로 실행하는 기준입니다.

### 1. 사전 준비 (OCI 콘솔)

1. **Oracle Cloud Agent 플러그인** · 인스턴스 상세 → *관리* 탭 → *Oracle Cloud Agent*에서 **Compute Instance Monitoring**을 활성화합니다. 메모리 지표는 이 플러그인이 있어야 수집됩니다.
2. **동적 그룹** · *Identity & Security → Domains → Dynamic groups*에서 아래 규칙으로 그룹(예: `oci-monitor-dg`)을 만듭니다.
   ```
   ANY {instance.id = '<INSTANCE_OCID>'}
   ```
3. **정책** · *Identity & Security → Policies*에서 정책을 추가합니다. 동적 그룹이 `Default` 도메인에 있으면 그룹 이름 앞에 도메인을 붙입니다.
   ```
   Allow dynamic-group 'Default'/'oci-monitor-dg' to read metrics in tenancy
   ```
   `tenancy`는 계정 전체(루트 구획)를 뜻하는 키워드라서, 하위 구획을 포함해 모든 구획의 지표를 읽을 수 있습니다. 특정 구획으로 제한하려면 `in compartment <구획 이름>`으로 바꾸면 됩니다.
4. **OCID 확인** · `INSTANCE_OCID`는 인스턴스 상세 화면, `COMPARTMENT_OCID`는 인스턴스가 속한 구획 상세 화면에서 복사합니다.

### 2. 텔레그램 봇 준비

1. 텔레그램에서 **@BotFather**에게 `/newbot`을 보내 봇을 만들고 **토큰**(`BOT_TOKEN`)을 받습니다.
2. 본인 숫자 ID(`OWNER_ID`)는 **@userinfobot**에게 아무 메시지나 보내 확인합니다. 개인 사용자 ID여야 하며 그룹 ID(음수)는 사용할 수 없습니다.
3. 만든 봇의 채팅창을 열어 `/start`를 한 번 보냅니다. 먼저 말을 걸지 않으면 봇이 메시지를 보낼 수 없습니다.

### 3. 서버에 Docker 설치 (Ubuntu)

이미 Docker Engine과 Compose v2가 있다면 건너뜁니다.

```bash
sudo apt update && sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# sudo 없이 사용 (적용하려면 재로그인 또는 newgrp)
sudo usermod -aG docker $USER && newgrp docker
docker compose version
```

> rootless Docker는 `network_mode: host`가 실제 호스트 네트워크를 가리키지 않아 송수신량이 틀어지므로 이 프로젝트에서는 사용하지 않습니다.

### 4. 설정

```bash
unzip OCI-Monitor.zip && cd OCI-Monitor
cp .env.example .env && chmod 600 .env
nano .env
```

| 변수 | 설명 |
| --- | --- |
| `BOT_TOKEN` | BotFather에서 받은 토큰 |
| `OWNER_ID` | 알림을 받을 본인의 텔레그램 숫자 ID |
| `INSTANCE_OCID` | 감시할 인스턴스 OCID |
| `COMPARTMENT_OCID` | 인스턴스가 속한 구획 OCID |
| `NET_IFACE` | 네트워크 인터페이스 이름. 기본값 `enp0s6` |

`NET_IFACE`는 아래 명령으로 확인합니다. 출력된 `dev` 뒤의 이름을 넣습니다.

```bash
ip route get 1.1.1.1
```

### 5. 실행과 확인

```bash
docker compose up -d --build
docker compose ps                       # monitor, docker-metrics 모두 Up 인지 확인
docker compose logs --tail=50 monitor
```

1. 봇 채팅에 `/start`를 보내 명령 목록이 오는지 확인합니다.
2. 약 1분 후 `/status`로 첫 측정값, 약 5분 후 `/oci`로 OCI 측정값을 확인합니다.
3. `/docker`로 컨테이너 목록이 나오면 정상입니다.

### 6. 운영

| 작업 | 명령 |
| --- | --- |
| 로그 보기 | `docker compose logs -f monitor` · `docker compose logs -f docker-metrics` |
| 재시작 | `docker compose restart` |
| 중지 | `docker compose down` (데이터 볼륨은 유지) |
| 업데이트 | 새 파일로 교체한 뒤 같은 디렉터리에서 `docker compose up -d --build` |
| 데이터까지 삭제 | `docker compose down -v` |

기존 설치를 갱신할 때는 이전과 같은 Compose 프로젝트 디렉터리 또는 프로젝트 이름을 사용해야 기존 SQLite 데이터 볼륨을 이어서 사용합니다. 이전 이름(`OCI-Watch`)으로 설치한 적이 있다면 `docker compose -p oci-watch up -d --build`처럼 기존 프로젝트 이름을 지정해야 데이터가 이어집니다. 새로 설치하면 필요 없습니다.

### 7. 문제 해결

| 증상 | 확인할 점 |
| --- | --- |
| 시작 시 `필수 설정 확인 · ...` 로 종료 | `.env`의 해당 변수가 비어 있지 않은지 확인 |
| 봇이 응답하지 않음 | 개인 채팅에서 `/start`를 보냈는지, `OWNER_ID`가 본인 ID인지, 토큰이 맞는지 확인. 5분 넘게 지난 명령은 무시됩니다 |
| `로컬 수집 실패 · NET_IFACE와 디스크 경로 확인` | `NET_IFACE` 이름을 `ip route get 1.1.1.1`로 다시 확인 |
| `OCI 조회 실패 ... 401/404` | 동적 그룹 규칙의 인스턴스 OCID, 정책의 구획 이름, `.env`의 OCID 확인 |
| `MemoryUtilization · 최근 30분 데이터 없음` | Compute Instance Monitoring 플러그인 활성화 여부 확인 (활성화 후 몇 분 소요) |
| `/docker`가 "측정값 대기 중" | `docker compose logs docker-metrics`로 Docker 소켓 접근 오류 확인 |

### Docker 컨테이너 지표

별도 수집 서비스가 Linux 호스트의 Docker Engine에서 약 1분 간격으로 스냅샷을 가져옵니다. CPU 100%는 코어 하나를 전부 사용한 값입니다. 네트워크 송수신과 블록 I/O는 누적 바이트를 MiB로 표시합니다. Docker가 제공하지 않는 항목은 `—`로 표시됩니다.

기본 설치는 `/var/run/docker.sock`을 사용하는 Linux Docker Engine 기준입니다. Docker 소켓은 네트워크가 차단된 수집 서비스에만 연결합니다. 소켓을 읽기 전용으로 마운트해도 데몬 API 자체 권한은 제한되지 않으므로, 봇은 수집 서비스가 만든 스냅샷 볼륨만 읽습니다. 조회 오류는 `docker compose logs --tail=50 docker-metrics`에서 확인합니다.

## 개발 테스트

- `oci_monitor/` · 서버 실행 코드
- `tests/` · 경보, 설정, 접근 권한, OCI 응답 테스트

```bash
python3 -m unittest discover -s tests -v
```
