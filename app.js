"use strict";

const $ = (selector) => document.querySelector(selector);
const state = { articles: [], feeds: [], view: "all", filter: "all", source: "", query: "", limit: 40, running: false, cycle: null };
let saved = new Set(), read = new Set(), toastTimer, pollTimer;
try {
  const stored = JSON.parse(localStorage.getItem("yueyuan-reader-state") || "{}");
  saved = new Set(Array.isArray(stored.saved) ? stored.saved : []);
  read = new Set(Array.isArray(stored.read) ? stored.read : []);
} catch { /* Storage may be unavailable or contain invalid JSON. */ }

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#" + name);
  svg.append(use);
  return svg;
}

function toast(message) {
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("#toast").hidden = true; }, 2600);
}

function persist() {
  try {
    localStorage.setItem("yueyuan-reader-state", JSON.stringify({ saved: [...saved], read: [...read] }));
    syncSkillFavorites();
  } catch {
    toast("浏览器存储不可用，阅读状态无法持久保存");
  }
}

let favoriteSync = Promise.resolve();
function syncSkillFavorites() {
  const body = JSON.stringify({ saved: [...saved] });
  favoriteSync = favoriteSync.catch(() => {}).then(() => fetch("/api/skills/preferences", {
    method: "POST", headers: { "Content-Type": "application/json", "X-Reader-Request": "1" }, body
  })).then(response => { if (!response.ok) throw new Error("收藏同步失败"); });
  favoriteSync.catch(() => {});
}

function dateLabel(value, withTime = false) {
  if (!value) return "时间未知";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "时间未知";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit",
    ...(withTime ? { hour: "2-digit", minute: "2-digit", hour12: false } : {})
  }).format(date);
}

function renderNavigation() {
  const categories = [...new Set(state.feeds.filter(f => f.enabled !== false).map(f => f.category))];
  const container = $("#categories");
  container.replaceChildren();
  for (const category of categories) {
    const button = element("button", "nav-item category-item");
    button.dataset.category = category;
    button.append(element("span", "category-dot"), document.createTextNode(category));
    container.append(button);
  }
  updateNavigation();
  renderSources();
}

function updateNavigation() {
  document.querySelectorAll("[data-view], [data-category]").forEach(button => {
    const active = (button.dataset.view || button.dataset.category) === state.view;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  const title = state.view === "all" ? "全部文章" : state.view === "saved" ? "我的收藏" : state.view === "history" ? "阅读记录" : state.view;
  $("#page-title").textContent = title;
  $("#crumb").textContent = title;
  $("#page-description").textContent = state.view === "saved" ? "保存在此浏览器中的文章。" : state.view === "history" ? "此浏览器中标记为已读的文章。" :
    state.view === "all" ? "按发布时间浏览各订阅源的最新文章。" : "浏览此频道的最新文章。";
}

function renderSources() {
  const select = $("#source");
  const feeds = state.feeds.filter(f => (f.enabled !== false || state.view === "saved" || state.view === "history") &&
    (["all", "saved", "history"].includes(state.view) || f.category === state.view));
  select.replaceChildren(new Option("全部来源", ""));
  for (const feed of feeds) select.add(new Option(feed.name, feed.id));
  if (!feeds.some(f => f.id === state.source)) state.source = "";
  select.value = state.source;
}

function action(name, label, pressed, handler) {
  const button = element("button", "article-action");
  button.type = "button";
  button.append(icon(name), document.createTextNode(label));
  if (pressed !== null) button.setAttribute("aria-pressed", String(pressed));
  button.addEventListener("click", handler);
  return button;
}

function renderArticles() {
  const feeds = new Map(state.feeds.map(f => [f.id, f]));
  const query = state.query.trim().toLocaleLowerCase();
  const articles = state.articles.filter(a => {
    const feed = feeds.get(a.feed_id);
    return feed && (state.view === "saved" ? saved.has(a.id) : state.view === "history" ? read.has(a.id) :
      (!a.skill || a.skill.day === state.skillsDay) &&
      feed.enabled !== false && (state.view === "all" || feed.category === state.view)) &&
      (!state.source || a.feed_id === state.source) &&
      (state.filter === "all" || (state.filter === "read" ? read.has(a.id) : !read.has(a.id))) &&
      (!query || a.title.toLocaleLowerCase().includes(query));
  });
  const container = $("#articles");
  const fragment = document.createDocumentFragment();
  for (const article of articles.slice(0, state.limit)) {
    const row = element("article", "article" + (read.has(article.id) ? " is-read" : ""));
    const meta = element("div", "article-meta");
    meta.append(element("span", "source-name", feeds.get(article.feed_id).name));
    if (article.author) meta.append(element("span", "meta-separator", "·"), element("span", "", article.author));
    const time = element("time", "", (article.skill ? "推荐于 " : "") + dateLabel(article.date, !article.skill));
    if (article.date) time.dateTime = article.date;
    meta.append(time);
    const heading = element("h2");
    const link = element("a", "", article.skill?.display_title || article.title);
    // The server admits only HTTP(S) links. Check again before creating a navigable link.
    try {
      const url = new URL(article.link);
      if (url.protocol === "http:" || url.protocol === "https:") link.href = url.href;
    } catch { /* Leave invalid URLs unlinked. */ }
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.addEventListener("click", () => { if (!read.has(article.id)) { read.add(article.id); persist(); row.classList.add("is-read"); } });
    heading.append(link);
    row.append(meta, heading);
    if (article.skill) {
      row.append(element("p", "original-title", article.title));
      const info = article.skill;
      const details = [info.category, "仓库 " + info.source, info.boards];
      if (info.installs != null) details.push((typeof info.installs === "number" ? "累计去重安装量 " : "榜单显示安装量 ") + info.installs);
      row.append(element("p", "skill-details", details.join(" · ")));
      if (info.audit?.length) row.append(element("p", "skill-details",
        info.audit.map(a => a.provider + ": " + a.status).join(" · ")));
    }
    if (article.summary) row.append(element("p", "summary", article.summary));
    const actions = element("div", "article-actions");
    const bookmark = action("bookmark", saved.has(article.id) ? "已收藏" : "收藏", saved.has(article.id), () => {
      if (saved.has(article.id)) saved.delete(article.id); else saved.add(article.id);
      persist(); renderArticles();
      toast(saved.has(article.id) ? "已收藏" : "已取消收藏");
    });
    bookmark.classList.add("saved");
    const readButton = action("check", read.has(article.id) ? "标为未读" : "标为已读", read.has(article.id), () => {
      if (read.has(article.id)) read.delete(article.id); else read.add(article.id);
      persist(); renderArticles();
    });
    actions.append(bookmark, readButton, action("spark", "AI解读", null, () => copyPrompt(article)));
    if (article.skill?.command) actions.append(action("external", "复制安装命令", null, () => copyCommand(article.skill.command)));
    if (article.skill) {
      const translate = element("a", "article-action", "原站翻译 ↗");
      translate.href = article.link;
      translate.target = "_blank";
      translate.rel = "noopener noreferrer";
      translate.addEventListener("click", () => { read.add(article.id); persist(); });
      actions.append(translate);
    }
    row.append(actions);
    fragment.append(row);
  }
  if (!articles.length) {
    fragment.append(element("p", "empty", state.running && !state.articles.length ? "正在采集订阅源，请稍候…" :
      state.articles.length ? "没有符合筛选条件的文章。" : "暂无缓存文章，请刷新订阅源或查看订阅状态。"));
  }
  container.replaceChildren(fragment);
  $("#more").hidden = articles.length <= state.limit;
}

async function copyCommand(command) {
  try {
    await navigator.clipboard.writeText(command);
    toast("安装命令已复制");
  } catch {
    window.prompt("请复制安装命令", command);
  }
}

async function copyPrompt(article) {
  const prompt = "请解读以下文章。请先阅读原文，概括核心观点、关键论据和实际启发，指出可能的局限。若无法访问原文，请告知我并请我提供正文。\n\n标题：" + article.title + "\n链接：" + article.link;
  try {
    await navigator.clipboard.writeText(prompt);
    toast("解读 Prompt 已复制");
  } catch {
    const field = element("textarea", "sr-only");
    field.value = prompt;
    document.body.append(field);
    field.select();
    const copied = document.execCommand("copy");
    field.remove();
    if (copied) toast("解读 Prompt 已复制");
    else { window.prompt("请复制解读 Prompt", prompt); }
  }
}

async function getJSON(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error("HTTP " + response.status);
  return response.json();
}

function renderStatus() {
  const enabled = state.feeds.filter(f => f.enabled !== false);
  const failures = enabled.filter(f => f.state && f.state.error).length;
  $("#status-summary").textContent = (state.running ? "正在采集" : "采集状态") +
    " · 每 " + state.hours + " 小时刷新" + (failures ? " · " + failures + " 个源失败" : "") +
    (state.cycle ? " · 上次完成 " + dateLabel(state.cycle, true) : "");
  const list = $("#status-list");
  list.replaceChildren();
  for (const feed of state.feeds) {
    const row = element("div", "status-row");
    row.append(element("strong", "", feed.name + " · " + feed.category));
    const s = feed.state;
    const status = feed.enabled === false ? "已停用" : !s ? "尚未采集" : s.error ? "采集失败" : !s.last_success ? "尚未生成" : "采集成功";
    row.append(element("div", "status-detail" + (s && s.error && feed.enabled !== false ? " status-error" : ""),
      status + (s && s.last_success ? " · 上次成功 " + dateLabel(s.last_success, true) : "")));
    if (s && s.error && feed.enabled !== false) row.append(element("div", "status-detail status-error", s.error));
    list.append(row);
  }
  $("#refresh").disabled = state.running;
  $("#refresh span").textContent = state.running ? "采集中" : "刷新";
}

async function sync() {
  clearTimeout(pollTimer);
  try {
    const status = await getJSON("/api/status");
    const changed = state.cycle !== status.last_cycle || (state.running && !status.running) ||
      state.skillsDay !== status.skills?.day;
    const first = !state.feeds.length;
    state.feeds = status.feeds;
    state.running = status.running;
    state.cycle = status.last_cycle;
    state.skillsDay = status.skills?.day;
    state.hours = status.refresh_hours;
    if (first) renderNavigation();
    renderStatus();
    if (first || changed) {
      state.articles = await getJSON("/api/articles");
      renderArticles();
    }
    $("#notice").hidden = true;
  } catch {
    $("#notice").textContent = "无法连接本地服务，将自动重试。";
    $("#notice").hidden = false;
  }
  pollTimer = setTimeout(sync, state.running ? 2000 : 30000);
}

document.querySelector("nav").addEventListener("click", event => {
  const button = event.target.closest("[data-view], [data-category]");
  if (!button) return;
  state.view = button.dataset.view || button.dataset.category;
  state.source = ""; state.limit = 40;
  updateNavigation(); renderSources(); renderArticles();
});
document.querySelectorAll("[data-filter]").forEach(button => button.addEventListener("click", () => {
  state.filter = button.dataset.filter; state.limit = 40;
  document.querySelectorAll("[data-filter]").forEach(b => {
    b.classList.toggle("selected", b === button);
    b.setAttribute("aria-pressed", String(b === button));
  });
  renderArticles();
}));
$("#source").addEventListener("change", event => { state.source = event.target.value; state.limit = 40; renderArticles(); });
$("#search").addEventListener("input", event => { state.query = event.target.value; state.limit = 40; renderArticles(); });
$("#more").addEventListener("click", () => { state.limit += 40; renderArticles(); });
$("#status-button").addEventListener("click", () => { renderStatus(); $("#status-dialog").showModal(); });
$("#close-status").addEventListener("click", () => $("#status-dialog").close());
$("#refresh").addEventListener("click", async () => {
  try {
    const result = await getJSON("/api/refresh", { method: "POST", headers: { "X-Reader-Request": "1" } });
    state.running = true; renderStatus();
    toast(result.started ? "已开始采集" : "采集正在进行");
    clearTimeout(pollTimer); pollTimer = setTimeout(sync, 700);
  } catch { toast("刷新失败，请检查本地服务"); }
});
syncSkillFavorites();
sync();
