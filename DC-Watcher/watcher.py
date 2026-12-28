#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import logging
import os
import math
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlparse

from curl_cffi import requests
from bs4 import BeautifulSoup, SoupStrainer

try:  # lxml이 있으면 html.parser보다 파싱이 훨씬 빠르므로 CPU 사용량이 줄어듭니다.
    import lxml  # noqa: F401
    HTML_PARSER = "lxml"
except ImportError:
    HTML_PARSER = "html.parser"

HERE = Path(__file__).resolve().parent
TARGETS_FILE = HERE / "targets.json"
TELEGRAM_FILE = HERE / "telegram.json"
STATE_FILE = HERE / "state.json"
LOG = logging.getLogger("dcwatch")

# 디시인사이드 앞단 Cloudflare가 일반 HTTP 클라이언트의 TLS 지문을 챌린지로 막으므로
# 브라우저 TLS 지문을 흉내 내는 curl_cffi를 사용합니다.
IMPERSONATE = "chrome"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
    "Referer": "https://gall.dcinside.com/",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}


@dataclass(frozen=True)
class Post:
    number: int
    title: str
    url: str
    writer: str = ""


def read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: 최상위 형식은 JSON 객체여야 합니다.")
    return data


def poll_interval() -> float:
    key = "POLL_INTERVAL_SECONDS"
    value = os.environ.get(key)
    env_file = HERE / ".env"
    if value is None and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            name, separator, setting = line.partition("=")
            if separator and name.strip().removeprefix("export ").strip() == key:
                value = setting.split("#", 1)[0].strip().strip("\"'")
    if value is None:
        value = 60
    try:
        interval = float(str(value))
    except ValueError:
        interval = math.nan
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError(f"{key}에는 0보다 큰 유한한 초 단위 숫자를 입력하세요.")
    return interval


def load_settings() -> tuple[dict, dict]:
    targets_cfg = read_json(TARGETS_FILE)
    telegram_cfg = read_json(TELEGRAM_FILE)

    targets_cfg["poll_interval_seconds"] = poll_interval()

    max_pages = int(targets_cfg.get("max_pages_per_check", 3))
    if not 1 <= max_pages <= 10:
        raise ValueError("max_pages_per_check는 1~10이어야 합니다.")
    targets_cfg["max_pages_per_check"] = max_pages

    targets = targets_cfg.get("targets")
    if not isinstance(targets, list) or not targets:
        raise ValueError("targets.json에 최소 한 개의 targets 항목이 있어야 합니다.")

    for target in targets:
        if not isinstance(target, dict):
            raise ValueError("각 targets 항목은 객체여야 합니다.")
        gallery_id = str(target.get("gallery_id", ""))
        gallery_type = str(target.get("gallery_type", "mgallery"))
        head_id = str(target.get("head_id", ""))
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", gallery_id):
            raise ValueError("gallery_id에는 영문, 숫자, _ 또는 -만 사용할 수 있습니다.")
        if gallery_type not in ("mgallery", "board", "mini"):
            raise ValueError("gallery_type은 mgallery, board 또는 mini여야 합니다.")
        if not head_id.isdecimal():
            raise ValueError("head_id는 숫자여야 합니다.")

    url = str(telegram_cfg.get("webhook_url", ""))
    parsed = urlparse(url)
    if (parsed.scheme != "https" or parsed.hostname != "api.telegram.org"
            or not re.fullmatch(r"/bot[^/]+/sendMessage", parsed.path)
            or parsed.query or parsed.fragment or parsed.username or parsed.password):
        raise ValueError(
            "telegram.json의 webhook_url을 https://api.telegram.org/bot<TOKEN>/sendMessage 형식으로 입력하세요."
        )
    if not str(telegram_cfg.get("chat_id", "")).strip():
        raise ValueError("telegram.json의 chat_id를 입력하세요.")

    return targets_cfg, telegram_cfg


def state_key(target: dict) -> str:
    return f"{target.get('gallery_type', 'mgallery')}:{target['gallery_id']}:{target['head_id']}"


def load_state() -> dict[str, int]:
    if not STATE_FILE.exists():
        return {}
    raw = read_json(STATE_FILE)
    # 손상된 상태를 조용히 초기화하면 기존 글 알림이 누락되므로 예외로 처리합니다.
    result = {}
    for key, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("state.json에 유효하지 않은 게시글 번호가 있습니다.")
        result[key] = value
    return result


def save_state(state: dict[str, int]) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".state-", dir=HERE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(state, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp_name, STATE_FILE)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def parse_posts(html: str, target: dict) -> list[Post]:
    # 사이드바 등 글 목록과 무관한 부분은 트리로 만들지 않아 CPU 사용량을 줄입니다.
    soup = BeautifulSoup(html, HTML_PARSER, parse_only=SoupStrainer("table", class_="gall_list"))
    if soup.select_one("table.gall_list") is None:
        raise ValueError("글 목록 테이블을 찾지 못했습니다. 페이지 구조나 접근 제한을 확인하세요.")

    gallery_id = target["gallery_id"]
    gallery_type = target.get("gallery_type", "mgallery")
    head_id = str(target["head_id"])
    head_name = str(target.get("head_name", "")).strip()

    posts: dict[int, Post] = {}
    rows = soup.select("table.gall_list tr.ub-content.us-post")
    for row in rows:
        # 공지/설문/광고 행도 data-no를 가지므로, 화면에 표시되는 번호 칸이 숫자인 행만 사용합니다.
        # (공지 번호가 기준점으로 잡히면 실제 새 글 알림이 누락될 수 있음)
        num_cell = row.select_one("td.gall_num")
        raw_number = num_cell.get_text(strip=True) if num_cell else str(row.get("data-no", ""))
        if not raw_number.isdecimal():
            continue

        # 서버에서 말머리를 필터링하지만, 다른 말머리의 글이 섞이면 이중으로 걸러냅니다.
        if head_name:
            subject = row.select_one("td.gall_subject")
            if subject is not None and head_name not in subject.get_text(" ", strip=True):
                continue

        link = row.select_one('td.gall_tit a[href*="/board/view/"]:not(.reply_numbox)')
        if link is None:
            continue
        title = link.get_text(" ", strip=True)
        if not title:
            continue
        writer_el = row.select_one("td.gall_writer")
        writer = ""
        if writer_el is not None:
            writer = writer_el.get("data-nick", "") or writer_el.get_text(" ", strip=True)
        number = int(raw_number)
        post_url = (
            f"https://gall.dcinside.com/{gallery_type}/board/view/"
            f"?id={quote(gallery_id)}&no={number}&page=1&search_head={quote(head_id)}"
        )
        posts[number] = Post(number=number, title=title, url=post_url, writer=writer)

    if rows and not posts:
        raise ValueError("게시글 행은 있지만 게시글을 파싱하지 못했습니다. HTML 구조를 확인하세요.")
    return sorted(posts.values(), key=lambda p: p.number, reverse=True)


def fetch_page(session: requests.Session, target: dict, page: int) -> list[Post]:
    gallery_type = target.get("gallery_type", "mgallery")
    url = f"https://gall.dcinside.com/{gallery_type}/board/lists/"
    params = {
        "id": target["gallery_id"],
        "sort_type": "N",
        "search_head": str(target["head_id"]),
        "page": page,
    }
    response = session.get(url, params=params, headers=HEADERS, timeout=(5, 12))
    response.raise_for_status()
    # 매 조회마다 apparent_encoding(문자 집합 추정)을 돌리면 CPU를 낭비하고 오탐 위험이 있으므로,
    # 헤더에 charset이 있으면 그대로 쓰고 없으면 UTF-8로 고정합니다.
    content_type = (getattr(response, "headers", None) or {}).get("Content-Type", "")
    response.encoding = response.encoding if "charset=" in content_type.lower() else "utf-8"
    return parse_posts(response.text, target)


def fetch_new_posts(session: requests.Session, target: dict,
                    last_seen: int | None, max_pages: int) -> list[Post]:
    collected: dict[int, Post] = {}
    for page in range(1, max_pages + 1):
        posts = fetch_page(session, target, page)
        if not posts:
            break
        for post in posts:
            if last_seen is None or post.number > last_seen:
                collected[post.number] = post
        if last_seen is None or any(post.number <= last_seen for post in posts):
            break
    else:
        LOG.warning("기준점(%s)까지 도달하지 못했습니다. 일부 글이 누락됐을 수 있으니 "
                    "max_pages_per_check를 늘리세요.", last_seen)
    return sorted(collected.values(), key=lambda p: p.number)


def send_telegram(session: requests.Session, telegram: dict, message: str) -> None:
    # Telegram은 일반적인 수신 웹훅이 아니라 Bot API sendMessage 엔드포인트입니다.
    for attempt in range(3):
        try:
            response = session.post(
                telegram["webhook_url"],
                json={
                    "chat_id": str(telegram["chat_id"]),
                    "text": message[:4096],
                    "link_preview_options": {"is_disabled": True},
                },
                timeout=(5, 12),
            )
        except requests.RequestsError as exc:
            # 예외 메시지에는 봇 토큰이 들어간 URL이 있을 수 있으므로 노출하지 않음
            raise RuntimeError(f"Telegram 연결 오류: {type(exc).__name__}") from None

        if response.status_code == 429 and attempt < 2:
            # 전송 제한(채팅당 약 1건/초, 그룹 20건/분): 429는 미전송이므로 안전하게 재시도
            try:
                wait = float(response.json()["parameters"]["retry_after"])
            except (ValueError, KeyError, TypeError):
                wait = 5.0
            wait = min(max(wait, 1.0), 60.0) + 0.5
            LOG.warning("Telegram 전송 제한(429): %.1f초 후 재시도", wait)
            time.sleep(wait)
            continue
        break

    if response.status_code != 200:
        raise RuntimeError(f"Telegram API HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError:
        raise RuntimeError("Telegram API가 JSON이 아닌 응답을 반환했습니다.") from None
    if data.get("ok") is not True:
        raise RuntimeError(f"Telegram API 오류: {str(data.get('description', 'Unknown'))[:120]}")


def notify_text(post: Post, target: dict) -> str:
    name = target.get("head_name") or f"head={target['head_id']}"
    result = f"🔔 [{target['gallery_id']} / {name}] 새 글\n{post.title}"
    if post.writer:
        result += f"\n작성자: {post.writer}"
    return f"{result}\n\n{post.url}"


def poll_one(session: requests.Session, target: dict, telegram: dict,
             state: dict[str, int], max_pages: int) -> None:
    key = state_key(target)
    last_seen = state.get(key)
    new_posts = fetch_new_posts(session, target, last_seen, max_pages)

    if last_seen is None:
        # 첫 가동 시 기존 글에 대한 대량 알림 방지
        state[key] = max((p.number for p in new_posts), default=0)
        save_state(state)
        LOG.info("초기 기준점 설정 [%s]: %s (기존 글 알림 생략)", key, state[key])
        return

    if not new_posts:
        LOG.debug("새 글 없음 [%s]", key)
        return

    LOG.info("새 글 %d건 발견 [%s]", len(new_posts), key)
    for post in new_posts:
        send_telegram(session, telegram, notify_text(post, target))
        # 전송 성공한 게시글까지만 기록해 실패 시 미전송 글을 재시도합니다.
        state[key] = max(state[key], post.number)
        save_state(state)
        LOG.info("알림 성공: %d | %s", post.number, post.title[:90])


def main() -> int:
    parser = argparse.ArgumentParser(description="DCInside 말머리 새 글 텔레그램 알림")
    parser.add_argument("--once", action="store_true", help="게시글을 한 번만 확인하고 종료")
    parser.add_argument("--test-telegram", action="store_true", help="텔레그램 연결 확인 알림 전송 후 종료")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        settings, telegram = load_settings()
        state = load_state()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        LOG.error("설정 또는 상태 파일 오류: %s", exc)
        return 1

    with requests.Session(impersonate=IMPERSONATE) as session:
        if args.test_telegram:
            try:
                send_telegram(session, telegram, "✅ 디시인사이드 새 글 알림 테스트 성공")
            except RuntimeError as exc:
                LOG.error("%s", exc)
                return 1
            LOG.info("테스트 메시지 전송 성공")
            return 0

        base_interval = settings["poll_interval_seconds"]
        failures = 0
        LOG.info("시작: %d개 말머리, 조회 간격 %s초", len(settings["targets"]), base_interval)
        try:
            while True:
                started = time.monotonic()
                had_error = False
                for target in settings["targets"]:
                    try:
                        poll_one(session, target, telegram, state, settings["max_pages_per_check"])
                    except (requests.RequestsError, RuntimeError, ValueError) as exc:
                        LOG.warning("조회/알림 오류 [%s]: %s", state_key(target), exc)
                        had_error = True
                if args.once:
                    return 1 if had_error else 0

                if had_error:
                    failures += 1
                    # 차단/장애 시 과도한 반복 요청 방지(최대 10분)
                    delay = min(600, max(30, base_interval * 2) * 2 ** min(failures - 1, 5))
                else:
                    failures = 0
                    delay = max(0, base_interval - (time.monotonic() - started))
                LOG.debug("다음 확인까지 %.1f초", delay)
                time.sleep(delay)
        except KeyboardInterrupt:
            LOG.info("사용자 요청으로 종료")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
