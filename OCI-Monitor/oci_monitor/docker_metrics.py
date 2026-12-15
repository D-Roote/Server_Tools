import http.client
import json
import os
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SNAPSHOT = Path("/docker-metrics/latest.json")
MIB = 1024 ** 2
PAGE_SIZE = 8


class DockerConnection(http.client.HTTPConnection):
    def connect(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(self.timeout)
            sock.connect("/var/run/docker.sock")
            self.sock = sock.dup()


def docker_get(path):
    conn = DockerConnection("localhost", timeout=8)
    try:
        conn.request("GET", path)
        with conn.getresponse() as response:
            if response.status != 200:
                raise OSError(f"Docker API HTTP {response.status}")
            return json.load(response)
    finally:
        conn.close()


def metrics(data):
    cpu = data.get("cpu_stats") or {}
    prev = data.get("precpu_stats") or {}
    current_usage = cpu.get("cpu_usage") or {}
    previous_usage = prev.get("cpu_usage") or {}
    cores = cpu.get("online_cpus") or len(current_usage.get("percpu_usage") or [])
    cpu_percent = None
    if "system_cpu_usage" in cpu and "system_cpu_usage" in prev and cores:
        system_delta = cpu["system_cpu_usage"] - prev["system_cpu_usage"]
        cpu_delta = current_usage.get("total_usage", 0) - previous_usage.get("total_usage", 0)
        if system_delta > 0 and cpu_delta >= 0:
            cpu_percent = 100 * cores * cpu_delta / system_delta

    memory = data.get("memory_stats") or {}
    stat = memory.get("stats") or {}
    usage = memory.get("usage")
    if usage is not None:
        cache = stat.get("total_inactive_file", stat.get("inactive_file", 0))
        if 0 <= cache < usage:
            usage -= cache
    limit = memory.get("limit")
    networks = data.get("networks") or {}
    block = (data.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []
    return {
        "cpu": cpu_percent,
        "memory": usage,
        "limit": limit,
        "rx": sum(n.get("rx_bytes", 0) for n in networks.values()) if networks else None,
        "tx": sum(n.get("tx_bytes", 0) for n in networks.values()) if networks else None,
        "read": sum(n.get("value", 0) for n in block if str(n.get("op", "")).lower() == "read") if block else None,
        "write": sum(n.get("value", 0) for n in block if str(n.get("op", "")).lower() == "write") if block else None,
    }


def read_container(container):
    cid = container["Id"]
    row = {"id": cid[:12], "name": (container.get("Names") or [cid[:12]])[0].lstrip("/")}
    if re.fullmatch(r"[a-f0-9]{64}", cid):
        try:
            row.update(metrics(docker_get(f"/containers/{cid}/stats?stream=false")))
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            pass  # Container may have stopped between listing and sampling.
    return row


def collect():
    while True:
        try:
            containers = docker_get("/containers/json?all=false")
            with ThreadPoolExecutor(max_workers=4) as pool:
                rows = list(pool.map(read_container, containers))
            rows.sort(key=lambda row: (row["name"], row["id"]))
            snapshot = {"at": int(time.time()), "rows": rows}
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
            print(f"Docker metrics: {type(exc).__name__}", flush=True)
            snapshot = {"at": int(time.time()), "error": True}
        temp = SNAPSHOT.with_suffix(".tmp")
        temp.write_text(json.dumps(snapshot), encoding="utf-8")
        os.chmod(temp, 0o644)
        temp.replace(SNAPSHOT)
        time.sleep(60)


def percent(value):
    return f"{value:.1f}%" if value is not None else "—"


def mib(value):
    return f"{value / MIB:.1f} MiB" if value is not None else "—"


def display(args, now):
    try:
        data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "Docker 측정값 대기 중 · docker-metrics 서비스 상태를 확인하세요."
    age = max(0, now - data["at"])
    if data.get("error"):
        return "Docker 지표 조회 실패 · docker-metrics 서비스 로그를 확인하세요."
    rows = data["rows"]
    header = f"Docker · {age}초 전" + (" · 지연" if age > 180 else "")
    if not rows:
        return header + "\n실행 중인 컨테이너가 없습니다."
    if len(args) > 1:
        return "사용법 /docker [페이지] 또는 /docker [컨테이너 이름·ID]"
    arg = args[0] if args else "1"
    matches = [r for r in rows if arg in (r["name"], r["id"])]
    if arg.isascii() and arg.isdigit() and len(arg) <= 9:
        pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
        if not 1 <= int(arg) <= pages:
            return f"페이지 범위 · /docker 1 ~ /docker {pages}"
        page = int(arg)
        lines = [f"{header} · {page}/{pages}페이지 · {len(rows)}개"]
        for row in rows[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]:
            label = f"{row['name'][:80]} [{row['id']}]"
            if "cpu" not in row:
                lines.append(label + " · 측정값 없음")
            else:
                lines.append(f"{label} · CPU {percent(row['cpu'])} · RAM {mib(row['memory'])}")
        return "\n".join(lines)
    if not matches:
        return "컨테이너를 찾을 수 없습니다. /docker 로 이름과 ID를 확인하세요."
    row = matches[0]
    title = f"{header}\n{row['name'][:160]} [{row['id']}]"
    if "cpu" not in row:
        return title + "\n측정값 없음 · 컨테이너 상태를 확인하세요."
    ram_percent = 100 * row["memory"] / row["limit"] if row["memory"] is not None and row["limit"] else None
    return (f"{title}\nCPU {percent(row['cpu'])}"
            f"\nRAM {mib(row['memory'])} / {mib(row['limit'])} ({percent(ram_percent)})"
            f"\n네트워크 수신 {mib(row['rx'])} / 송신 {mib(row['tx'])}"
            f"\n블록 I/O 읽기 {mib(row['read'])} / 쓰기 {mib(row['write'])}"
            "\n네트워크와 블록 I/O는 누적값입니다. — 는 미제공 지표입니다.")


if __name__ == "__main__":
    collect()
