# wellknown-agent Rust 上下文网关计划（MetaHub 保留）

> 项目：`/opt/sefs/wellknown-agent`
> 业务后端：`/opt/sefs/MetaHub`（WeKnora v0.9.1，保留全部功能）
> 编写日期：2026-12-10
> 已确认方向：
> 1. 后端模块采用 **Rust**
> 2. **MetaHub 不丢弃**，知识库/RAG/Agent/Wiki/MCP 等功能继续由 MetaHub 提供
> 3. Rust 职责：**仅上下文网关**
> 4. 允许对 MetaHub 做**少量 Go 代码改动**
> 5. 前端：**保留 MetaHub 现有 Vue UI**

---

## 1. 目标

把 wellknown-agent 做成统一产品入口，并在 MetaHub 与 LLM/搜索上游之间增加一个 **Rust 上下文网关**，补齐三层能力：

| 层面 | 网关能力 | 生效位置 |
| --- | --- | --- |
| L1 缓存 | 稳定前缀、`prompt_cache_key`、会话粘性头、cache_control（可选）、命中率统计、前缀漂移检测 | LLM 反向代理 |
| L2 检索 | 站点白名单范围搜索、查询改写、结果后置过滤、搜索快照 + 网页快照 | 搜索代理 |
| L3 会话 | 按 `X-Conversation-ID` 归档逐轮请求/响应、会话快照导出、缓存预热 | SQLite + 管理 API |

**不做的**：不重写 MetaHub、不替换其 Vue UI、不在 Rust 里实现 Agent 循环/RAG/Wiki。

---

## 2. 现状与可行性（已实测）

### 2.1 Rust 可行性

| 项目 | 结果 |
| --- | --- |
| 工具链 | `rustc 1.93.0`、`cargo 1.93.0`，stable 已安装 |
| crate 缓存 | `~/.cargo/registry` 约 842MB，777 个 crate |
| 已缓存关键依赖 | `axum 0.8.9`、`tokio 1.52.3`、`hyper`/`hyper-util`、`rustls`/`tokio-rustls 0.26.4`、`ureq 3.4.1`、`rusqlite 0.32.1`、`serde_json 1.0.151`、`sha2 0.10.9`、`uuid 1.26.0`、`rand`、`env_logger`、`tokio-stream` |
| 未缓存 | `reqwest`、`tower-http`、`tracing-subscriber`；当前外网 DNS/HTTPS 不通 |
| 参考工程 | `/home/boray/Concat` 使用 `axum + ureq + rustls`；`/home/boray/rapidsse/sefs-manager` 使用 `rusqlite bundled + tokio` |

结论：**Rust 可行**。MVP 用 `axum + tokio + ureq（spawn_blocking 桥接 SSE）+ rusqlite bundled + serde_json`，全部来自本地缓存，`cargo build --offline` 可构建；后续若要更高并发流式，换成 `hyper + hyper-util + tokio-rustls`（同样已缓存）。必须提交 `Cargo.lock`。

### 2.2 MetaHub 保留的能力

- 知识库/RAG、Agent 工具循环、Wiki、MCP、多租户 RBAC、IM、沙箱、模型目录等，全部保留。
- 已有 Prompt Cache 逻辑：`prompt_cache_key`、cache_control、会话粘性头，见 [prompt_cache.go](file:///opt/sefs/MetaHub/internal/models/api/prompt_cache.go#L47-L211)。
- 已有 Web 搜索 provider 机制与 SearXNG 自定义 `base_url`，见 [searxng.go](file:///opt/sefs/MetaHub/internal/infrastructure/web_search/searxng.go#L89-L121)。
- 已有 `X-Conversation-ID` 注入与流式 usage，见 [endpoint.go](file:///opt/sefs/MetaHub/internal/models/api/endpoint.go#L176-L187)、[request.go](file:///opt/sefs/MetaHub/internal/models/api/openaicompletions/request.go#L218)。
- 缺口：没有站点白名单、没有可跨会话引用的快照、没有缓存命中率/前缀漂移度量。这些由 Rust 网关补齐。

---

## 3. 架构

```
浏览器 ──► https://ai.boraydata.com/agent/ ──► 208 Nginx
                                                   │
                          ┌────────────────────────┴─────────────────────────┐
                          ▼                                                  ▼
            wellknown-agent 入口（SPA + 发现文件）              MetaHub（206:18080，保留）
            静态托管 / 9140 或 208 直出                         KB/RAG/Agent/Wiki/MCP/UI/会话库
                                                                          │
                                              model.base_url              │  searxng provider.base_url
                                    http://gw:9150/g/<tok>/v1             │  http://gw:9150/s/<scope>
                                                                          ▼
                                                     ┌──────────────────────────────────┐
                                                     │ Rust Context Gateway (9150)      │
                                                     │                                  │
                                                     │ /g/<tok>/v1/*   LLM 反向代理      │
                                                     │   · 前缀指纹 / prompt_cache_key   │
                                                     │   · 会话粘性头 / cache_control    │
                                                     │   · usage 解析 / 命中率指标       │
                                                     │                                  │
                                                     │ /s/<scope>/search  范围化搜索     │
                                                     │   · site: 注入 / 查询拆分         │
                                                     │   · 后置过滤 / 重定向越界拦截     │
                                                     │   · 搜索快照 + 网页快照           │
                                                     │                                  │
                                                     │ /snap/<id>   快照读取             │
                                                     │ /v1/sessions/* 会话快照/导出/预热 │
                                                     │ /healthz /metrics                │
                                                     └───────────────┬──────────────────┘
                                                                     │
                                                  SQLite + 内容寻址快照目录
```

**绑定关系**：MetaHub 的所有推理请求都经 `model.base_url` 进入网关；网关与 MetaHub 共享 `X-Conversation-ID`，因此缓存、搜索快照、会话归档都挂在同一个业务会话上。

---

## 4. Rust 网关设计

### 4.1 包结构

```
gateway/
├── Cargo.toml / Cargo.lock
├── src/main.rs                 # 配置加载、axum 启动、优雅退出
├── src/config.rs               # config.json 解析
├── src/store.rs                # rusqlite 连接、迁移
├── src/llm/mod.rs              # 上游调用（ureq + spawn_blocking）
├── src/llm/stream.rs           # SSE 逐行透传
├── src/llm/usage.rs            # 三家 usage 字段解析
├── src/cache.rs                # 前缀指纹、缓存头、cache_control
├── src/search/mod.rs           # SearXNG 客户端
├── src/search/scope.rs         # 域名匹配、查询规划、过滤
├── src/snapshot.rs             # 内容寻址快照、TTL/配额 GC
├── src/session.rs              # 会话/轮次归档、导出、预热
├── src/http/mod.rs             # 路由、鉴权、错误
├── src/http/proxy.rs           # /g/*
├── src/http/search.rs          # /s/*
├── src/http/admin.rs           # /v1/sessions、/metrics、/snap
└── tests/                      # 集成测试
```

### 4.2 LLM 反向代理（L1）

- 路由：`/g/<llm_token>/v1/*`，保留后缀（MetaHub 请求 `/v1/chat/completions`）。
- 上游路由：`config.models` 中按 `model` 名称映射到 base_url/api_key；`auth: passthrough` 时转发 MetaHub 的 `Authorization`。
- 缓存策略：
  - 缺 `prompt_cache_key` 时用 `X-Conversation-ID` 填充；
  - 补 `session_id`、`x-client-request-id`、`x-session-affinity`（已有则不覆盖）；
  - Anthropic 兼容上游可选注入 `cache_control`（system / 最后工具 / 最后消息，已有标记不重复）；
  - 计算 `prefix_fp = sha256(canonical(system + tools))`，会话内变化时计数。
- 流式：`ureq` 在 `spawn_blocking` 中按行读取，`tokio::sync::mpsc` 送入 axum SSE；逐行扫描 `usage`（`include_usage` 已由 MetaHub 开启）。
- 失败：上游非 2xx 原样透传错误体；连接中断发送 `error` 事件并记录 `aborted`。
- 超时：连接/首字节/总时长分别可配。

### 4.3 范围化搜索与快照（L2）

**scope 配置**（SQLite `scopes` 表，启动时从 `scopes.json` 播种）：

```json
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
```

**接口**：`GET /s/<scope_token>/search?q=...&format=json&language=all`，返回 SearXNG 兼容 JSON，额外附带 `snapshot_id` 等字段（MetaHub 会忽略未知字段）。

**流程**：
1. 校验 scope token；`strict` 且无域名 → 返回空 + `diagnostics`。
2. 查询规划：检测 `site:`；域名按 8 个一组；每组查 `(<query>) (site:d1 OR site:d2 ...)`；并行合并去重。
3. 后置过滤：host 小写/去尾点/IDN 归一；`host == d` 或 `endswith("." + d)`；`www` 等价开关。
4. 快照：每次搜索写 `search` 快照；按 `snapshot_depth` 抓正文写 `page` 快照；抓取时跟随重定向，用 `final_url` 再校验白名单。
5. SSRF：抓取前解析 IP，禁回环/私网/链路本地，限制大小、超时、重定向次数。

**读取**：`GET /snap/<id>`（元数据 + 正文）、`/snap/<id>/raw`；ID 不可猜测；批量/管理读取需 admin token。

### 4.4 会话快照（L3）

- 会话身份：`X-Conversation-ID`（MetaHub 已发），缺失时用 `prompt_cache_key`。
- SQLite 表：
  - `sessions(id, model, created_at, last_seen_at, prefix_fp, prefix_changes, turn_count)`
  - `turns(id, session_id, seq, ts, request_fp, usage_json, cache_hit, cache_miss, latency_ms, aborted)`
  - `snapshots(id, kind, scope_id, session_id, url, final_url, sha256, bytes, path, fetched_at, expires_at)`
  - `search_cache(key, scope_id, query, result_json, expires_at)`
- **MetaHub 会话库仍是权威**；网关只存推理侧副本，用于缓存预热、审计、跨主机迁移。
- 管理 API：`GET /v1/sessions`、`GET /v1/sessions/<id>/export`、`DELETE`、`POST /v1/sessions/<id>/warm`（默认关闭）。
- `warm`：用会话首轮 messages 发一次 `max_tokens=1` 请求，把稳定前缀写入供应商缓存。

### 4.5 安全与观测

- 鉴权：路径令牌（`/g/<tok>`、`/s/<scope>`）+ admin Bearer。
- 日志：`env_logger`；请求只记元数据，不记 Authorization 与正文。
- 指标：`gateway_cache_hit_tokens_total`、`gateway_cache_miss_tokens_total`、`gateway_prefix_changes_total`、`gateway_search_filtered_total`、`gateway_snapshot_bytes`。
- 默认只内网绑定；公网经 208。

---

## 5. MetaHub 接入（薄适配）

### 5.1 纯配置

1. `.env`：`SSRF_WHITELIST_EXTRA` 加入网关主机；重启 `app`。
2. 模型：`base_url = http://<gw>:9150/g/<llm_token>/v1`，Key 保持上游 Key（passthrough）。
3. Web 搜索：新建 provider 类型 `searxng`，`base_url = http://<gw>:9150/s/<scope_token>`。
4. Agent：启用 Web Search 并选中该 provider。

### 5.2 少量 Go 改动（建议）

`internal/infrastructure/web_search/searxng.go`：请求追加会话与租户头，让搜索快照绑定到当前会话。

```go
if sid, ok := types.SessionIDFromContext(ctx); ok && sid != "" {
    req.Header.Set("X-Session-ID", sid)
}
if tid, ok := types.TenantIDFromContext(ctx); ok {
    req.Header.Set("X-Tenant-ID", strconv.FormatUint(tid, 10))
}
```

配套：`searxng_test.go` 增加头断言。可选后续：在 `web_search.go` 的 `Data` 里回传 `snapshot_id`，让 UI 引用卡片直接打开快照。

---

## 6. 配置示例

`gateway/config.json`
```json
{
  "listen": "0.0.0.0:9150",
  "data_dir": "/var/lib/agent-gateway",
  "admin_token_env": "GW_ADMIN_TOKEN",
  "llm": {
    "path_tokens": ["l_<32hex>"],
    "default_model": "deepseek-chat",
    "models": {
      "deepseek-chat": {
        "base_url": "https://api.deepseek.com/v1",
        "auth": "passthrough",
        "cache": {"mode": "openai", "prompt_cache_key": true, "cache_control": false}
      },
      "gpt-4.1": {
        "base_url": "https://api.openai.com/v1",
        "auth": "passthrough",
        "cache": {"mode": "openai", "prompt_cache_key": true, "cache_control": false}
      }
    },
    "timeout_seconds": 600,
    "max_body_mb": 16
  },
  "search": {
    "enabled": true,
    "searxng_base_url": "http://127.0.0.1:8888",
    "max_site_clauses": 8,
    "snapshot": {"ttl_days": 30, "quota_gb": 20}
  },
  "session": {"ttl_days": 90},
  "scopes_file": "scopes.json"
}
```

---

## 7. 实施阶段

### Phase 1：Rust 网关骨架 + LLM 代理（MVP 核心）
1. 新建 `gateway/` Cargo 工程，固定缓存内版本，`cargo build --offline` 通过。
2. `config.rs` / `store.rs`：配置加载、SQLite 建表。
3. `/g/<tok>/v1/*`：透传、SSE、usage 解析、错误处理。
4. `cache.rs`：前缀指纹、`prompt_cache_key`、粘性头。
5. `session.rs`：逐轮写入、`GET /v1/sessions/<id>/export`。
6. `/healthz`、`/metrics`。
7. 接入 MetaHub 一个测试模型，验证对话与缓存头。

### Phase 2：范围搜索 + 快照
8. `search/`：scope、查询规划、SearXNG 客户端、过滤。
9. `snapshot.rs`：内容寻址、SSRF、GC。
10. `/s/<scope>/search`、`/snap/<id>`。
11. MetaHub 新建 provider 并启用，验证只返回白名单域名。

### Phase 3：Go 薄改动 + 会话绑定
12. `searxng.go` 追加 `X-Session-ID`/`X-Tenant-ID` + 测试。
13. 搜索快照写入当前会话；导出、预热。
14. 重启/迁移验证。

### Phase 4：部署
15. systemd `agent-gateway.service`（9150，Restart=always）。
16. 208 增加内网转发（如需），保持 MetaHub `/agent/api/*` 不变。
17. README 增加网关章节：端口、配置、接入、回滚。

---

## 8. 验证

```bash
cd /opt/sefs/wellknown-agent/gateway
cargo build --offline
cargo test --offline
```

- **LLM 代理**：MetaHub 选一个模型指向网关，发一轮对话；网关日志出现 `session_id`、`prompt_cache_key`；流式不截断。
- **缓存**：mock 上游断言请求头；真实上游检查 usage 命中字段；`/metrics` 有增长。
- **搜索范围**：`curl 'http://127.0.0.1:9150/s/<scope>/search?q=同心元&format=json'`，所有结果 host 属于白名单；越界结果被丢弃并计数。
- **快照**：搜索结果附 `snapshot_id`，`GET /snap/<id>` 可读；重启后仍可读。
- **会话**：`GET /v1/sessions/<id>/export` 含逐轮 usage 与快照引用；MetaHub 原会话记录不受影响。
- **故障**：上游 5xx 原样透传；客户端断开记录 `aborted`；磁盘配额触发 GC。

---

## 9. 决策、风险与边界

| 编号 | 决策 / 风险 | 说明 |
| --- | --- | --- |
| D1 | Rust 只做上下文网关 | MetaHub 保留业务，风险最低 |
| D2 | MVP 用 `ureq + spawn_blocking` 做上游流式 | 依赖全在本地缓存；高并发时再换 hyper |
| D3 | `rusqlite bundled` | 本机已有 0.32.1 缓存，带 SQLite 源码，无需系统库 |
| D4 | 路径令牌鉴权 | MetaHub 的 base_url 无法加自定义头，路径令牌是零改动方案 |
| D5 | MetaHub 会话库仍是权威 | 网关只存推理侧副本，避免双写冲突 |
| D6 | 搜索快照在搜索时抓取 | MetaHub 的 `web_fetch` 走本地 reader，网关看不到 |
| D7 | 默认不暴露公网 | 仅内网 9150；公网仍走 208 |
| R1 | 离线依赖受限 | 未缓存 `reqwest`/`tower-http`，只能用现有组合；换机器构建需镜像或 vendor |
| R2 | `ureq` 阻塞模型 | SSE 透传需线程桥接；吞吐上限低于 hyper |
| R3 | 供应商缓存命中不可控 | 网关只保证前缀可命中与可观测，不承诺命中率 |
| R4 | 白名单过窄导致空结果 | 提供 `prefer` 模式与 `diagnostics`；`strict` 仍硬约束 |
| R5 | 快照存储增长 | TTL + 配额 + LRU |

---

## 10. 参考资料与置信度

- DeepSeek Context Caching：默认开启、前缀完整匹配才命中、best-effort、`prompt_cache_hit_tokens`/`prompt_cache_miss_tokens` — [Context Caching](https://api-docs.deepseek.com/guides/kv_cache)
- OpenAI Prompt Caching：≥1024 tokens 启用；前缀哈希路由；`prompt_cache_key`；内存缓存闲置 5–10 分钟、最长 1 小时；扩展缓存最长 24 小时 — [Prompt caching](https://platform.openai.com/docs/guides/prompt-caching)
- Anthropic Prompt Caching：自动缓存与显式 `cache_control` — [Prompt caching](https://docs.anthropic.com/en/docs/build-with-claude/prompt-caching)
- SearXNG Search API（JSON 需在 settings 开启）— [SearXNG Search API](https://docs.searxng.org/dev/search_api.html)

| 结论 | 置信度 | 说明 |
| --- | --- | --- |
| Rust 可行、本机依赖可离线构建 | 8/10 | 工具链与 crate 已实测；尚未实际编译 |
| 网关通过 base_url 接入 MetaHub | 8/10 | 代码支持自定义 BaseURL；需加 SSRF 白名单，UI 表单未实测 |
| SearXNG 路径令牌接入 | 8/10 | URL 校验允许路径；provider 创建流程未实测 |
| 范围过滤 + 快照方案 | 8/10 | 逻辑清晰；SSRF/重定向需测试 |
| Rust + ureq SSE 透传稳定性 | 7/10 | 可行，但需实测并发与断线行为 |
| 208 Nginx 实际配置位置 | 6/10 | **低于 7**：本次未读取 208 配置，部署前需核实 |

**整体置信度：8/10。** 低于 7 分的项已标注。
