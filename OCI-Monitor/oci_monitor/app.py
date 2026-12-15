import json
import os
import threading
import time
from datetime import datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from oci_monitor import cloud
from oci_monitor.monitor import KST, command, connect, counters, enqueue, event, get, put, report, sample


def telegram(method, payload):
    req = Request("https://api.telegram.org/bot" + os.environ["BOT_TOKEN"] + "/" + method,
                  data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=35) as res:
        body = json.load(res)
    if not body["ok"]:
        raise RuntimeError("Telegram API")
    return body["result"]


def accept(db, updates, owner, now):
    with db:
        for update in updates:
            seq = update["update_id"] + 1
            msg = update.get("message", {})
            chat = msg.get("chat", {})
            if (chat.get("type") == "private" and chat.get("id") == owner
                    and msg.get("from", {}).get("id") == owner and msg.get("text")
                    and 0 <= now - msg.get("date", 0) <= 300):
                enqueue(db, command(db, msg["text"], now))
            put(db, "offset", seq)
            put(db, "last_update", now)


def bot(path):
    db = connect(path)
    owner = int(os.environ["OWNER_ID"])
    delay = 1
    while True:
        try:
            row = db.execute("select id,msg from queue order by id limit 1").fetchone()
            if row:
                try:
                    telegram("sendMessage", {"chat_id": owner, "text": row[1][:4096]})
                except HTTPError as exc:
                    if exc.code != 400:  # 400은 재시도해도 실패하므로 폐기
                        raise
                    print("Telegram dropped message", flush=True)
                with db:
                    db.execute("delete from queue where id=?", (row[0],))
            payload = {"timeout": 0 if row else 12, "allowed_updates": ["message"]}
            if time.time() - get(db, "last_update", 0) < 6 * 86400:
                payload["offset"] = get(db, "offset", 0)
            updates = telegram("getUpdates", payload)
            accept(db, updates, owner, int(time.time()))
            delay = 1
        except (OSError, ValueError, RuntimeError) as exc:
            pause = delay
            if isinstance(exc, HTTPError):
                print("Telegram HTTP", exc.code, flush=True)
                if exc.code == 429:
                    try:
                        pause = max(delay, int(json.load(exc)["parameters"]["retry_after"]))
                    except (ValueError, KeyError):
                        pass
            else:
                print("Telegram", type(exc).__name__, flush=True)
            time.sleep(pause)
            delay = min(60, delay * 2)


def collect(path):
    db = connect(path)
    old = None
    while True:
        now = int(time.time())
        try:
            new = counters()
            if old is not None:
                sample(db, old, new, now)
            old = new
            ok = True
        except (OSError, KeyError, ValueError) as exc:
            old = None
            ok = False
            print("Local collector", type(exc).__name__, flush=True)
        local = datetime.fromtimestamp(now, KST)
        day = local.date().isoformat()
        with db:
            if ok != get(db, "local_ok", True):
                event(db, now, "로컬 수집 복구" if ok else "로컬 수집 실패 · NET_IFACE와 디스크 경로 확인")
            put(db, "local_ok", ok)
            clock = get(db, "cfg.daily", "09:00")
            due = clock != "off" and local.strftime("%H:%M") >= clock
            if due and day != get(db, "daily") and db.execute("select 1 from samples limit 1").fetchone():
                enqueue(db, "일일 보고\n" + report(db, now))
                put(db, "daily", day)
        time.sleep(60)


def main():
    for key in ("BOT_TOKEN", "OWNER_ID", "NET_IFACE", "INSTANCE_OCID", "COMPARTMENT_OCID"):
        if not os.environ.get(key):
            raise SystemExit("필수 설정 확인 · " + key)
    if int(os.environ["OWNER_ID"]) <= 0:
        raise SystemExit("개인 사용자 숫자 ID 필요")
    path = "/data/monitor.sqlite"
    connect(path).close()
    threads = [threading.Thread(target=fn, args=(path,), daemon=True)
               for fn in (collect, cloud.worker, bot)]
    for thread in threads:
        thread.start()
    while all(t.is_alive() for t in threads):
        time.sleep(5)
    raise SystemExit(1)


if __name__ == "__main__":
    main()
