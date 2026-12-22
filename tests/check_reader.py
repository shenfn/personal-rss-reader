"""Offline checks using a local feed server and a temporary SQLite cache."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reader import Cache, Collector, parse_feed, web_url

RSS = b"""<rss version="2.0"><channel><item><title>First</title>
<link>https://example.org/a#fragment</link><description>&lt;p&gt;Hello&lt;/p&gt;&lt;script&gt;bad()&lt;/script&gt;</description>
<pubDate>Tue, 02 Jan 2024 12:00:00 GMT</pubDate><author>A</author></item></channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Second</title>
<link rel="alternate" href="/b"/><updated>2024-01-03T12:00:00Z</updated>
<author><name>B</name></author><summary>Text</summary></entry></feed>"""


class FeedServer(BaseHTTPRequestHandler):
    mode = "ok"
    requests = []

    def do_GET(self):
        type(self).requests.append(self.path)
        if self.path == "/bad" or self.mode == "fail":
            self.send_error(503)
        elif self.headers.get("If-None-Match") == '"v1"' and self.mode == "ok":
            self.send_response(304)
            self.end_headers()
        else:
            self.send_response(200)
            self.send_header("ETag", '"v1"' if self.mode == "ok" else '"v2"')
            self.end_headers()
            self.wfile.write(RSS if self.mode == "ok" else ATOM)

    def log_message(self, *args):
        pass


def wait_cycle(collector):
    assert collector.start()
    deadline = time.monotonic() + 10
    while collector.lock.locked() and time.monotonic() < deadline:
        time.sleep(.02)
    assert not collector.lock.locked(), "采集超时"


def main():
    markup = (Path(__file__).resolve().parents[1] / "index.html").read_text(encoding="utf-8")
    ids = re.findall(r'\bid="([^"]+)"', markup)
    assert len(ids) == len(set(ids)), "HTML 存在重复 ID"
    assert set(re.findall(r'href="#([^"]+)"', markup)) <= set(ids), "图标引用不存在"
    parsed = parse_feed(RSS, "https://example.org/feed")
    assert len(parsed) == 1 and parsed[0]["link"] == "https://example.org/a"
    assert parsed[0]["summary"] == "Hello" and parsed[0]["date"].startswith("2024-01-02T12:")
    atom = parse_feed(ATOM, "https://example.org/feed")
    assert atom[0]["link"] == "https://example.org/b" and atom[0]["author"] == "B"
    inherited = ATOM.replace(b"<entry>", b"<author><name>Feed author</name></author><entry>")
    inherited = inherited.replace(b"<author><name>B</name></author>", b"")
    assert parse_feed(inherited, "https://example.org/feed")[0]["author"] == "Feed author"
    assert not web_url("javascript:alert(1)") and not web_url("https://user:pass@example.org/")
    try:
        parse_feed(b'<!DOCTYPE rss [<!ENTITY x "bad">]><rss/>', "https://example.org/")
        raise AssertionError("DTD 未被拒绝")
    except ValueError:
        pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        feeds = [{"id": "ok", "url": base + "/ok"}, {"id": "bad", "url": base + "/bad"}]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cache.sqlite3"
            cache = Cache(path)
            collector = Collector(feeds, {"timeout_seconds": 2, "retries": 1}, cache)
            wait_cycle(collector)
            assert len(cache.articles(["ok"])) == 1
            assert cache.states()["bad"]["error"] and FeedServer.requests.count("/bad") == 2
            first_success = cache.states()["ok"]["last_success"]
            wait_cycle(collector)  # Conditional request returns 304.
            assert len(cache.articles(["ok"])) == 1 and cache.states()["ok"]["etag"] == '"v1"'
            FeedServer.mode = "fail"
            wait_cycle(collector)
            assert cache.states()["ok"]["error"] and cache.states()["ok"]["last_success"] >= first_success
            assert len(Cache(path).articles(["ok"])) == 1
            FeedServer.mode = "recovered"
            wait_cycle(collector)
            assert not cache.states()["ok"]["error"] and len(cache.articles(["ok"])) == 2
            wait_cycle(collector)
            assert len(cache.articles(["ok"])) == 2
    finally:
        server.shutdown()
        server.server_close()
    print("通过：RSS/Atom、安全处理、并发隔离、重试、304、缓存、失败保留、恢复与去重")


if __name__ == "__main__":
    main()
