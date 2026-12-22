"""Public skills.sh leaderboard adapter. No skill installation or model calls."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import random
import re
import threading
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

BASE = "https://www.skills.sh"
ZONE = timezone(timedelta(hours=8))
FEED = {"id": "skills-sh", "name": "skills.sh", "category": "Skills 每日发现",
        "url": BASE + "/trending", "website": BASE, "language": "en", "enabled": True}
SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")


def get_url(url, token=None):
    headers = {"User-Agent": "PersonalRSSReader/1.0", "Accept": "application/json" if token else "text/html"}
    if token:
        headers["Authorization"] = "Bearer " + token
    class NoTokenRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            raise ValueError("带凭证的请求不跟随重定向")
    request = Request(url, headers=headers)
    response = build_opener(NoTokenRedirect()).open(request, timeout=25) if token else urlopen(request, timeout=25)
    with response:
        data = response.read(5 * 1024 * 1024 + 1)
        if len(data) > 5 * 1024 * 1024:
            raise ValueError("skills.sh 响应过大")
        return data.decode("utf-8")


class PublicPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self.description = ""
        self.href = None
        self.text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.href, self.text = attrs.get("href", ""), []
        if tag == "meta" and attrs.get("name") == "description":
            self.description = attrs.get("content", "")

    def handle_data(self, data):
        if self.href is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            self.anchors.append((self.href, " ".join(" ".join(self.text).split())))
            self.href = None


def public_audits(html, skill_url):
    page = PublicPage()
    page.feed(html)
    prefix = urlsplit(skill_url).path + "/security/"
    result = []
    for href, label in page.anchors:
        if href.startswith(prefix) and SEGMENT.fullmatch(href[len(prefix):]):
            match = re.fullmatch(r"(.+?)\s+(Pass|Warn|Fail)", label, re.I)
            if match:
                result.append({"provider": match.group(1), "status": match.group(2)})
    return result


def has_github_repository(page, source):
    expected = "https://github.com/" + source.lower()
    return any(href.rstrip("/").lower() == expected for href, _ in page.anchors)


def skill_id(source, slug):
    return sha256(("skills.sh:" + source.lower() + "/" + slug.lower()).encode()).hexdigest()


def public_rows(html, view):
    page = PublicPage()
    page.feed(html)
    rows = []
    for href, label in page.anchors:
        parts = href.strip("/").split("/")
        if not href.startswith("/") or len(parts) != 3 or not all(SEGMENT.fullmatch(p) for p in parts):
            continue
        owner, repo, slug = parts
        source = owner + "/" + repo
        match = re.match(r"^(\d+)\s+(.+?)\s+" + re.escape(source) + r"\s+([\d.,]+[KMB]?)\b", label, re.I)
        if not match:
            continue
        rank, name, installs = match.groups()
        rows.append({"source": source, "slug": slug, "name": name, "installs": installs,
                     "view": view, "rank": int(rank), "url": BASE + "/" + "/".join(parts)})
    return rows


def topic_rows(html):
    page = PublicPage()
    page.feed(html)
    result = {}
    for href, label in page.anchors:
        parts = href.strip("/").split("/")
        if not href.startswith("/") or len(parts) != 3 or not all(SEGMENT.fullmatch(p) for p in parts):
            continue
        owner, repo, slug = parts
        prefix = re.escape(slug) + r"\s+" + re.escape(owner) + r"\s*/\s*" + re.escape(repo) + r"\s*"
        match = re.match(prefix, label, re.I)
        if match:
            result[skill_id(owner + "/" + repo, slug)] = label[match.end():][:1200]
    return result


def api_rows(view, token):
    payload = json.loads(get_url(BASE + "/api/v1/skills?" + urlencode({"view": view, "per_page": 100}), token))
    rows = []
    for index, item in enumerate(payload["data"], 1):
        source, slug = item.get("source", ""), item.get("slug", "")
        if len(source.split("/")) != 2 or not all(SEGMENT.fullmatch(p) for p in [*source.split("/"), slug]):
            continue
        rows.append({"source": source, "slug": slug, "name": item.get("name") or slug,
                     "installs": item.get("installs"), "view": view, "rank": index,
                     "url": BASE + "/" + source + "/" + slug})
    return rows


def api_search(query, token):
    payload = json.loads(get_url(BASE + "/api/v1/skills/search?" + urlencode({"q": query, "limit": 50}), token))
    return {item["id"].lower() for item in payload.get("data", []) if isinstance(item.get("id"), str)}


def select_rows(rows, categories, excluded, day):
    unique = {}
    for row in rows:
        key = skill_id(row["source"], row["slug"])
        if key in excluded:
            continue
        if key not in unique:
            unique[key] = {**row, "id": key, "boards": []}
        unique[key]["boards"].append({"view": row["view"], "rank": row["rank"]})
    pool = sorted(unique.values(), key=lambda r: (min(b["rank"] for b in r["boards"]), r["source"], r["slug"]))
    selected, used, counts = [], set(), defaultdict(int)

    def add(row, category):
        source = row["source"].lower()
        if row["id"] in used or counts[source] >= 2:
            return False
        selected.append({**row, "category": category})
        used.add(row["id"])
        counts[source] += 1
        return True

    def matches(row, category):
        if category["name"] in row.get("search_categories", []):
            return True
        text = (row["slug"] + " " + row["name"] + " " + row.get("description", "")).lower()
        return any(k.lower() in text for k in category["keywords"])

    for category in categories:
        if not category["keywords"]:
            continue
        added = 0
        for row in pool:
            if added >= category["quota"]:
                break
            if matches(row, category) and add(row, category["name"]):
                added += 1
    random_category = next((c for c in categories if not c["keywords"]), None)
    if random_category:
        shuffled = pool[:]
        random.Random(day).shuffle(shuffled)
        added = 0
        for row in shuffled:
            if added >= random_category["quota"]:
                break
            if add(row, random_category["name"]):
                added += 1
    target = sum(c["quota"] for c in categories)
    for row in pool:
        if len(selected) >= target:
            break
        if row["id"] in used:
            continue
        category = next((c["name"] for c in categories if c["keywords"] and matches(row, c)), None)
        if category:
            add(row, category)
    return selected


def describe(row, day):
    description = row.get("description", "")
    audit = []
    verified_repository = False
    try:
        html = get_url(row["url"])
        page = PublicPage()
        page.feed(html)
        verified_repository = has_github_repository(page, row["source"])
        if not description:
            description = page.description
        audit = public_audits(html, row["url"])
    except Exception:
        pass
    command = ""
    if verified_repository:
        command = f'npx skills add {row["source"]} --skill {row["slug"]}'
    boards = " · ".join(f'{b["view"]} #{b["rank"]}' for b in row["boards"])
    token = os.environ.get("SKILLS_VERCEL_OIDC_TOKEN", "")
    if token:
        try:
            payload = json.loads(get_url(BASE + "/api/v1/skills/audit/" + row["source"] + "/" + row["slug"], token))
            audit = [{"provider": a.get("provider"), "status": a.get("status")} for a in payload.get("audits", [])] or audit
        except Exception:
            pass
    return {"id": row["id"], "feed_id": FEED["id"], "link": row["url"], "title": row["name"],
            "summary": description, "author": "", "date": day + "T08:00:00+08:00",
            "skill": {"category": row["category"], "display_title": row["category"] + " · " + row["name"],
                      "source": row["source"], "boards": boards,
                      "installs": row["installs"], "command": command, "day": day, "audit": audit}}


class SkillsSource:
    def __init__(self, cache, config_path):
        self.cache = cache
        self.config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.error = None
        self.next_attempt = 0
        with cache.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS skills_days (day TEXT PRIMARY KEY, articles TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS skills_favorites (id TEXT PRIMARY KEY);
            """)

    def preferences(self, ids):
        with self.cache.connect() as db:
            db.execute("DELETE FROM skills_favorites")
            db.executemany("INSERT OR IGNORE INTO skills_favorites VALUES (?)", ((i,) for i in ids))
        self.wake.set()

    def history(self):
        with self.cache.connect() as db:
            return [(r["day"], json.loads(r["articles"])) for r in db.execute("SELECT * FROM skills_days ORDER BY day DESC")]

    def status(self):
        history = self.history()
        return {"day": history[0][0] if history else None, "error": self.error}

    def articles(self):
        seen, result = set(), []
        for _, articles in self.history():
            for article in articles:
                if article["id"] not in seen:
                    title = self.config.get("chinese_titles", {}).get(article["title"].lower())
                    if title:
                        article["skill"]["display_title"] = title
                    result.append(article)
                    seen.add(article["id"])
        return result

    def run_once(self):
        if not self.config.get("enabled", True):
            return
        current = datetime.now(ZONE)
        if current.hour < 8:
            return
        day = current.date().isoformat()
        with self.cache.connect() as db:
            if db.execute("SELECT 1 FROM skills_days WHERE day=?", (day,)).fetchone():
                return
            excluded = {r[0] for r in db.execute("SELECT id FROM skills_favorites")}
        for previous, articles in self.history():
            if (current.date() - datetime.fromisoformat(previous).date()).days <= 30:
                excluded.update(a["id"] for a in articles)
        token = os.environ.get("SKILLS_VERCEL_OIDC_TOKEN", "")
        rows, errors = [], []
        for view in ("trending", "hot"):
            try:
                batch = api_rows(view, token) if token else public_rows(get_url(BASE + "/" + view), view)
                if not batch:
                    raise ValueError("未解析到榜单条目")
                rows.extend(batch)
            except Exception as error:
                errors.append(f"{view}: {type(error).__name__}: {error}")
        if not rows:
            raise RuntimeError("；".join(errors))
        # Topic descriptions enrich ranked candidates only. Topic membership is not a ranking.
        from concurrent.futures import ThreadPoolExecutor
        def load_topic(topic):
            if not SEGMENT.fullmatch(topic):
                return {}
            try:
                return topic_rows(get_url(BASE + "/topic/" + topic))
            except Exception:
                return {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            descriptions = {}
            for result in pool.map(load_topic, self.config.get("topics", [])):
                descriptions.update(result)
        for row in rows:
            row["description"] = descriptions.get(skill_id(row["source"], row["slug"]), "")
        if token:
            # Search can classify a ranked candidate; it never grants a board rank.
            for category in self.config["categories"]:
                if not category["keywords"]:
                    continue
                try:
                    matches = api_search(category["keywords"][0], token)
                    for row in rows:
                        if (row["source"] + "/" + row["slug"]).lower() in matches:
                            row.setdefault("search_categories", []).append(category["name"])
                except Exception as error:
                    errors.append(f"search {category['name']}: {type(error).__name__}")
        selected = select_rows(rows, self.config["categories"], excluded, day)
        if not selected:
            raise RuntimeError("没有符合去重条件的候选")
        with ThreadPoolExecutor(max_workers=4) as pool:
            articles = list(pool.map(lambda r: describe(r, day), selected))
        with self.cache.connect() as db:
            db.execute("INSERT OR IGNORE INTO skills_days VALUES (?,?)", (day, json.dumps(articles, ensure_ascii=False)))
        self.error = "；".join(errors) if errors else None

    def schedule(self):
        while not self.stop.is_set():
            if time.monotonic() >= self.next_attempt:
                try:
                    self.run_once()
                except Exception as error:
                    self.error = str(error)
                    self.next_attempt = time.monotonic() + 1800
            self.wake.wait(30)
            self.wake.clear()
