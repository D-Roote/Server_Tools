import json
import math
import re
import os
import shutil
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from oci_monitor import docker_metrics

KST = timezone(timedelta(hours=9))
# trigger, recovery, consecutive samples, display unit
RULES = {"cpu": (85, 75, 3, "%"), "ram": (90, 85, 3, "%"),
         "disk": (85, 80, 3, "%"), "tx": (10, 7, 3, "MiB/s")}
LABEL = {"cpu": "CPU", "ram": "메모리", "disk": "디스크", "rx": "수신", "tx": "송신"}


def connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.execute("pragma journal_mode=WAL")
    db.executescript("""
        create table if not exists kv(k text primary key, v text not null);
        create table if not exists samples(t integer primary key, cpu real, ram real,
                                            disk real, rx real, tx real);
        create table if not exists events(id integer primary key, t integer, msg text);
        create table if not exists queue(id integer primary key, msg text);
    """)
    return db


def get(db, key, default=None):
    row = db.execute("select v from kv where k=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, key, value):
    db.execute("insert or replace into kv values(?,?)", (key, json.dumps(value)))


def stamp(t):
    return datetime.fromtimestamp(t, KST).strftime("%m-%d %H:%M KST")


def enqueue(db, msg):
    db.execute("insert into queue(msg) values(?)", (msg,))
    db.execute("delete from queue where id <= (select max(id) from queue) - 100")  # 장기 장애 시 무한 증가 방지


def event(db, now, msg):
    db.execute("insert into events(t,msg) values(?,?)", (now, msg))
    if now >= get(db, "mute", 0):
        enqueue(db, stamp(now) + " " + msg)


def evaluate(db, key, value, now, consecutive=True):
    high, low, needed = get(db, "cfg." + key, RULES[key][:3])
    unit = RULES[key][3]
    active, count = get(db, "rule." + key, [False, 0])
    if not consecutive:
        count = 0
    crossed = value is not None and (value <= low if active else value >= high)
    count = count + 1 if crossed else 0
    if count >= needed:
        active = not active
        count = 0
        event(db, now, f"{'경보' if active else '복구'} · {LABEL[key]} {value:.1f} {unit}")
    put(db, "rule." + key, [active, count])


def counters():
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    mem = dict((line.split(':')[0], int(line.split()[1]))
               for line in Path("/proc/meminfo").read_text().splitlines())
    iface = os.environ["NET_IFACE"]
    net = dict(line.strip().split(":", 1) for line in Path("/proc/net/dev").read_text().splitlines()[2:])
    data = net[iface].split()
    disk = shutil.disk_usage(os.getenv("DISK_PATH", "/host-root-marker"))
    return (time.monotonic(), sum(cpu), cpu[3] + cpu[4], int(data[0]), int(data[8]),
            100 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 100 * disk.used / (disk.used + disk.free))  # df와 동일 기준


def sample(db, old, new, now):
    dt = new[0] - old[0]
    total = new[1] - old[1]
    if dt <= 0 or total <= 0:
        return
    values = {"cpu": 100 * (1 - (new[2] - old[2]) / total), "ram": new[5], "disk": new[6]}
    for key, idx in (("rx", 3), ("tx", 4)):
        delta = new[idx] - old[idx]
        values[key] = delta / dt / 1048576 if delta >= 0 else None
    prev = db.execute("select max(t) from samples").fetchone()[0]
    with db:
        db.execute("insert or replace into samples values(?,?,?,?,?,?)",
                   (now, *(values[k] for k in ("cpu", "ram", "disk", "rx", "tx"))))
        for k in RULES:
            evaluate(db, k, values[k], now, prev is not None and 0 < now - prev <= 90 and dt <= 90)
        for table in ("events", "samples"):
            db.execute(f"delete from {table} where t < ?", (now - 30 * 86400,))


def report(db, now):
    row = db.execute("select count(*), avg(cpu), max(cpu), max(ram), max(disk), max(tx) "
                     "from samples where t>=?", (now - 86400,)).fetchone()
    if not row[0]:
        return "최근 24시간 표본 없음"
    tx = "미수집" if row[5] is None else f"{row[5]:.2f} MiB/s"
    return (f"최근 24시간 · {row[0]}개 표본\nCPU 평균 {row[1]:.1f}% / 최고 {row[2]:.1f}%"
            f"\n메모리 최고 {row[3]:.1f}% · 디스크 최고 {row[4]:.1f}%\n송신 최고 {tx}")


def status(db, now):
    row = db.execute("select * from samples order by t desc limit 1").fetchone()
    if not row:
        return "첫 로컬 표본 대기 중"
    lines = [f"로컬 · {stamp(row[0])} · {max(0,now-row[0])}초 전"]
    for k, v in zip(("cpu", "ram", "disk", "rx", "tx"), row[1:]):
        unit = "MiB/s" if k in ("rx", "tx") else "%"
        lines.append(f"{LABEL[k]} " + ("미수집" if v is None else f"{v:.2f} {unit}"))
    active = [LABEL[k] for k in RULES if get(db, "rule."+k, [False])[0]]
    mute = get(db, "mute", 0)
    lines.append("활성 경보 · " + (", ".join(active) or "없음"))
    if mute > now:
        lines.append("알림 재개 · " + stamp(mute))
    return "\n".join(lines)


GUIDE = {
    "docker": "실행 중인 컨테이너 사용량을 조회합니다. /docker 2 로 다음 페이지, /docker 이름 또는 ID 로 상세 조회.",
    "status": "현재 CPU·메모리·디스크·송수신과 활성 경보를 조회합니다.",
    "oci": "OCI에서 마지막으로 조회한 CPU·메모리와 측정 시각을 표시합니다.",
    "report": "최근 24시간의 사용량 통계를 즉시 표시합니다.",
    "events": "최근 경보·복구 이벤트를 최대 10개 표시합니다.",
    "mute": "새 경보와 복구 알림을 1~1440분 정지합니다. 예: /mute 60",
    "resume": "경보 알림을 재개하고 현재 상태를 표시합니다.",
    "settings": "현재 경보·복구 기준, 연속 표본 수, 일일 보고 시각을 조회합니다.",
    "set": ("경보 규칙: /set <cpu|ram|disk|tx> <경보값> <복구값> <연속 횟수>\n"
            "예: /set cpu 90 75 3 또는 /set tx 12.5 8 4\n"
            "CPU·메모리·디스크 단위는 %, 송신은 MiB/s입니다. "
            "복구값은 0 이상, 경보값 미만이며 횟수는 1~60입니다.\n"
            "일일 보고: /set daily 08:30 (한국시간) 또는 /set daily off"),
    "reset": "한 항목을 기본값으로 복원합니다. 예: /reset cpu 또는 /reset daily",
    "help": "명령별 사용법을 봅니다. 예: /help set",
    "start": "명령 목록을 표시합니다.",
}


def settings_line(db, key):
    if key == "daily":
        clock = get(db, "cfg.daily", "09:00")
        return "daily · 일일 보고 " + ("꺼짐" if clock == "off" else clock + " KST")
    high, low, count = get(db, "cfg." + key, RULES[key][:3])
    unit = RULES[key][3]
    return f"{key} · {LABEL[key]} 경보 ≥{high:g} {unit}, 복구 ≤{low:g} {unit}, 연속 {count}회"


def configure(db, words):
    reset = words[0] == "/reset"
    key = words[1] if len(words) > 1 else ""
    if key not in (*RULES, "daily") or (reset and len(words) != 2):
        return GUIDE["reset" if reset else "set"]
    if reset:
        value = "09:00" if key == "daily" else list(RULES[key][:3])
    elif key == "daily":
        if len(words) != 3 or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]|off", words[2]):
            return "사용법: /set daily 08:30 또는 /set daily off"
        value = words[2]
    else:
        if len(words) != 5:
            return GUIDE["set"]
        try:
            high, low = map(float, words[2:4])
            count = int(words[4])
        except ValueError:
            return "경보·복구값은 숫자, 연속 횟수는 1~60의 정수로 입력하세요."
        if not (math.isfinite(high) and 0 <= low < high and 1 <= count <= 60):
            return "0 ≤ 복구값 < 경보값이고 연속 횟수는 1~60이어야 합니다."
        if key != "tx" and high > 100:
            return "사용률 경보값은 100% 이하여야 합니다."
        value = [high, low, count]
    before = settings_line(db, key)
    old_value = get(db, "cfg." + key, "09:00" if key == "daily" else list(RULES[key][:3]))
    if value == old_value:
        return "이미 적용된 설정입니다.\n" + before
    put(db, "cfg." + key, value)
    if key != "daily":
        active, _ = get(db, "rule." + key, [False, 0])
        put(db, "rule." + key, [active, 0])
    return "이전: " + before + "\n적용: " + settings_line(db, key)


def command(db, msg, now):
    words = msg.split()
    if words:
        words[0] = words[0].split("@")[0]
    cmd = words[0] if words else ""
    if cmd in ("/help", "/start"):
        if len(words) > 1:
            topic = words[1].lstrip("/").lower()
            if topic in GUIDE:
                return "/" + topic + " · " + GUIDE[topic]
            return "도움말 항목을 찾을 수 없습니다. /help 로 목록을 확인하세요."
        return ("조회: /status /oci /docker /report /events\n알림: /mute /resume\n"
                "설정: /settings /set /reset\n도움말: /help <명령> · 예: /help set")
    if cmd == "/settings":
        return "\n".join(settings_line(db, key) for key in (*RULES, "daily"))
    if cmd == "/docker":
        return docker_metrics.display(words[1:], now)
    if cmd in ("/set", "/reset"):
        return configure(db, words)
    if cmd == "/status":
        return status(db, now)
    if cmd == "/report":
        return report(db, now)
    if cmd == "/oci":
        return get(db, "oci", "첫 OCI 조회 대기 중")
    if cmd == "/events":
        rows = db.execute("select t,msg from events order by id desc limit 10")
        return "\n".join(stamp(t) + " " + m for t,m in rows) or "최근 이벤트 없음"
    if cmd == "/mute":
        if len(words) != 2 or not words[1].isascii() or not words[1].isdigit() or len(words[1]) > 4 or not 1 <= int(words[1]) <= 1440:
            return "사용법 /mute 1~1440 (분)"
        until = now + 60 * int(words[1])
        put(db, "mute", until)
        return "새 경보 알림 일시정지 · " + stamp(until) + "까지"
    if cmd == "/resume":
        put(db, "mute", 0)
        return "경보 알림 재개\n" + status(db, now)
    return "알 수 없는 명령입니다. /help 로 명령 목록을 확인하세요."
