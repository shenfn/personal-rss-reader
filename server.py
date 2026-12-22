"""Run the reader on the loopback interface."""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit

from reader import Cache, Collector, load_feeds
from skills_source import FEED as SKILLS_FEED, SkillsSource

ROOT = Path(__file__).resolve().parent
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/favicon.svg": ("favicon.svg", "image/svg+xml")}


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False


def load_config(path):
    config = json.loads(path.read_text(encoding="utf-8"))
    for key, low, high in (("refresh_hours", 0.01, 8760), ("timeout_seconds", 1, 120), ("retries", 0, 5)):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError(f"{key} 必须在 {low} 到 {high} 之间")
    if not isinstance(config["retries"], int):
        raise ValueError("retries 必须为整数")
    return config


def make_handler(collector, skills):
    class Handler(BaseHTTPRequestHandler):
        def allowed_host(self):
            return self.headers.get("Host") in (
                f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

        def send_body(self, status, body, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, value):
            self.send_body(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            if not self.allowed_host():
                self.send_json(403, {"error": "Host 不允许"})
                return
            path = urlsplit(self.path).path
            if path in STATIC:
                file, mime = STATIC[path]
                self.send_body(200, (ROOT / file).read_bytes(), mime)
            elif path == "/api/status":
                self.send_json(200, self.status())
            elif path == "/api/articles":
                ids = [f["id"] for f in collector.feeds]
                articles = collector.cache.articles(ids)
                if skills.config.get("enabled", True):
                    articles += skills.articles()
                self.send_json(200, sorted(articles, key=lambda a: a["date"], reverse=True))
            else:
                self.send_json(404, {"error": "不存在"})

        def status(self):
            states = collector.cache.states()
            feeds = []
            for feed in collector.feeds:
                state = states.get(feed["id"])
                if state and state["url"] != feed["url"]:
                    state = None
                feeds.append({**feed, "state": state})
            cycle = collector.cache.last_cycle()
            skill_status = skills.status()
            if skills.config.get("enabled", True):
                feeds.append({**SKILLS_FEED, "state": {"last_success": skill_status["day"], "error": skill_status["error"]}})
            return {"feeds": feeds, "running": collector.lock.locked(),
                    "skills": skill_status,
                    "last_cycle": datetime.fromtimestamp(cycle, timezone.utc).isoformat() if cycle else None,
                    "refresh_hours": collector.config["refresh_hours"]}

        def do_POST(self):
            origin = self.headers.get("Origin")
            expected = f"http://{self.headers.get('Host')}"
            if not self.allowed_host() or (origin and origin != expected) or self.headers.get("X-Reader-Request") != "1":
                self.send_json(403, {"error": "请求不允许"})
                return
            path = urlsplit(self.path).path
            if path == "/api/skills/preferences":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 1000000:
                        raise ValueError("请求长度无效")
                    ids = json.loads(self.rfile.read(size))["saved"]
                    if not isinstance(ids, list) or len(ids) > 10000 or any(
                        not isinstance(i, str) or len(i) != 64 or any(c not in "0123456789abcdef" for c in i) for i in ids):
                        raise ValueError("收藏 ID 无效")
                    skills.preferences(ids)
                    self.send_json(200, {"ok": True})
                except (ValueError, KeyError, TypeError) as error:
                    self.send_json(400, {"error": str(error)})
                return
            if path != "/api/refresh":
                self.send_json(404, {"error": "不存在"})
                return
            started = collector.start()
            skills.wake.set()
            self.send_json(202, {"started": started})

        def log_message(self, format, *args):
            pass

    return Handler


def main():
    parser = argparse.ArgumentParser(description="个人 RSS 阅读器")
    parser.add_argument("--port", type=int, default=None, help="指定端口，默认从 5188 开始寻找")
    args = parser.parse_args()
    feeds = load_feeds(ROOT / "feeds.json")
    config = load_config(ROOT / "config.json")
    collector = Collector(feeds, config, Cache(ROOT / "data" / "reader.sqlite3"))
    if any(f["id"] == SKILLS_FEED["id"] for f in feeds):
        raise SystemExit("feeds.json 中 skills-sh 为保留 ID")
    skills = SkillsSource(collector.cache, ROOT / "skills-config.json")
    ports = [args.port] if args.port is not None else range(5188, 5199)
    server = None
    for port in ports:
        try:
            server = LocalServer(("127.0.0.1", port), make_handler(collector, skills))
            break
        except OSError as error:
            if args.port is not None:
                raise SystemExit(f"无法监听端口 {port}：{error}") from error
    if server is None:
        raise SystemExit("5188–5198 端口均不可用")
    threading.Thread(target=collector.schedule, daemon=True).start()
    threading.Thread(target=skills.schedule, daemon=True).start()
    print(f"RSS 阅读器 http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        collector.stop.set()
        skills.stop.set()
        skills.wake.set()
        server.server_close()


if __name__ == "__main__":
    main()
