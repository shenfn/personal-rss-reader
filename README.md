# 阅源 · Personal RSS Reader

> 把分散的订阅收进一个安静的阅读空间，同时发现值得关注的 Skills。

阅源是一款个人本地 RSS 阅读器。它汇集 RSS、Atom 和 skills.sh 每日推荐，支持收藏、已读、搜索与来源筛选。服务仅监听本机，无需注册或云数据库。

## 功能演示

### 阅读空间

![阅源阅读页面](docs/screenshots/reader.png)

### Skills 每日发现

![Skills 每日发现页面](docs/screenshots/skills.png)

## 主要功能

| 功能 | 说明 |
| --- | --- |
| RSS 阅读 | 按发布时间浏览文章，展示来源、作者和摘要 |
| 筛选与搜索 | 按频道、订阅源、阅读状态筛选，支持标题搜索 |
| 收藏与已读 | 在当前浏览器保存状态，随时查看收藏和阅读记录 |
| 订阅采集 | 支持 RSS 2.0、Atom、并发采集、重试和本地缓存 |
| Skills 每日发现 | 每天北京时间 08:00 从公开榜单筛选推荐，支持分类、去重和历史记录 |
| AI 解读 | 复制文章标题、链接和解读要求，交给自己选择的工具 |
| 原文阅读 | 新标签页打开原站，可使用浏览器自带的翻译功能 |

## 技术架构

~~~text
浏览器  HTML / CSS / JavaScript
    ↕ 本机 HTTP
Python 标准库服务
    ├── RSS / Atom 采集器
    ├── skills.sh 数据源适配器
    └── SQLite 本地缓存
~~~

无需安装前端依赖。默认不调用大模型 API，不自动安装 Skill。

仓库保留旧版离线翻译相关脚本供参考，当前阅读服务不会调用或安装它们。

## 本地运行

### 环境要求

- Python 3.10 或以上版本
- 可访问订阅网站的网络环境

### Windows 启动

在项目目录打开 PowerShell，运行

~~~powershell
.\start.ps1
~~~

终端会显示预览地址。默认从 5188 开始寻找可用端口，也可以指定端口。

~~~powershell
.\start.ps1 --port 5190
~~~

### 其他系统

~~~bash
python3 server.py
~~~

按 Ctrl+C 停止服务。首次启动会采集订阅源，页面优先显示缓存。

## 订阅配置

编辑 `feeds.json`，保存后重启服务。示例

~~~json
[
  {
    "id": "example",
    "name": "Example",
    "category": "软件开发",
    "url": "https://example.com/feed",
    "website": "https://example.com",
    "language": "en",
    "description": "订阅源介绍",
    "enabled": true
  }
]
~~~

| 字段 | 含义 |
| --- | --- |
| id | 唯一且稳定的来源标识 |
| name | 来源名称 |
| category | 频道名称，页面根据配置生成 |
| url | RSS 2.0 或 Atom 地址 |
| website | 网站首页 |
| language | 语言标记 |
| description | 来源介绍 |
| enabled | 是否启用 |

停用来源后，首页会隐藏其文章，历史收藏和已读记录仍可查看。替换为不同来源时请使用新的 ID。

`config.json` 控制刷新间隔、网络超时和重试次数，默认分别为 6 小时、15 秒和 2 次。

## Skills 每日发现

默认通过 HTTPS 读取公开的 [Trending](https://www.skills.sh/trending)、[Hot](https://www.skills.sh/hot) 和 [Topic](https://www.skills.sh/topic) 页面。榜单排名与安装量按页面显示，Topic 仅用于补充分类信息。

- 每天北京时间 08:00 后生成一次，离线后下次启动补采。
- 默认排除最近 30 天推荐过的 Skill 和已收藏项，每个仓库每天最多推荐 2 个。
- 分类不足时从其他分类补位，仍不足则减少数量。同一天刷新保持结果稳定。
- 展示来源、榜单、安装量和可获取的安全审计信息。仅在详情页提供匹配的 GitHub 仓库链接时提供复制安装命令。
- 页面采集失败时保留上一次结果，稍后重试。网页结构变化可能影响解析。

编辑 `skills-config.json` 可调整分类、数量、关键词和主题。中文标题可通过 `chinese_titles` 维护，未配置时显示分类和原名。简介保留来源原文，可在原站使用浏览器翻译。

[官方 API](https://www.skills.sh/docs/api) 需要 Vercel OIDC 令牌。默认无需账号或凭证。已有令牌时可通过环境变量 `SKILLS_VERCEL_OIDC_TOKEN` 启用官方接口，令牌会过期，请勿提交到仓库。

## 项目结构

~~~text
personal-rss-reader/
├── server.py           # 本地 HTTP 服务
├── reader.py           # RSS 采集与缓存
├── skills_source.py    # skills.sh 适配器
├── feeds.json          # RSS 订阅配置
├── skills-config.json  # Skills 分类与关键词
├── config.json         # 采集设置
├── index.html          # 页面入口
├── app.js              # 页面交互
├── style.css           # 页面样式
├── start.ps1           # Windows 启动脚本
├── tests/              # 离线检查
└── docs/screenshots/   # 功能截图
~~~

## 隐私与安全

文章缓存保存在 `data/reader.sqlite3`。收藏和已读状态保存在浏览器本地存储中，切换浏览器或端口会使用另一份状态。运行数据、日志和本地环境已加入忽略列表。

外部摘要以纯文本展示，文章链接限制为 HTTP(S)。采集失败时保留上次成功的数据。备份时请先停止服务，再复制 `data` 目录，并单独备份浏览器站点数据。

## 验证

~~~powershell
py -3 -X utf8 tests/check_reader.py
py -3 -X utf8 tests/check_skills.py
~~~

检查覆盖 RSS/Atom 解析、去重、重试、故障恢复，以及 Skills 榜单解析、分类选择和同日缓存。

## 参考

交互参考 [Favorite Feeds](https://mrigank.in/feed/) 和其[源码仓库](https://github.com/mrigankpawagi/feed)。本项目独立实现。
