"""Local RSS/Atom collection and persistent cache. Standard library only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
import json
import re
import sqlite3
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
MAX_BYTES = 5 * 1024 * 1024


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def web_url(value):
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            return ""
        _ = parts.port
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))
    except ValueError:
        return ""


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("p", "br", "div", "li"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        if tag in ("p", "div", "li"):
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain(value):
    parser = PlainText()
    parser.feed(value or "")
    parser.close()
    return " ".join("".join(parser.parts).split())


def element_text(element):
    return "".join(element.itertext()).strip() if element is not None else ""


def first_text(element, *tags):
    for tag in tags:
        value = element_text(element.find(tag))
        if value:
            return value
    return ""


def normalize_date(value):
    if not value:
        return ""
    try:
        date = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        try:
            date = parsedate_to_datetime(value.strip())
        except (ValueError, TypeError, OverflowError):
            return ""
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return date.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_feed(data, base_url):
    # Reject declarations before parsing to prevent entity expansion.
    if re.search(br"<!\s*(DOCTYPE|ENTITY)\b", data.replace(b"\x00", b""), re.I):
        raise ValueError("不支持包含 DTD 或实体声明的 XML")
    root = ET.fromstring(data)
    if root.tag == ATOM + "feed":
        entries = root.findall(ATOM + "entry")
        atom = True
    elif root.tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise ValueError("RSS 缺少 channel")
        entries = channel.findall("item")
        atom = False
    else:
        raise ValueError("仅支持 RSS 2.0 和 Atom")
    result = []
    for entry in entries:
        if atom:
            link = next((el.get("href", "") for el in entry.findall(ATOM + "link")
                         if el.get("rel", "alternate") == "alternate" and el.get("href")), "")
            title = first_text(entry, ATOM + "title")
            summary = first_text(entry, ATOM + "summary", ATOM + "content")
            date = first_text(entry, ATOM + "published", ATOM + "updated")
            author = (element_text(entry.find(ATOM + "author/" + ATOM + "name"))
                      or element_text(root.find(ATOM + "author/" + ATOM + "name")))
        else:
            link = first_text(entry, "link")
            title = first_text(entry, "title")
            summary = first_text(entry, "description", CONTENT + "encoded")
            date = first_text(entry, "pubDate", DC + "date")
            author = first_text(entry, "author", DC + "creator")
        link = web_url(urljoin(base_url, link)) if link else ""
        title = plain(title)
        if not link or not title:
            continue
        result.append({
            "id": sha256(link.encode("utf-8")).hexdigest(),
            "link": link, "title": title[:1000], "summary": plain(summary)[:1200],
            "author": plain(author)[:300], "date": normalize_date(date),
        })
    return result


def load_feeds(path):
    feeds = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(feeds, list):
        raise ValueError("feeds.json 必须是数组")
    ids = set()
    for feed in feeds:
        if not isinstance(feed, dict):
            raise ValueError("订阅源必须是对象")
        for key in ("id", "name", "category", "url"):
            if not isinstance(feed.get(key), str) or not feed[key].strip():
                raise ValueError(f"订阅源缺少有效的 {key}")
        if feed["id"] in ids or not web_url(feed["url"]):
            raise ValueError(f"订阅源 ID 重复或 URL 无效：{feed['id']}")
        if not isinstance(feed.get("enabled", True), bool):
            raise ValueError(f"enabled 必须为布尔值：{feed['id']}")
        ids.add(feed["id"])
    return feeds


class Cache:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS articles (
                    id TEXT PRIMARY KEY, feed_id TEXT NOT NULL, link TEXT NOT NULL,
                    title TEXT NOT NULL, summary TEXT NOT NULL, author TEXT NOT NULL,
                    date TEXT NOT NULL, first_seen TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS articles_date ON articles(date DESC);
                CREATE TABLE IF NOT EXISTS feed_state (
                    id TEXT PRIMARY KEY, url TEXT NOT NULL, last_attempt TEXT,
                    last_success TEXT, error TEXT, etag TEXT, modified TEXT
                );
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def states(self):
        with self.connect() as db:
            return {row["id"]: dict(row) for row in db.execute("SELECT * FROM feed_state")}

    def last_cycle(self):
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key='last_cycle'").fetchone()
            return float(row[0]) if row else 0

    def finish_cycle(self):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('last_cycle', ?)", (str(time.time()),))

    def save_result(self, feed, articles, error=None, etag=None, modified=None):
        stamp = now()
        with self.connect() as db:
            previous = db.execute("SELECT * FROM feed_state WHERE id=?", (feed["id"],)).fetchone()
            same = previous is not None and previous["url"] == feed["url"]
            success = previous["last_success"] if same else None
            old_etag = previous["etag"] if same else None
            old_modified = previous["modified"] if same else None
            if error is None:
                success = stamp
                # None denotes 304, which retains the existing validators.
                if articles is not None:
                    old_etag, old_modified = etag, modified
                    for article in articles:
                        db.execute("""
                            INSERT INTO articles VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(id) DO UPDATE SET
                              title=excluded.title, summary=excluded.summary,
                              author=excluded.author, date=CASE WHEN excluded.date != ''
                              THEN excluded.date ELSE articles.date END
                            WHERE articles.feed_id=excluded.feed_id
                        """, (article["id"], feed["id"], article["link"], article["title"],
                              article["summary"], article["author"], article["date"], stamp))
            db.execute("INSERT OR REPLACE INTO feed_state VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (feed["id"], feed["url"], stamp, success, error, old_etag, old_modified))

    def articles(self, feed_ids):
        if not feed_ids:
            return []
        with self.connect() as db:
            marks = ",".join("?" for _ in feed_ids)
            rows = db.execute(f"""SELECT * FROM articles WHERE feed_id IN ({marks})
                               ORDER BY date DESC, first_seen DESC, id""", tuple(feed_ids))
            return [dict(row) for row in rows]


def fetch_feed(feed, state, timeout):
    headers = {"User-Agent": "PersonalRSSReader/1.0", "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml"}
    if state and state["url"] == feed["url"]:
        if state["etag"]:
            headers["If-None-Match"] = state["etag"]
        if state["modified"]:
            headers["If-Modified-Since"] = state["modified"]
    try:
        with urlopen(Request(feed["url"], headers=headers), timeout=timeout) as response:
            final_url = response.geturl()
            if not web_url(final_url):
                raise ValueError("重定向地址不是 HTTP(S)")
            data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("订阅内容超过 5 MiB")
            return parse_feed(data, final_url), response.headers.get("ETag"), response.headers.get("Last-Modified")
    except HTTPError as error:
        if error.code == 304:
            return None, None, None
        raise


class Collector:
    def __init__(self, feeds, config, cache):
        self.feeds = feeds
        self.config = config
        self.cache = cache
        self.lock = threading.Lock()
        self.stop = threading.Event()

    def start(self):
        if not self.lock.acquire(blocking=False):
            return False
        threading.Thread(target=self._cycle, daemon=True).start()
        return True

    def _cycle(self):
        try:
            states = self.cache.states()

            def collect(feed):
                for attempt in range(self.config["retries"] + 1):
                    try:
                        articles, etag, modified = fetch_feed(feed, states.get(feed["id"]), self.config["timeout_seconds"])
                        self.cache.save_result(feed, articles, etag=etag, modified=modified)
                        return
                    except Exception as error:
                        if attempt < self.config["retries"]:
                            if self.stop.wait(min(2 ** attempt, 4)):
                                return
                        else:
                            self.cache.save_result(feed, None, error=f"{type(error).__name__}: {error}"[:500])

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(collect, (f for f in self.feeds if f.get("enabled", True))))
            self.cache.finish_cycle()
        finally:
            self.lock.release()

    def schedule(self):
        interval = self.config["refresh_hours"] * 3600
        while not self.stop.is_set():
            states = self.cache.states()
            changed = any(f.get("enabled", True) and
                          (f["id"] not in states or states[f["id"]]["url"] != f["url"]) for f in self.feeds)
            if changed or time.time() - self.cache.last_cycle() >= interval:
                self.start()
            self.stop.wait(30)
