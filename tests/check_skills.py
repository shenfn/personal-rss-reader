"""Offline checks for leaderboard parsing, selection and daily cache."""
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reader import Cache
from skills_source import SkillsSource, ZONE, PublicPage, has_github_repository, public_rows, select_rows, skill_id

html = '<a href="/owner/repo/agent">1 agent owner/repo 2.5K</a>'
rows = public_rows(html, "trending")
assert rows[0]["rank"] == 1 and rows[0]["installs"] == "2.5K"
page = PublicPage()
page.feed('<a href="https://github.com/owner/repo">repo</a><a href="https://github.com/other/repo">other</a>')
assert has_github_repository(page, "owner/repo")
assert not has_github_repository(page, "owner/other")
categories = [{"name": "Agent", "quota": 2, "keywords": ["agent"]},
              {"name": "随机探索", "quota": 1, "keywords": []}]
for i in range(5):
    rows.append({**rows[0], "slug": "agent-" + str(i), "name": "agent-" + str(i)})
excluded = {skill_id("owner/repo", "agent")}
chosen = select_rows(rows, categories, excluded, "2026-01-01")
assert len(chosen) == 2 and all(x["id"] not in excluded for x in chosen)
assert len({x["id"] for x in chosen}) == len(chosen)
assert chosen == select_rows(rows, categories, excluded, "2026-01-01")
with tempfile.TemporaryDirectory() as temp:
    cache = Cache(Path(temp) / "test.sqlite3")
    source = SkillsSource(cache, ROOT / "skills-config.json")
    source.preferences(list(excluded))
    today = datetime.now(ZONE).date().isoformat()
    with cache.connect() as db:
        db.execute("INSERT INTO skills_days VALUES (?,?)", (today, json.dumps([])))
    source.run_once()  # Existing day must not fetch or regenerate.
    assert source.history() == [(today, [])]
print("通过：榜单解析、去重、收藏排除、仓库上限、确定性排序、同日缓存")
