"""Local translation cache and on-demand article extraction."""
from hashlib import sha256
from html.parser import HTMLParser
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from reader import web_url

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv-translation/Scripts/python.exe"
MODEL = ROOT / "data/translation/translate-en_zh-1_9/model/model.bin"


def public_url(url, trusted_hosts=()):
    url = web_url(url)
    if not url:
        raise ValueError("无效文章地址")
    host = urlsplit(url)
    addresses = socket.getaddrinfo(host.hostname, host.port or (443 if host.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
    # Some local proxy setups use 198.18/15 synthetic DNS. Permit it only for
    # explicitly configured publisher hostnames, including on redirects.
    host_name = (host.hostname or "").lower().removeprefix("www.")
    synthetic = ipaddress.ip_network("198.18.0.0/15")
    try:
        ipaddress.ip_address(host.hostname)
        trusted = False
    except ValueError:
        trusted = host_name in trusted_hosts
    if not addresses or any(not (ipaddress.ip_address(a[4][0]).is_global or
                                  (trusted and ipaddress.ip_address(a[4][0]) in synthetic)) for a in addresses):
        raise ValueError("文章地址必须为公网地址")
    return url


class PublicRedirect(HTTPRedirectHandler):
    def __init__(self, trusted_hosts):
        super().__init__()
        self.trusted_hosts = trusted_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, public_url(newurl, self.trusted_hosts))


class ArticleParser(HTMLParser):
    blocked = {"script", "style", "nav", "footer", "header", "aside", "form", "svg", "noscript"}
    void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    blocks = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.parts = {"article": [], "main": [], "other": []}
        self.current = None
        self.scope = "other"
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "br" and self.current is not None:
            self.current.append(" ")
        if tag in self.void:
            return
        self.stack.append(tag)
        if tag in self.blocks and self.current is None and not self.blocked.intersection(self.stack):
            self.current = []
            self.depth = len(self.stack)
            self.scope = "article" if "article" in self.stack else "main" if "main" in self.stack else "other"

    def handle_endtag(self, tag):
        if tag not in self.stack:
            return
        index = len(self.stack) - 1 - self.stack[::-1].index(tag)
        if self.current is not None and index < self.depth:
            text = " ".join("".join(self.current).split())
            if text:
                self.parts[self.scope].append(text)
            self.current = None
        del self.stack[index:]

    def handle_data(self, data):
        if self.current is not None and not self.blocked.intersection(self.stack):
            self.current.append(data)


def fetch_article(url, trusted_hosts=()):
    request = Request(public_url(url, trusted_hosts), headers={"User-Agent": "Mozilla/5.0 PersonalRSSReader/1.0"})
    with build_opener(PublicRedirect(trusted_hosts)).open(request, timeout=20) as response:
        if response.headers.get_content_type() not in ("text/html", "application/xhtml+xml"):
            raise ValueError("原文不是 HTML 页面")
        data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            raise ValueError("原文页面超过 2 MiB")
        charset = response.headers.get_content_charset() or "utf-8"
    parser = ArticleParser()
    parser.feed(data.decode(charset, errors="replace"))
    paragraphs = parser.parts["article"] or parser.parts["main"] or parser.parts["other"]
    if not paragraphs:
        raise ValueError("无法提取正文")
    return paragraphs


def title_key(text):
    return "title:v2:" + sha256(text.encode("utf-8")).hexdigest()


class Translation:
    def __init__(self, cache, feeds):
        self.cache, self.feeds = cache, feeds
        self.lock = threading.Lock()
        self.process = None
        self.stop = threading.Event()
        self.error = None
        with cache.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS translations (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS article_bodies (id TEXT PRIMARY KEY, paragraphs TEXT NOT NULL, excerpt INTEGER NOT NULL);
            """)

    @property
    def ready(self):
        return PYTHON.exists() and MODEL.exists()

    def translate(self, texts):
        if not self.ready:
            raise RuntimeError("请先运行 setup-translation.ps1")
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
                with (ROOT / "data/translation/worker.log").open("a", encoding="utf-8") as log:
                    self.process = subprocess.Popen([str(PYTHON), "-u", str(ROOT / "translation_worker.py")],
                                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                                    text=True, encoding="utf-8", env=env)
            self.process.stdin.write(json.dumps({"texts": texts}, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("翻译进程退出，请查看 data/translation/worker.log")
            result = json.loads(line)
            if "error" in result:
                raise RuntimeError(result["error"])
            return result["texts"]

    def get(self, key):
        with self.cache.connect() as db:
            row = db.execute("SELECT value FROM translations WHERE key=?", (key,)).fetchone()
            return row[0] if row else None

    def put(self, key, value):
        with self.cache.connect() as db:
            db.execute("INSERT OR REPLACE INTO translations VALUES (?, ?)", (key, value))

    def titles(self):
        while not self.stop.is_set():
            try:
                if self.ready:
                    ids = [f["id"] for f in self.feeds if f.get("enabled", True) and f.get("language", "en").lower() == "en"]
                    articles = self.cache.articles(ids)
                    with self.cache.connect() as db:
                        done = {r[0] for r in db.execute("SELECT key FROM translations WHERE key LIKE 'title:%'")}
                    pending = list({title_key(a["title"]): a["title"] for a in articles
                                    if title_key(a["title"]) not in done}.items())[:16]
                    if pending:
                        results = self.translate([text for _, text in pending])
                        for (key, _), value in zip(pending, results):
                            self.put(key, value)
                        self.error = None
                        continue
            except Exception as error:
                self.error = str(error)
            self.stop.wait(10)

    def decorate(self, articles):
        with self.cache.connect() as db:
            translations = dict(db.execute("SELECT key, value FROM translations WHERE key LIKE 'title:%'"))
        for article in articles:
            article["title_zh"] = translations.get(title_key(article["title"]))
        return articles

    def body(self, article, translate=False):
        with self.cache.connect() as db:
            row = db.execute("SELECT paragraphs, excerpt FROM article_bodies WHERE id=?", (article["id"],)).fetchone()
        if row and not row[1]:
            paragraphs, excerpt = json.loads(row[0]), bool(row[1])
        else:
            try:
                feed = next(f for f in self.feeds if f["id"] == article["feed_id"])
                hosts = {(urlsplit(feed.get(key, "")).hostname or "").lower().removeprefix("www.")
                         for key in ("url", "website")}
                paragraphs = fetch_article(article["link"], hosts)
                excerpt = False
            except Exception:
                paragraphs = [article["summary"]] if article["summary"] else []
                excerpt = True
            # Bound inference time and preserve an explicit indication of truncation.
            selected, size = [], 0
            for paragraph in paragraphs:
                if size + len(paragraph) > 30000:
                    excerpt = True
                    break
                selected.append(paragraph)
                size += len(paragraph)
            paragraphs = selected
            with self.cache.connect() as db:
                db.execute("INSERT OR REPLACE INTO article_bodies VALUES (?, ?, ?)",
                           (article["id"], json.dumps(paragraphs, ensure_ascii=False), int(excerpt)))
        if translate:
            content_hash = sha256(json.dumps(paragraphs, ensure_ascii=False).encode("utf-8")).hexdigest()
            key = "body:v2:" + article["id"] + ":" + content_hash
            cached = self.get(key)
            if cached is None:
                cached = json.dumps(self.translate(paragraphs), ensure_ascii=False)
                self.put(key, cached)
            return {"paragraphs": json.loads(cached), "excerpt": excerpt}
        return {"paragraphs": paragraphs, "excerpt": excerpt}
