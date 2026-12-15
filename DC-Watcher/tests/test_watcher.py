import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import watcher

TARGET = {"gallery_type": "mgallery", "gallery_id": "sff", "head_id": 50, "head_name": "이벤트"}


def row(number, title, subject="🥳이벤트", num_text=None):
    return f'''<tr class="ub-content us-post" data-no="{number}">
      <td class="gall_num">{num_text or number}</td>
      <td class="gall_subject">{subject}</td>
      <td class="gall_tit"><a href="/mgallery/board/view/?id=sff&amp;no={number}">{title}</a><a class="reply_numbox">[3]</a></td>
      <td class="gall_writer" data-nick="테스터">테스터</td>
    </tr>'''


def page(*rows):
    return '<table class="gall_list"><tbody>' + ''.join(rows) + '</tbody></table>'


class WatcherTests(unittest.TestCase):
    def test_parse_filters_ads_and_other_heads(self):
        html = page(row(103, "신규 안내"), row(102, "다른 탭", "정보"), row(101, "이벤트 두번째"))
        posts = watcher.parse_posts(html, TARGET)
        self.assertEqual([p.number for p in posts], [103, 101])
        self.assertEqual(posts[0].title, "신규 안내")
        self.assertIn("no=103", posts[0].url)

    def test_notice_rows_are_skipped(self):
        html = page(row(999, "공지사항", num_text="공지"), row(103, "신규 안내"))
        self.assertEqual([p.number for p in watcher.parse_posts(html, TARGET)], [103])

    def test_does_not_infer_empty_on_block_page(self):
        with self.assertRaises(ValueError):
            watcher.parse_posts('<html><body>Access Denied</body></html>', TARGET)

    def test_old_to_new_order_and_page_backfill(self):
        class FakeSession:
            def __init__(self):
                self.pages = {
                    1: page(row(107, "7"), row(106, "6")),
                    2: page(row(105, "5"), row(104, "4"), row(103, "3")),
                    3: page(row(102, "2"), row(101, "1")),
                }
            def get(self, url, params, headers, timeout):
                class Response:
                    def __init__(self, content):
                        self.text = content
                        self.encoding = 'utf-8'
                        self.apparent_encoding = 'utf-8'
                    def raise_for_status(self):
                        return None
                return Response(self.pages[params['page']])

        posts = watcher.fetch_new_posts(FakeSession(), TARGET, 103, max_pages=3)
        self.assertEqual([p.number for p in posts], [104, 105, 106, 107])

    def test_first_run_seeds_without_sending(self):
        posts = [watcher.Post(10, "기존글", "https://example.com")]
        state = {}
        with patch.object(watcher, "fetch_new_posts", return_value=posts), \
             patch.object(watcher, "send_telegram") as send, \
             patch.object(watcher, "save_state") as save:
            watcher.poll_one(None, TARGET, {}, state, 3)
            self.assertEqual(state[watcher.state_key(TARGET)], 10)
            send.assert_not_called()
            save.assert_called_once()

    def test_partial_send_failure_resumes_after_success(self):
        posts = [watcher.Post(11, "첫번째", "https://example.com/11"),
                 watcher.Post(12, "두번째", "https://example.com/12")]
        state = {watcher.state_key(TARGET): 10}
        with patch.object(watcher, "fetch_new_posts", return_value=posts), \
             patch.object(watcher, "send_telegram", side_effect=[None, RuntimeError("error")]), \
             patch.object(watcher, "save_state") as save:
            with self.assertRaises(RuntimeError):
                watcher.poll_one(None, TARGET, {}, state, 3)
            self.assertEqual(state[watcher.state_key(TARGET)], 11)
            self.assertEqual(save.call_count, 1)


class TelegramTests(unittest.TestCase):
    def test_telegram_429_retries_after_delay(self):
        class Resp:
            def __init__(self, code, body):
                self.status_code, self._body = code, body
            def json(self):
                return self._body
        class FakeSession:
            def __init__(self):
                self.responses = [Resp(429, {"ok": False, "parameters": {"retry_after": 2}}), Resp(200, {"ok": True})]
            def post(self, url, json, timeout):
                return self.responses.pop(0)
        with patch.object(watcher.time, "sleep") as sleep:
            watcher.send_telegram(FakeSession(), {"webhook_url": "https://api.telegram.org/botX/sendMessage", "chat_id": "1"}, "m")
        sleep.assert_called_once_with(2.5)

    def test_telegram_send_uses_json_post(self):
        class FakeResponse:
            status_code = 200
            def json(self):
                return {"ok": True}
        class FakeSession:
            def post(self, url, json, timeout):
                self_url = 'https://api.telegram.org/botEXAMPLE/sendMessage'
                assert url == self_url
                assert json['chat_id'] == '-123'
                assert '이벤트' in json['text']
                assert json['link_preview_options']['is_disabled'] is True
                return FakeResponse()
        watcher.send_telegram(FakeSession(), {
            'webhook_url': 'https://api.telegram.org/botEXAMPLE/sendMessage',
            'chat_id': '-123'
        }, '새 이벤트 알림')

    def test_telegram_exception_does_not_expose_token(self):
        class FakeSession:
            def post(self, url, json, timeout):
                raise requests.exceptions.ConnectionError(f"Failed: {url}")
        import requests
        with self.assertRaises(RuntimeError) as captured:
            watcher.send_telegram(FakeSession(), {
                'webhook_url': 'https://api.telegram.org/botSECRET/sendMessage',
                'chat_id': '123',
            }, 'test')
        self.assertNotIn('SECRET', str(captured.exception))


if __name__ == "__main__":
    unittest.main()
