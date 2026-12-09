# wellknown-agent 自包含 Agent MVP 计划（放弃 MetaHub）

> 项目：`/opt/sefs/wellknown-agent`
> 编写日期：2026-12-10
> 用户确认的方向：
> 1. **把 well known agent 整合成一个完整、自包含的项目，放弃 MetaHub 依赖**
> 2. 先缩成 **MVP**，跑通后再扩展
> 3. MVP 形态：**新做极简对话 Web**
> 4. 搜索上游：**SearXNG**
> 5. 技术栈：**Go 单二进制**

---

## 1. 目标与 MVP 边界

### 1.1 目标

wellknown-agent 从「前端 + 发现文件的静态壳」升级为**自包含的 Agent 应用**：一个 Go 二进制同时提供对话 Web、Agent API、LLM 调用、范围化搜索、快照与会话存储，不再依赖 MetaHub 的 `/api/*`、会话库与搜索实现。

三层支撑在 MVP 中的落点：

| 层面 | MVP 能力 |
| --- | --- |
| L1 缓存 | 稳定前缀、`prompt_cache_key`、会话粘性头、cache_control（可选）、缓存命中统计 |
| L2 检索 | 站点白名单范围搜索、查询改写、结果后置过滤、网页快照、引用可回溯 |
| L3 会话 | SQLite 会话/消息持久化、刷新/重启后续聊、会话导出 |
| 部署 | 单二进制 + systemd，可部署到任意主机；SearXNG 作为独立依赖 |

### 1.2 MVP 包含

- 极简对话 Web：会话侧栏、模型选择、Web 搜索开关、流式回答、引用卡片、快照查看。
- Agent 工具循环：`web_search`、`web_fetch`（受 scope 约束）、`read_snapshot`。
- 范围化搜索：白名单、`site:` 注入、结果过滤、重定向越界拦截。
- 快照：搜索快照 + 网页正文快照，内容寻址存储，可读取。
- 会话：创建/列表/删除/导出，刷新与重启不丢。
- 缓存：前缀指纹、缓存路由键、命中率指标。
- 发现文件：`/.well-known/agent-card.json`、`llms.txt`、`robots.txt`、`sitemap.xml` 继续提供。

### 1.3 MVP 不包含（明确后置）

- 知识库/RAG、Wiki、多 Agent 协作、MCP、语音/图片、多租户、组织权限。
- 迁移 MetaHub 的完整 Vue SPA（其 API 契约过重，见 §2）。
- 真 KV Cache 的 GPU 显存管理（仍走供应商 Prompt Cache，预留自建 vLLM 接入点）。
- 会话导入、批量迁移、复杂 RBAC。

---

## 2. 现状与迁移影响（已核实）

- 当前 [server.py](file:///opt/sefs/wellknown-agent/server.py) 仅提供 SPA 静态托管与发现文件，无任何 API；[config.json](file:///opt/sefs/wellknown-agent/config.json) 端口 9140。
- 现有 Vue SPA 的对话依赖 MetaHub 的 `/api/v1/agent-chat` 等接口，请求体含大量参数（`agent_id`、`knowledge_base_ids`、`mentioned_items`、`page_context` 等），SSE 事件格式与鉴权/租户头深度绑定，见 [streame.ts](file:///opt/sefs/wellknown-agent/frontend/src/api/chat/streame.ts#L56-L120) 与 [router/index.ts](file:///opt/sefs/wellknown-agent/frontend/src/router/index.ts#L60-L80)。
- 208 Nginx 目前把 `/agent/api/*`、`/agent/files`、`/agent/r/`、`/agent/mcp/` 转发到 MetaHub（206:18080）；放弃 MetaHub 后这些路由必须下线。
- 结论：**不复用旧 SPA 的对话页**。新做一个无构建依赖的极简 Web，由 Go 二进制内嵌提供。旧 `frontend/dist` 保留在磁盘（回滚用），MVP 不再路由。

---

## 3. 目标架构

```
浏览器  ──►  https://ai.boraydata.com/agent/  ──►  208 Nginx  ──►  206:9150 agentd
                                                                   │
                                            ┌──────────────────────┴──────────────────────┐
                                            │ agentd (Go 单二进制)                         │
                                            │                                              │
                                            │  Web UI（内嵌，无构建）                       │
                                            │  /api/chat  SSE                              │
                                            │  /api/sessions /api/snapshots /api/scopes    │
                                            │                                              │
                                            │  agent   工具循环（web_search/web_fetch）     │
                                            │  llm     OpenAI 兼容客户端 + 缓存策略         │
                                            │  search  范围规划 + 过滤 + SearXNG 客户端     │
                                            │  snapshot 内容寻址快照存储                    │
                                            │  store   SQLite（会话/消息/快照/scope）       │
                                            └───────────────┬──────────────────────────────┘
                                                            │
                                       ┌────────────────────┼────────────────────┐
                                       ▼                    ▼                    ▼
                                 上游 LLM API          SearXNG (8888)       data/ 快照文件
```

**模块独立性**：agentd 是单个二进制，但内部按 `llm`、`search`、`snapshot`、`session`、`agent`、`httpapi` 分包；换主机部署只需拷贝二进制 + `config.json` + `data/`。若后续要把「缓存/搜索/会话」拆成独立服务，可直接复用这些包暴露 HTTP，不需改业务逻辑。

---

## 4. 目录与文件级改动

```
wellknown-agent/
├── agentd/                         # 新增：Go 自包含后端
│   ├── go.mod                      # module wellknown-agent/agentd
│   ├── cmd/agentd/main.go          # 启动、配置加载、优雅退出
│   ├── internal/config/config.go   # config.json 解析与校验
│   ├── internal/store/store.go     # SQLite 连接、迁移、事务
│   ├── internal/store/schema.sql   # 建表语句
│   ├── internal/llm/client.go      # OpenAI 兼容 chat（流式/非流式）
│   ├── internal/llm/usage.go       # usage/cache 字段解析
│   ├── internal/cache/policy.go    # 前缀指纹、缓存头、cache_control
│   ├── internal/search/searxng.go  # SearXNG JSON 客户端
│   ├── internal/search/scope.go    # 域名匹配、查询规划、过滤
│   ├── internal/snapshot/store.go  # 快照落盘/读取/GC
│   ├── internal/agent/loop.go      # 工具循环（最多 5 轮）
│   ├── internal/agent/prompt.go    # 稳定 system prompt + 工具 schema
│   ├── internal/agent/tools.go     # web_search / web_fetch / read_snapshot
│   ├── internal/httpapi/server.go  # 路由、鉴权、静态资源
│   ├── internal/httpapi/chat.go    # SSE 对话
│   ├── internal/httpapi/sessions.go
│   ├── internal/httpapi/snapshots.go
│   ├── internal/httpapi/admin.go   # scopes/metrics
│   ├── internal/webui/embed.go     # //go:embed web/*
│   ├── web/index.html              # 极简对话 Web（无构建）
│   ├── web/app.js
│   ├── web/style.css
│   ├── config.example.json
│   ├── systemd/agentd.service
│   ├── deploy/searxng/docker-compose.yml
│   ├── deploy/searxng/settings.yml
│   └── tests/（Go 测试，与包同目录）
├── assets/                         # 继续作为发现文件来源
├── server.py                       # 保留作回滚，MVP 后标记 deprecated
├── frontend/                       # 旧 SPA 保留磁盘，不路由
└── README.md                       # 更新：新入口、配置、部署、回滚
```

**关键实现选择**
- SQLite 驱动：`github.com/mattn/go-sqlite3 v1.14.24`（本机 Go module cache 已有该版本，`gcc 13.3` 可用，CGO 可离线构建）。
- 路由与 SSE：只用标准库 `net/http` + `http.Flusher`，不引入 Web 框架。
- 静态 Web：`//go:embed web` 打进二进制，部署无额外文件。
- 配置：`config.json`（与现有风格一致，避免 YAML 依赖）。

---

## 5. 数据模型（SQLite）

```sql
CREATE TABLE sessions (
  id            TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  model         TEXT NOT NULL,
  scope_id      TEXT NOT NULL DEFAULT '',
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  prefix_fp     TEXT NOT NULL DEFAULT '',
  prefix_changes INTEGER NOT NULL DEFAULT 0,
  pinned        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE messages (
  id           TEXT PRIMARY KEY,
  session_id   TEXT NOT NULL,
  seq          INTEGER NOT NULL,
  role         TEXT NOT NULL,              -- user | assistant | tool | system
  content      TEXT NOT NULL DEFAULT '',
  tool_calls   TEXT,                       -- JSON
  tool_call_id TEXT,
  name         TEXT,
  usage        TEXT,                       -- JSON
  cache_hit    INTEGER NOT NULL DEFAULT 0,
  cache_miss   INTEGER NOT NULL DEFAULT 0,
  created_at   TEXT NOT NULL
);
CREATE INDEX idx_messages_session ON messages(session_id, seq);

CREATE TABLE snapshots (
  id         TEXT PRIMARY KEY,             -- snap_<16hex>
  kind       TEXT NOT NULL,                -- search | page
  scope_id   TEXT NOT NULL DEFAULT '',
  session_id TEXT NOT NULL DEFAULT '',
  url        TEXT,
  final_url  TEXT,
  title      TEXT,
  mime       TEXT,
  status     INTEGER,
  bytes      INTEGER NOT NULL DEFAULT 0,
  sha256     TEXT NOT NULL DEFAULT '',
  path       TEXT NOT NULL,                -- 相对 data/snapshots
  fetched_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE scopes (
  id             TEXT PRIMARY KEY,
  name           TEXT NOT NULL,
  domains        TEXT NOT NULL,            -- JSON array
  mode           TEXT NOT NULL,            -- strict | prefer | open
  allow_subdomains INTEGER NOT NULL DEFAULT 1,
  www_equivalent INTEGER NOT NULL DEFAULT 1,
  max_results    INTEGER NOT NULL DEFAULT 10,
  snapshot_depth INTEGER NOT NULL DEFAULT 3,
  fallback       TEXT NOT NULL DEFAULT 'none',
  enabled        INTEGER NOT NULL DEFAULT 1
);
```

- `messages` 是权威会话记录（MVP 单用户，无 tenant 列）。
- `snapshots` 元数据与正文分离；正文按 sha256 内容寻址，路径 `data/snapshots/<前2位>/<sha256>.<ext>`。
- 逐轮 usage 落在 assistant 消息上，用于缓存命中率与成本展示。

---

## 6. 核心设计

### 6.1 LLM 客户端与缓存层（L1）

**请求构造（顺序即缓存前缀）**
1. 稳定 system prompt：品牌、能力边界、引用规则、工具使用规则；**不写日期、不写用户名**。
2. 稳定工具 schema：字段顺序固定、JSON 键排序、版本号写进 prompt。
3. 会话历史：按 `seq` 升序，最多 `max_history_messages` 条。
4. 当前用户消息：动态时间、页面上下文等只放这里，避免污染前缀。

**缓存动作**
- `prompt_cache_key = session_id`；同时发送 `session_id`、`x-client-request-id`、`x-session-affinity`。
- Anthropic 兼容上游：`cache_control` 注入开关（默认关闭；开启时只打 system、最后一个工具、最后一条消息，且已有标记不重复打）。
- 每个会话记录 `prefix_fp = sha256(canonical(system + tools))`；变化时 `prefix_changes++`，并在 UI 会话信息里展示「缓存前缀已变化」。
- `stream_options.include_usage = true`；解析 `prompt_cache_hit_tokens`/`prompt_cache_miss_tokens`（DeepSeek）、`prompt_tokens_details.cached_tokens`（OpenAI）、`cache_read_input_tokens`（Anthropic）。
- 指标（`/api/metrics`）：`agentd_cache_hit_tokens_total`、`agentd_cache_miss_tokens_total`、`agentd_prefix_changes_total`、`agentd_llm_requests_total`。

**边界**：缓存命中由供应商控制（尽力而为），agentd 只负责「让前缀可命中、让命中可观测」。真显存级 KV Cache 需自建 vLLM；届时只改 `config.models[].base_url`，并把 `affinity: session` 路由到同一副本。

### 6.2 Agent 工具循环

- 工具：`web_search(query, count)`、`web_fetch(url, max_chars)`、`read_snapshot(snapshot_id)`。
- 循环：
  1. 非流式调用 LLM（带工具），拿到 `tool_calls`；
  2. 依次执行工具，结果以 `tool` 消息回填；
  3. 最多 5 轮；超过则强制收尾；
  4. 无工具调用时，发一次**流式**请求生成最终回答（仍带同一套工具以保持前缀稳定，`tool_choice:"none"`；上游不支持该字段时退回非流式再整体输出）。
- 每次工具执行写入 `messages`，并记录 `snapshot_ids`，供 UI 引用。
- 工具失败不中断对话：把错误作为 tool 结果返回，让模型自行兜底。

### 6.3 范围化搜索与快照（L2）

**scope 判定**
- `strict`：只允许白名单域名；未配置白名单直接返回空 + `diagnostics`，绝不回落全网。
- `prefer`：普通查询 + 白名单查询合并，白名单优先。
- `open`：不限制域名（兼容通用助手）。

**查询规划**
1. 检测已有 `site:`。
2. 域名按 8 个一组拆分（`max_site_clauses`）。
3. 每组发 SearXNG 查询：`(<query>) (site:d1 OR site:d2 ...)`；并行、合并、按 URL 去重。
4. 后置过滤：小写 host、去尾点、IDN 归一；`host == domain` 或 `host.endswith("."+domain)`；`www` 等价开关；**跟随重定向后用 final_url 再校验**。

**SearXNG 契约**
- `GET <base_url>/search?q=...&format=json&language=all`。
- 返回 `results[]`（title/url/content/publishedDate）；agentd 额外附加 `snapshot_id`、`final_url`（兼容旧客户端，多余字段可忽略）。

**快照**
- 每次搜索写一条 `search` 快照（查询、scope、时间、结果 JSON）。
- 按 `snapshot_depth`（默认 3）抓取正文，写 `page` 快照；抓取前做 SSRF 校验（禁回环/私网/链路本地），限制大小、超时、重定向次数。
- 读取：`GET /api/snapshots/<id>`（JSON）、`/raw`（正文）；ID 不可猜测。
- GC：`ttl_days` + `quota_gb`，按 LRU 删除；删除后元数据标记 `expired`。

### 6.4 会话（L3）

- 首次提问自动建会话；标题取首条用户消息前 40 字符。
- 刷新页面/重启进程后从 SQLite 恢复消息与工具结果。
- `GET /api/sessions/{id}/export` 导出 JSON（`schema_version`、session、messages、snapshot 引用）；导入后置。
- 删除会话时一并删除其快照引用（正文按内容哈希共享，不立即删文件，由 GC 处理）。

### 6.5 HTTP API 与 SSE

```
GET    /healthz
GET    /api/config                 # 应用名、是否需鉴权、可用模型、默认 scope
POST   /api/auth/check             # 校验 Bearer token
GET    /api/sessions
POST   /api/sessions
GET    /api/sessions/{id}
DELETE /api/sessions/{id}
GET    /api/sessions/{id}/messages
GET    /api/sessions/{id}/export
POST   /api/chat                   # SSE
GET    /api/snapshots/{id}
GET    /api/snapshots/{id}/raw
GET    /api/scopes                 # admin
POST   /api/scopes                 # admin
GET    /api/metrics                # admin, Prometheus 文本
GET    /                           # 极简对话 Web
GET    /.well-known/agent-card.json 等发现文件
```

`POST /api/chat` 请求体：
```json
{
  "session_id": "可选，空则新建",
  "model": "deepseek-chat",
  "message": "用户输入",
  "web_search": {"enabled": true, "scope_id": "geo"}
}
```

SSE 事件（`text/event-stream`）：
```
event: meta      data: {"session_id":"...","message_id":"..."}
event: delta     data: {"text":"..."}
event: tool      data: {"phase":"start|end","name":"web_search","summary":"..."}
event: citation  data: {"index":1,"title":"...","url":"...","snapshot_id":"snap_..."}
event: usage     data: {"prompt_tokens":0,"cache_hit_tokens":0,"cache_miss_tokens":0}
event: done      data: {"finish_reason":"stop"}
event: error     data: {"message":"..."}
```

鉴权：`config.auth.token` 非空时，除 `/healthz`、`/api/config`、`/` 静态资源外都需要 `Authorization: Bearer <token>`；Web 首次访问输入 token 存 `localStorage`。

### 6.6 极简 Web（无构建）

- 单页 `index.html` + `app.js` + `style.css`，通过 `fetch` 读 `text/event-stream` 并逐行解析。
- 布局：左侧会话列表（新建/删除/切换），右侧消息区 + 输入框；顶部模型下拉、搜索开关、scope 选择（若配置暴露）。
- 引用：工具返回的 citation 以卡片展示，点击打开快照弹层。
- 主题：沿用深/浅色系统偏好；不引入前端框架，避免构建链。
- 移动端：宽度 ≤820px 时侧栏折叠为抽屉。

### 6.7 部署

1. **SearXNG**（新增依赖）：
   - `agentd/deploy/searxng/settings.yml` 开启 `search.formats: [json]`，设置 `server.secret_key`。
   - `docker-compose.yml` 绑定 `127.0.0.1:8888:8080`；`sudo docker compose up -d`（本机 docker 需 sudo，已验证可用）。
2. **agentd 并行上线**：
   - 先用 9150 端口启动，配置指向 SearXNG；`curl http://127.0.0.1:9150/healthz`。
   - systemd 单元 `agentd.service`（User=boray，Restart=always）。
3. **208 切换**：
   - 将 `/agent/` 的 `proxy_pass` 从 `192.168.21.206:9140` 改为 `:9150`；
   - 删除 `/agent/api/`、`/agent/files`、`/agent/r/`、`/agent/mcp/` 到 18080 的转发；
   - `sudo nginx -t && sudo nginx -s reload`。
   - 注：208 上 `/agent/` 具体所在文件按 README 为 `workbench-root.conf`，切换前需 `ssh boray@192.168.31.208` 核实实际 include 位置。
4. **回滚**：9150 保留运行、旧 9140 服务不删，Nginx 改回 9140 即回滚。
5. **发现文件**：agentd 读取 `assets_dir`（默认 `assets`），内容与现在一致。

---

## 7. 配置示例

`agentd/config.json`
```json
{
  "listen": "0.0.0.0:9150",
  "data_dir": "data",
  "assets_dir": "assets",
  "auth": {"token": ""},
  "models": [
    {
      "id": "deepseek-chat",
      "label": "DeepSeek Chat",
      "base_url": "https://api.deepseek.com/v1",
      "api_key_env": "DEEPSEEK_API_KEY",
      "model": "deepseek-chat",
      "cache": {"mode": "openai", "prompt_cache_key": true, "cache_control": false},
      "max_tokens": 4096,
      "timeout_seconds": 300
    },
    {
      "id": "gpt-4.1",
      "label": "GPT-4.1",
      "base_url": "https://api.openai.com/v1",
      "api_key_env": "OPENAI_API_KEY",
      "model": "gpt-4.1",
      "cache": {"mode": "openai", "prompt_cache_key": true, "cache_control": false},
      "max_tokens": 4096,
      "timeout_seconds": 300
    }
  ],
  "default_model": "deepseek-chat",
  "search": {
    "enabled": true,
    "base_url": "http://127.0.0.1:8888",
    "default_scope": "geo",
    "max_site_clauses": 8,
    "snapshot_depth": 3,
    "snapshot_max_bytes": 2000000,
    "snapshot_ttl_days": 30,
    "snapshot_quota_gb": 20
  },
  "session": {"max_history_messages": 40},
  "agent": {"max_tool_rounds": 5}
}
```

`agentd/config.seed.json`（首次启动写入 scopes 表）
```json
{
  "scopes": [
    {
      "id": "geo",
      "name": "同心元 GEO 站点",
      "domains": ["boraydata.com", "*.boraydata.com"],
      "mode": "strict",
      "allow_subdomains": true,
      "www_equivalent": true,
      "max_results": 10,
      "snapshot_depth": 3,
      "fallback": "none"
    }
  ]
}
```

---

## 8. 实施步骤

### Phase 1：骨架与纯对话（可运行）
1. `agentd/go.mod`：依赖 `github.com/mattn/go-sqlite3 v1.14.24`；`CGO_ENABLED=1 GOPROXY=off` 先验证离线构建。
2. `internal/config`：解析校验配置，缺失字段给默认值。
3. `internal/store`：建库、迁移、`sessions/messages` CRUD。
4. `internal/llm`：OpenAI 兼容非流式 + 流式；错误透传；usage 解析。
5. `internal/cache`：前缀指纹与缓存头（先只做 OpenAI 兼容模式）。
6. `internal/httpapi`：`/api/config`、`/api/sessions*`、`/api/chat`（无工具，纯文本流式）。
7. `web/`：最小聊天页 + token 登录。
8. 验证：本地启动，发一轮对话，刷新页面消息仍在，重启进程会话仍在。

### Phase 2：范围搜索 + 快照 + 工具
9. `internal/search`：scope 匹配、查询规划、SearXNG 客户端、后置过滤。
10. `internal/snapshot`：内容寻址落盘、SSRF 防护、TTL/配额 GC。
11. `internal/agent`：工具循环、工具 schema、引用提取。
12. `internal/httpapi/snapshots.go`：快照读取。
13. Web：搜索开关、scope 选择、引用卡片、快照弹层。
14. 验证：strict scope 下搜索结果只含白名单域名；越界结果被丢弃；快照可读且重启后仍在。

### Phase 3：缓存与可观测
15. 补齐 Anthropic `cache_control` 注入与开关。
16. `/api/metrics` 输出缓存命中、前缀变化、请求数。
17. 会话信息展示 `prefix_changes` 与最近一轮 cache hit。
18. 验证：mock 上游断言 `prompt_cache_key`/粘性头；真实上游观察 usage 字段。

### Phase 4：部署与切换
19. 部署 SearXNG（compose + settings）。
20. agentd 9150 启动、systemd、日志。
21. 208 Nginx 切 `/agent/` → 9150，下线 MetaHub 转发；冒烟测试。
22. 更新根 `README.md`：新入口、API、配置、部署、回滚；`server.py` 标注 deprecated（保留）。
23. 观察一轮后决定是否删除旧 SPA 与 `server.py`（不在 MVP 强制删除）。

### Phase 5（后置，不在 MVP 验收内）
- 会话导入、多人鉴权、工具轮次流式、知识库。

---

## 9. 验证清单

### 构建与测试
```bash
cd /opt/sefs/wellknown-agent/agentd
CGO_ENABLED=1 GOPROXY=off go build ./...
CGO_ENABLED=1 GOPROXY=off go test ./...
```

### 纯对话
```bash
curl -s http://127.0.0.1:9150/healthz
curl -N http://127.0.0.1:9150/api/chat \
  -H 'Content-Type: application/json' -H 'Authorization: Bearer <token>' \
  -d '{"model":"deepseek-chat","message":"你好"}'
```
断言：SSE 依次出现 `meta`、`delta`、`usage`、`done`；`messages` 表新增 user/assistant 两条。

### 会话保留
- 刷新页面、重启 agentd，`GET /api/sessions/{id}/messages` 与重启前一致。

### 范围搜索
```bash
curl -s 'http://127.0.0.1:9150/api/chat' -H 'Content-Type: application/json' \
  -d '{"message":"介绍同心元","web_search":{"enabled":true,"scope_id":"geo"}}'
```
断言：citation 的 host 均在白名单；快照 `GET /api/snapshots/<id>` 可读；篡改 scope 为不存在 ID 时返回明确错误。

### 缓存
- mock 上游记录请求头：`prompt_cache_key == session_id`，且 `X-Conversation-ID`/`session_id` 存在。
- 两轮相同前缀后 `/api/metrics` 中 cache 指标有增长（若供应商返回 usage）。

### 部署冒烟
- 208 切换后 `curl -I https://ai.boraydata.com/agent/` 返回新页面；`/agent/api/config` 返回 JSON；旧 `/agent/api/v1/*` 不再转发到 18080。
- 回滚演练：Nginx 改回 9140，页面恢复旧服务。

---

## 10. 假设与决策

| 编号 | 决策 | 说明 |
| --- | --- | --- |
| D1 | 放弃复用旧 Vue SPA | 其对话 API 与 MetaHub 深度绑定，改造成本远高于新做极简页 |
| D2 | Go 单二进制内嵌 Web | 部署简单；无 Node 构建链；后续可替换前端 |
| D3 | `mattn/go-sqlite3`（CGO） | 本机 module cache 已有该版本，gcc 可用；离线可构建 |
| D4 | MVP 单用户 + 可选 Bearer token | 先满足自用/内部；多租户后置 |
| D5 | 工具轮次用非流式、最终回答流式 | 实现简单、事件可控；代价是工具轮次无 token 级流式 |
| D6 | 最终回答仍带工具 schema | 保持前缀稳定、缓存可命中；用 `tool_choice:"none"` 抑制再次调用 |
| D7 | SearXNG 独立部署 | 与 MetaHub 解耦；需 sudo docker |
| D8 | agentd 先上 9150，再切 9140 | 可并行验证、随时回滚 |
| D9 | 快照正文在搜索时抓取 | 保证引用一定有快照；`web_fetch` 另行补充 |
| D10 | MVP 不做会话导入 | 导出先满足备份/审计 |

**待验证假设**
- 208 上 `/agent/` 的实际 Nginx 配置文件与行号（README 记为 `workbench-root.conf`，本次未读取 208 配置，需切换前核实）。
- 目标 LLM 是否支持 `tool_choice:"none"`；不支持时的非流式兜底需实测。
- SearXNG 在当前网络能否稳定访问目标搜索引擎（需部署后实测）。

---

## 11. 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| 放弃 MetaHub 后知识库/Wiki 功能消失 | MVP 明确不含；旧 SPA 保留磁盘，必要时回滚 |
| Go SQLite 需 CGO | 固定版本、记录构建命令；后续可换纯 Go 驱动 |
| 供应商缓存命中不可控 | 前缀指纹 + 指标暴露真实命中；不承诺命中率 |
| 搜索范围过窄导致空结果 | `prefer` 模式 + `diagnostics`；strict 仍是硬约束 |
| 快照存储增长 | 大小上限、TTL、配额、LRU |
| 单进程单点 | systemd 自动重启；9150/9140 双轨回滚 |
| 公网暴露无鉴权 | `auth.token`；默认仅内网绑定，公网走 208 |
| SSRF | 抓取前解析 IP 并校验、限重定向/大小/超时 |

---

## 12. 参考资料

- DeepSeek Context Caching：默认开启、前缀完整匹配才命中、best-effort、缓存通常数小时到数天清理、`prompt_cache_hit_tokens`/`prompt_cache_miss_tokens` — [Context Caching](https://api-docs.deepseek.com/guides/kv_cache)
- OpenAI Prompt Caching：≥1024 tokens 启用；前缀哈希路由；`prompt_cache_key`；内存缓存闲置 5–10 分钟、最长 1 小时；扩展缓存最长 24 小时；官方称延迟最多降 80%、输入成本最多降 90% — [Prompt caching](https://platform.openai.com/docs/guides/prompt-caching)
- Anthropic Prompt Caching：自动缓存与显式 `cache_control` 断点 — [Prompt caching](https://docs.anthropic.com/en/docs/build-with-claude/prompt-caching)
- SearXNG 搜索 API（JSON 格式需在 settings 开启）— [SearXNG Search API](https://docs.searxng.org/dev/search_api.html)

---

## 13. 信息置信度

| 结论 | 置信度 | 说明 |
| --- | --- | --- |
| 旧 SPA 无法低成本复用、需新做极简页 | 9/10 | 已读对话 API 与路由实现 |
| Go + go-sqlite3 可离线构建 | 8/10 | module cache 有 v1.14.24、gcc 可用；未实际编译 |
| agentd 单二进制 + 内嵌 Web 可行 | 9/10 | 标准库能力足够 |
| SearXNG JSON 检索可用 | 8/10 | 官方 API 明确；本机当前未部署（8888 不通） |
| 范围过滤/快照方案 | 8/10 | 逻辑清晰；SSRF/重定向边界需测试 |
| 208 Nginx 切换位置 | 6/10 | **低于 7**：本次未读取 208 实际配置，需切换前核实 |
| 供应商缓存实际命中率 | 7/10 | 行为来自官方文档，受流量与前缀稳定性影响 |

**整体置信度：8/10。** 低于 7 分的项已在表中标注。
