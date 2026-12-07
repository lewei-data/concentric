# 同心元 · 内容加工厂｜OPC 一人公司 AI 员工工作台

工作台定位是**内容加工厂**：从知识库 / 素材库取料，用视频、图片、图文三类工艺加工，成品统一入「成品仓库」。产线三段是取料（知识库、素材）→ 加工（加工车间、加工能力）→ 出库（成品仓库），首页按这三段组织。

18 名 AI 员工组成的「一人公司」（不含老板本人；名册共 19 条 = 老板 1 + AI 员工 18），用真实大模型跑内容生产流水线：选题 → 文案 → 分镜/样片 → 审核 → 审批 → 发布。
业务配置（项目、员工、阶段、高危工具）与人读产物仍来自 Obsidian Markdown；过程数据（事件、trace、统一消息、token 用量）改落 SQLite `prototype/opc.db`（`OPC_DB=1`，`PROCESS-DATA-DB-PLAN.md`）。

对外公开面（与工作台定位分开，口径不变）仍是「同心元 · A2A 服务体系」：公开落地页、8 张证据页、检索基础设施（`robots.txt` / `llms.txt` / `sitemap.xml`）、站点本体与 SHACL 校验、Offer 与追加式复检记录，以及 A2A 1.0 的 Agent Card 与 JSON-RPC 端点；由新版「GEO 配置」后台维护并一键部署到 208 静态承载目录。方法口径来自 `终端画像与GEO` 系列文档，见 [GEO / A2A 服务体系](#geo--a2a-服务体系)。

## 功能概览

- **员工编制**：18 名 AI 员工（小秘书 / 首席创意官 / CEO / CTO / 3×产品经理 / 3×配音 / 3×视频 / 审核 / 发布运维 / 热点采集 / 人工采集 / 知识库管理），每人独立人设与工具白名单；老板本人是真实档案，只记录不派活，不计入 AI 员工。
- **三条业务线**：贾文人、狗大人（自媒体账号）与同心圆（数字分身服务平台）。
- **工作台前端**：会议纪要、CEO 日报、项目周报、风险单、热点与知识库五个页签，SSE 实时刷新。
- **3D 场景**：Three.js 办公区与会议室，员工工位与实时状态联动。
- **事件总线**：类型化消息（delegation / result / conflict / vote / decision / biz.event / escalation / approval / report.ready / scene.change / heartbeat），支持 trace 回放。
- **审批门**：高危工具（`publish.execute` / `deploy.prod` / `customer.reply` / `ad.spend`）必须经审批，未审批不得发布；审批超时自动升级。
- **协作语义**：选题会、冲突投票、人设串味驳回、CEO 巡检（`/api/patrol`）、知识归档。
- **交付物落盘**：每条内容的选题 / 文案 / 分镜 / 封面 / 样片写成实体文件，不落临时目录。
- **样片渲染**：MCP-TTS 合成旁白 → OpenMontage(Remotion) 出片 → 画面验收门，竖屏 1080×1920 @30fps。
- **内部邮件**：SMTP 发信 + 邮件审计（仅在配置了邮箱凭据文件时启用）。
- **知识库导出**：`vault_export.py` 把公司配置与运行时动态导出为 Markdown 页面。
- **GEO / A2A 公开站点**：`/` 为「同心元 · A2A 服务体系」落地页（免登录），配套 8 张证据页：证据索引 / 审计方法 / 常见问题 / 审计样本 / 交付样本 / 服务范围 / 计价口径 / A2A 接入。
- **agent 检索基础设施**：`robots.txt` 按用途三分（检索型 / 用户触发型 / 训练型）、`llms.txt` 提供 agent 可读目录、`sitemap.xml` 只列公开内容页、`ontology.ttl` + `ontology-shacl.ttl` 承载身份 / 供给 / 证据三层本体与零错误校验。
- **AUDIT-8 审计口径**：L0–L6 七维加权 + L7 可交易性门禁；对外只报八维总分，不并列两个分数；配套 `offer.json`（三款商品 AggregateOffer）与 `audit-log.txt`（追加式复检记录）。
- **三款可售商品**：在线文生图 / 图生图（免费、异步排队）、在线视频生成（免费、异步排队）、A2A 审计报告（99.99 元/次，截至 2026-12-31 日限时免费，1 个工作日交付；需单位名称、网站、公开门店信息）。
- **公开下单入口**：`/quote` 人类表单与 `POST /api/quote` Agent 入口共用，免登录；成功返回 202 与 `requestId`，请求落 `prototype/workspace/quote-requests.jsonl`（已 gitignore）。
- **自动生成 worker**：`quote_worker.py` 常驻消费队列；图像走 `comfyui_157`（Qwen-Image），视频走 `comfyui_video`/`wan21`；单并发、参考图 SSRF 防护、`OPC_QUOTE_BLOCKLIST` 内容拦截；状态 `GET /api/quote/status`，产物 `/quote-assets/<requestId>/...`。A2A 报告状态为 `manual`，仍走人工/半自动。
- **A2A 对外服务**：`/.well-known/agent-card.json` 声明 A2A 1.0 与四项技能（`geo-fact-lookup` / `image-generation` / `video-generation` / `a2a-audit-request`）；`POST /a2a/v1` 提供 JSON-RPC 2.0 的 `SendMessage` / `GetTask` / `ListTasks` / `CancelTask`。事实查询同步返回 `message`，生成与审计返回 `task`；任务复用 `/api/quote` 的队列、限流与产物，不另造一套状态。不声明 streaming / pushNotifications / extendedAgentCard。
- **GEO 配置后台**：`/app/geo`（老板菜单）查看公开文件、编辑白名单文件、校验后一键部署；保存留备份，部署走 SSH 到 `192.168.21.208:/var/www/tongxinyuan` 并做 nginx 与公网 GET 校验。

## 目录结构

```
opc-workbench/
├── opc.sh                  # 后台管理脚本：start/stop/restart/status/logs/verify/a2a-verify/reload/patrol/vault
├── vault_export.py         # 公司配置 + 运行时动态 → Obsidian Markdown
├── deploy/nginx/           # 生产 nginx 片段：Agent Card alias 与 A2A JSON-RPC 反代
├── web/                    # 新版前端（React 18 + Refine v4 + Vite，构建产物 dist 托管在 /app）
├── mcp/                    # OPC MCP 服务端（opc_mcp，9104 业务 + 9105 分片上传）
├── mcp-bridge/             # MCP stdio → Streamable HTTP 网关（9100 邮件 / 9101 TTS / 9102 ASR / 9104 OPC）
├── mcp-mail/               # 邮件 MCP 服务（mail_send/list/read/check，走本机 postfix/dovecot）
├── mcp-tts/                # 语音合成 MCP 服务（CosyVoice2，可代理 media-engine）
├── mcp-asr/                # 语音识别 + 语音对话/口型视频 MCP 服务
├── media-engine/           # 常驻媒体引擎（TTS/ASR/视频，192.168.21.206:9200）
└── prototype/                # 旧版前端与服务端（旧界面仍保留，回滚用）
    ├── server.py           # 服务端主程序（标准库 HTTP + SSE + Hermes 适配层）
    ├── verify.py           # 业务端到端验收（零依赖）
    ├── a2a_verify.py       # A2A 1.0 隔离回归（自动拉起临时服务）
    ├── deliverables.py     # 交付物落盘（Markdown / 封面 / 分镜帧）
    ├── om_render.py        # 真实样片渲染（MCP-TTS + Remotion + 验收门）
    ├── illustration.py     # 分镜 → 透明底 SVG 插图资产
    ├── landing.html        # 公开落地页（A2A 服务体系，根路径 `/`）
    ├── robots.txt          # 爬虫策略：按用途三分
    ├── llms.txt            # agent 可读目录
    ├── sitemap.xml         # 只列公开可引用内容页
    ├── ontology.ttl        # 站点本体（身份 / 供给 / 证据三层 + AUDIT-8）
    ├── ontology-shacl.ttl  # SHACL 校验图形
    ├── offer.json          # 三款商品 AggregateOffer（价格 / 交期 / 下单 / 交付 / 验收）
    ├── agent-card.json     # A2A 1.0 Agent Card（发现文件，部署到 208 的 /.well-known/）
    ├── audit-log.txt       # 追加式复检记录
    ├── quote.html          # 公开下单页（人类表单 + Agent 提交说明）
    ├── quote_worker.py     # 公开下单 worker：自动出图/出片、状态与公开产物
    ├── evidence/           # 8 张公开证据页（部署到 208 静态目录）
    ├── geo_config.py       # GEO 配置读取 / 校验 / 备份 / 部署
    ├── workspace/          # 部署状态、配置审计、备份、询价队列与产物（后两者不入库）
    ├── index.html          # 工作台控制台
    ├── login.html          # 登录页
    ├── office3d.html       # 3D 办公区
    ├── meeting3d.html      # 3D 会议室
    ├── assets/             # 员工头像、脸部贴图、字体、SVG 插图
    └── vendor/             # three.module.js（本地化，避免外网 CDN）
```

> **统一管理（2026-11-19）**：`mcp-asr` / `mcp-bridge` / `mcp-mail` / `mcp-tts` 原先各自放在 `/opt/sefs/mcp-*`，现已迁入本目录，代码与工作台同仓跟踪（`git@github.com:lewei-data/concentric.git`）。仓库只跟踪代码与配置；`output/`、`lipsync/weights/`、`mcp-bridge/venv/`、`logs/`、SQLite 的 `-wal/-shm` 由本机保留（见 `.gitignore`）。systemd 单元、hermes 各 profile 的 `command:` 以及工作台代码内的默认路径均已同步改为 `opc-workbench/mcp-*`。

## 快速开始

依赖：Python 3.10+（服务端只用标准库）。以下为可选能力，缺失时对应功能降级或跳过：

| 能力 | 依赖 |
| --- | --- |
| 封面 / 分镜帧 | Pillow |
| 样片合成 | ffmpeg |
| 样片渲染 | Node 22 + OpenMontage(Remotion) |
| 旁白 | MCP-TTS（`run.sh`） |
| Agent 推理 | Hermes 内核（`run-hermes.sh`） |

```bash
chmod +x opc.sh
./opc.sh start        # 默认 0.0.0.0:8848
./opc.sh status       # 状态 + /api/health
./opc.sh logs         # 跟踪日志
./opc.sh a2a-verify   # A2A 隔离回归，预期 A2A RESULT: ALL PASS
./opc.sh verify       # A2A 回归 + 业务端到端验收
./opc.sh vault        # 导出 Markdown 到 /opt/sefs/obsidian
```

无 Hermes 内核时可走离线规则模式演示：`OPC_HERMES_MODE=rule ./opc.sh start`。

## 配置来源（Obsidian 配置真源 + SQLite 过程库）

| 文件（相对 `OPC_VAULT`，或仓库内路径） | 作用 |
| --- | --- |
| `公司/项目配置.md` | 项目清单、调性、流水线阶段、高危工具 |
| `公司/员工名册.md` | 员工编制、负责范围、工具白名单（当前 18 名 AI 员工 + 老板本人，共 19 条） |
| `公司/登录凭据.md` | 登录账号与密码，每次登录实时读取 |
| `公司/.邮箱凭据.md` | 内部邮件账号（缺失则不发信） |
| `动态/runtime.json` | 运行时快照；`OPC_DB=1` 时普通事件不再重写，仍是启动恢复来源之一 |
| `prototype/opc.db` | SQLite/WAL 过程库：traces / 事件 / 审批 / 报告 / 会议 / `chat_threads` / `chat_messages` 等 |
| `OPC/交付物/<traceId>/` | 交付物落盘目录 |
| `OPC/知识库/` | 归档知识页 |

开关：`OPC_DB=1`、`OPC_INGEST=1`（生产由 systemd drop-in 设置）；`OPC_DB_PATH` 可改库路径。统一消息由 `prototype/ingest.py` 每 30s 只读摄取飞书 / APP 源库，`/api/chat/*` 提供只读视图（仅老板）。业务列表与 `/api/state` 目前仍读内存 / 文件，DB 为影子双写，读切换属 P1。

文件缺失或解析异常时回退代码内置默认（`DEFAULT_PROJECTS` / `DEFAULT_AGENT_SPEC` 等）。
配置改完可热加载：`./opc.sh reload`（等价 `POST /api/config/reload`），无需重启。

## 页面与接口

| 路径 | 说明 |
| --- | --- |
| `/` | **「同心元 · A2A 服务体系」公开落地页**（`prototype/landing.html`，免登录）：A2A 发现与任务入口、四项技能、三层业务体系、AUDIT-8 八维口径、审计四铁律与验收边界；设 `OPC_HOME_LEGACY=1` 并重启可回退为旧版控制台 |
| `/legacy`、`/index.html`、`/app/legacy` | 旧版工作台控制台（需登录）；新版顶栏「旧版控制台」与 `/app/legacy` 都指向 `/legacy`，旧版右上角「新版界面 →」回 `/app` |
| `/app` | 新版界面（React + Refine，页面公开、数据接口需登录）：总览 / 热点 / 素材 / 加工厂 / 成品仓库 / 知识库 / 消息中心 / 运维监控 / Office 3D / Meeting 3D；老板菜单另有组织配置、模型管理、GEO 配置；SPA 深链回退 `web/dist/index.html` |
| `/app/inspiration` | 创意灵感（CCO 视角）：热点分析 / 视频分析 / 蒸馏启发三类线索，可筛选、搜索、展开要点、跳原文 |
| `/app/ops` | 运维监控（CTO 视角）：系统运行、任务执行、视频生成链路、异常告警与恢复运行动作 |
| `/app/geo` | GEO 配置（仅老板、仅存量公司空间）：公开文件清单与身份字段、编辑白名单文件、一键部署与校验结果 |
| `/robots.txt`、`/llms.txt`、`/sitemap.xml` | 公开只读检索基础设施，在登录拦截之前放行；`sitemap` 只列公开内容页，不含 `/app` 与 `/api/health` |
| `/.well-known/agent-card.json`、`/.well-known/agent.json` | A2A 1.0 Agent Card（公开发现文件）；208 nginx 直接 alias 静态文件，不走应用登录 |
| `/a2a/v1` | POST，公开：A2A JSON-RPC 2.0；需 `A2A-Version: 1.0`；支持 `SendMessage` / `GetTask` / `ListTasks` / `CancelTask` |
| `/ontology.ttl`、`/ontology-shacl.ttl` | 站点本体与 SHACL 校验图形，`text/turtle` 公开可读 |
| `/audit-log.txt`、`/offer.json` | 追加式复检记录；三款商品 AggregateOffer（SKU、价格、交期、下单入口、交付物与验收判据） |
| `/quote` | 公开下单页（免登录）：三款商品表单、价格与交期说明、Agent `curl` 示例；应用直接下发，不依赖 208 静态目录 |
| `/api/quote` | POST，公开免登录：`{"product":"image\|video\|a2a",...}`；A2A 需 `org_name`、`website`、`store_info`；成功 202 + `requestId`，缺字段 400，限流 429 |
| `/api/quote/status?id=<requestId>` | GET，公开：`queued / running / done / failed / rejected / manual` + `progress` + `outputUrl`；不返回作业 ID、绝对路径或内部错误 |
| `/quote-assets/<requestId>/<file>` | GET，公开只读产物：worker 生成的 PNG/MP4；路径限定在该请求目录下，防穿越 |
| `/evidence`、`/method`、`/faq`、`/audit-sample`、`/delivery-sample`、`/service`、`/pricing`、`/a2a-guide` | 8 张公开证据页，由 208 nginx 静态承载，经 GEO 后台部署后生效；本地应用不提供这些扩展名省略路由 |
| `/app/assets/...` | 新版前端静态资源（带内容哈希，长缓存）；`web/` 下 `npm run build` 产物由服务端托管 |
| `/login` | 旧版登录页；未带 `next` 时默认回跳 `/app`，带 `next=/legacy` 等则回原页面 |
| `/office3d`、`/meeting3d` | 3D 办公区 / 会议室（需登录）；`?embed=1` 为新版 iframe 内嵌模式，隐藏重复 HUD 并通过 `postMessage` 通知父页就绪、跳转与会话过期 |
| `/vault/...` | Obsidian 交付物文件（公开访问） |
| `/api/health` | 健康检查 |
| `/api/state` | 全量状态快照 |
| `/api/events` | SSE 实时事件流（含 `chat.message`，消息中心增量刷新） |
| `/api/trace/<id>` | 单条 trace 回放；内存缺失时由过程库补齐 `meta` / `events` |
| `/api/reports` | 日报 / 周报 / 风险单 |
| `/api/meeting`、`/api/meetings` | 会议纪要查询 / 发起选题会（POST） |
| `/api/approvals/<id>` | 审批动作 |
| `/api/patrol` | 触发 CEO 巡检 |
| `/api/hotspots`、`/api/hotspots/<id>` | 热点分页列表（`page`/`size`/`q`）与单条详情 |
| `/api/knowledge`、`/api/knowledge/<id>` | 知识库分页列表（`page`/`size`/`q`）与单条详情（含完整正文） |
| `/api/works`、`/api/works/<id>` | 作品档案分页列表与详情（交付物目录） |
| `/api/org*`、`/api/org/audit` | 组织配置读写（写操作仅老板）与变更审计 |
| `/api/chat/threads`、`/api/chat/messages` | 统一会话 / 消息流（读 `opc.db`，`source`/`modality`/`direction`/`q`/`before`/`limit`；仅老板） |
| `/api/chat/stats`、`/api/chat/export` | 按来源/模态/天聚合统计；消息导出（仅老板） |
| `/api/hotspots/inject` | 注入热点 |
| `/api/delegate`、`/api/commands` | 人工派单与指令 |
| `/api/login`、`/api/logout`、`/api/session` | 会话管理 |
| `/api/config/reload` | 热加载 Obsidian 配置 |
| `/api/inspiration` | CCO 创意灵感只读聚合（`prototype/insights.py`）：`{ok,counts,sources,items}`；`?refresh=1` 强制重建 60s 缓存 |
| `/api/render/resend` | POST，仅老板：按 trace 重发制作需求。`{"traceId","action":"assets\|render","shots":[镜号],"stage":"render","prompts":["..."]}`；assets 从逐镜表重新提交 ComfyUI 文生图并落 `OPC/交付物/<trace>/<项目-单号>/assets/images/`，render 把断点改到指定阶段后续跑重出片 |
| `/api/ops` | CTO 运维监控只读聚合（`prototype/ops_monitor.py`）：`{ok,service,stats,pipeline,video,alerts,actions}` |
| `/api/ops/recover` | POST，仅老板：`{"action":"patrol\|reload\|approve\|reject","id":"<审批号>"}`；巡检派单 / 热加载 / 处理审批 |
| `/api/geo`、`/api/geo/file` | GET，仅老板且仅存量公司空间：GEO 概览（身份、文件清单、sitemap/robots/本体摘要、最近部署）与白名单文件正文 |
| `/api/geo/file`、`/api/geo/deploy` | POST，仅老板且仅存量公司空间：保存白名单文件（先备份、再校验）与一键部署（SSH 到 208 → `nginx -t` → 公网 GET 校验） |

## 创意灵感与运维监控

- **创意灵感**（CCO）：`insights.py` 聚合四类真实素材——`/api/hotspots` 热点线索、Obsidian `OPC/热点采集/*热点简报*.md` 的「分项目可用角度」表、`素材/**` 的视频拆解与给 CCO 的一页纸、仓库根目录「同心圆-*」创意说明、知识库归档的「一句话结论 / 可复用点」以及选题评审会定稿清单。按「热点分析 / 视频分析 / 蒸馏启发」三类展示，全部只读，`/vault/...` 可跳原文。
- **运维监控**（CTO）：`ops_monitor.py` 聚合 `/api/state` 与 `/api/health`（引擎、Hermes 调用、成本、流水线、审批、事故报告）、`media-gen/output/jobs.json` 的落盘任务，并短超时探测 `media-engine:9200` 与 `media-gen:9103` 的 `/health`、`/v1/jobs`。离线时仍展示历史任务并给出严重告警。
- **视频生成环节**：主流水线 `om_render` 出片结果 + 卡在门禁的待出片内容 + 16 条落盘生成任务（状态/进度/耗时/错误），媒体服务离线也会明确标出。
- **及时处理 / 恢复运行**：页面提供「一键恢复运行」（`patrol`：清陈旧 trace → 待审批则停止派单 → 有任务在跑则等待 → 否则派单全员复工）、「热加载配置」（`reload_config`，校验失败保留旧值），以及待审审批单的直接批准/驳回；统一走 `POST /api/ops/recover`，仅老板可用并有二次确认。重启主服务或媒体引擎仍需运维执行 `opc.sh restart` / `systemctl restart`，前端不直接重启进程。
- 两页都订阅 `/api/events` 增量刷新，另有 15s / 60s 兜底轮询；数据全部来自真实接口与文件，不造样例数据。

## GEO / A2A 服务体系

公开站点与工作台同仓：方法论来自 `终端画像与GEO` 系列（源目录 `/mnt/sefs/conring/终端画像与GEO`，不在本仓库跟踪）。仓库内 `docs/terminal-profile-geo` 是指向该目录的本机软链，已列入 `.gitignore`；下方相对链接在本机可用，其他克隆需自行建同名软链。代码、公开文件与部署状态在本仓库维护。当前对外主入口统一为 A2A 服务体系，GEO 负责发现与事实底座，A2A 负责 agent 发现、任务提交、状态跟踪和产物交付；历史方法论文档名中的 B2A 仅作为研究来源保留。

### A2A 服务体系

- **发现**：`/.well-known/agent-card.json` 声明 Agent Card `1.0.0`、唯一 `JSONRPC` 接口与 `protocolVersion=1.0`，并提供 `/.well-known/agent.json`、`/agent-card.json` 两个兼容别名。
- **协议**：`POST /a2a/v1` 使用 JSON-RPC 2.0，必须携带 `A2A-Version: 1.0`；支持 `SendMessage`、`GetTask`、`ListTasks`、`CancelTask`。
- **响应形态**：`SendMessage.result` 按规范返回 `task` 或 `message`；`GetTask.result` 与 `CancelTask.result` 直接返回 `Task` 对象，不再二次包装。
- **数据与时间**：`Part` 必须且只能包含 `text` / `raw` / `url` / `data` 之一，`data` 接受任意 JSON 值；所有任务时间戳统一输出 UTC ISO 8601（毫秒精度、`Z` 结尾）。
- **技能**：`geo-fact-lookup` 同步返回公开事实；`image-generation`、`video-generation`、`a2a-audit-request` 复用公开下单队列，返回任务 ID 供轮询。
- **技能边界**：事实查询只读公开事实；图像/视频只做单件生成；A2A 申请只基于公开信息，不接内部系统、不读取私有数据、不承诺排名/流量/转化。
- **阻塞语义**：`SendMessage` 默认阻塞等待，服务端由 `OPC_A2A_WAIT_SEC` 限制为 120 秒；到期未完成时返回当前非终态任务，客户端继续调用 `GetTask`。需要立即返回时可传 `params.configuration.returnImmediately=true`。
- **分页与历史**：`GetTask` 支持 `historyLength`；`ListTasks` 默认 50 条、最大 100 条，响应回传 `pageSize`、`totalSize` 与 `nextPageToken`，并支持 `status`、`statusTimestampAfter`、`includeArtifacts`。
- **匿名能力边界**：端点公开免登录，不建立用户身份。高熵 `requestId` 与 `contextId` 是访问能力值，必须自行安全保存；`contextId` 只用于归组和隔离任务，不能当作账号凭据。
- **与 MCP 分工**：A2A 只暴露公开事实与公开任务，MCP 才承载内部工具、知识库、文件和工作台写操作。

### 三层业务体系与 AUDIT-8

- **身份层（可发现）**：统一名称、`sameAs` 与实体消歧；按用途放行检索型爬虫；JSON-LD 与页面可见文案逐字一致。
- **供给层（可交易）**：服务、能力与交付节奏结构化表达；Offer 只写可确认字段，不编造价格、SKU 与 Agent 下单能力。
- **证据层（可验证）**：认证、案例与复检记录各绑定可索引 URL；本体按 RDF/OWL → SKOS → SHACL → JSON-LD → `sameAs` 的链路承载。
- **AUDIT-8**：L0 抓取可达 / L1 实体一致 / L2 本体覆盖 / L3 证据可验证 / L4 内容可引用 / L5 平台适配 / L6 治理更新参与加权；L7 可交易性只做门禁（5/5 通过；3–4 有条件，总分封顶 89；0–2 不通过，封顶 69）。方法论文档给的是 AUDIT-7 七维加权版本，落地页、本体与复检记录已同步为 AUDIT-8。
- **审计四铁律**：对照组、覆盖计数、退出码、路径自证；答不出「扫几组 / 对照命中几 / 退出码几」只能写「未能验证」，不能写「没有 / 已清理 / 未发现」。

### 公开文件

| 文件 | 作用 |
| --- | --- |
| `prototype/landing.html` | 落地页（`/`），三层业务体系、AUDIT-8、四铁律、验收边界；本地应用直接下发，不上传 208 |
| `prototype/robots.txt` | 爬虫策略按用途三分：检索 / 索引型必须放行，用户触发型通常放行，训练型是商业 / 法务选择（当前放行） |
| `prototype/llms.txt` | agent 可读目录：核心页面、可读资源、不作为引用来源、不适用场景 |
| `prototype/sitemap.xml` | 只列公开可引用内容页（10 个 URL，含 `/quote` 与 `/a2a-guide`），不含 `/app` 与 `/api/health` |
| `prototype/ontology.ttl` | 站点本体：身份 / 供给 / 证据三层实体 + AUDIT-8 八个维度 |
| `prototype/ontology-shacl.ttl` | SHACL 校验图形：名称唯一语言、URL 必填、`sameAs` 约束等 |
| `prototype/offer.json` | 三款商品 AggregateOffer：TXY-IMAGE / TXY-VIDEO / TXY-A2A-REPORT；价格、交期、`/quote` 下单入口、SKU 级交付物与验收判据 |
| `prototype/agent-card.json` | A2A 1.0 Agent Card：JSONRPC 1.0 接口、四项技能、能力开关；部署到 208 的 `.well-known/` |
| `prototype/quote.html` | 公开下单页（`/quote`）：三款商品表单、价格与交期、Agent `curl` 示例；应用直接下发 |
| `prototype/audit-log.txt` | 追加式复检记录，每条含对照组、覆盖计数、退出码与结论 |
| `prototype/evidence/*.html` | 8 张证据页：证据索引 / 审计方法 / 常见问题 / 审计样本 / 交付样本 / 服务范围 / 计价口径 / A2A 接入 |

### 部署与校验

`prototype/geo_config.py` 只被老板 API 调用，按白名单读写与部署，不提供公开写入口：

- **保存**：先校验（≤500KB、无空字节、公开正文不含 `/opt/sefs`、`/home/boray`、`192.168.` 等内部基础设施串；sitemap 禁 DTD/实体；HTML 必须含可解析 JSON-LD；`llms.txt` 必须含站点根 URL），再备份到 `prototype/workspace/geo-backups/`、原子替换，并追加 `geo-config-audit.jsonl`。
- **部署**：打包白名单文件 → SSH 到 `boray@192.168.21.208:/var/www/tongxinyuan` → `sudo tar` 解包并修正权限 → `nginx -t` → 公网 GET 校验 16 个端点 → 对 `/a2a/v1` 发一条不创建任务的 `GetTask` POST 探测（预期 `-32001 / TASK_NOT_FOUND`）→ 结果写 `prototype/workspace/geo-deploy-state.json`。日常文件部署不 reload nginx。
- **A2A 路由安装**：首次上线或 nginx 拓扑变化时，把 `deploy/nginx/a2a-location.conf` 安装为受管 snippet，并在 `ai.boraydata.com` 的 HTTPS `server` 块内 `include`；随后执行 `nginx -t` 并 reload 一次。该片段包含 Agent Card 静态 alias、`/a2a-guide`、`/a2a/v1` 反代与 300 秒读超时。
- **可覆盖环境变量**：`OPC_GEO_PUBLIC_BASE`、`OPC_GEO_DEPLOY_HOST`、`OPC_GEO_DEPLOY_DIR`、`OPC_GEO_SSH_KEY`。
- **A2A / worker 环境变量**：`OPC_A2A_WAIT_SEC`（默认 120）、`OPC_A2A_CONTEXT_TTL`（默认 30 天）、`OPC_A2A_CONTEXT_MAX`（默认 20000）、`OPC_QUOTE_WORKSPACE`（隔离队列与状态目录）、`OPC_QUOTE_LIMIT` / `OPC_QUOTE_WINDOW`（默认 10 次 / 3600 秒）。

### 方法论文档

| 文档 | 回答的问题 | 一句话结论 |
| --- | --- | --- |
| [00-系列索引-终端画像与GEO.md](docs/terminal-profile-geo/00-系列索引-终端画像与GEO.md) | 六篇正文怎么读、关键数字与使用限制 | 1–4 对外、5 对内、6 产品化 |
| [从云端画像到终端画像-AI时代个人数据范式迁移调研.md](docs/terminal-profile-geo/从云端画像到终端画像-AI时代个人数据范式迁移调研.md) | 画像的产权、形态、用途怎么变了 | 从「他者推断」到「自我持有 + 可授权披露」 |
| [GEO现状与发展方向-B端应对方案.md](docs/terminal-profile-geo/GEO现状与发展方向-B端应对方案.md) | 品牌怎么被 AI 找到并正确复述 | 先能被检索，再谈写得好；GEO 撞上「检索墙」 |
| [B2A落地方案-商家侧应对手册.md](docs/terminal-profile-geo/B2A落地方案-商家侧应对手册.md) | 商家怎么被 agent 选中并下单 | 发现层人人要做，交易层等平台收敛 |
| [三库分治内容管理规范.md](docs/terminal-profile-geo/三库分治内容管理规范.md) | 怎么保证事实不被营销污染 | 事实库是唯一源，其余两库只引用不复制 |
| [个人知识库GEO化改造方案.md](docs/terminal-profile-geo/个人知识库GEO化改造方案.md) | 自己的库怎么被自己的 AI 用对 | 个人最大的污染源是自己 AI 的产出 |
| [GEO本体化知识库审计与优化服务-汇总.md](docs/terminal-profile-geo/GEO本体化知识库审计与优化服务-汇总.md) | 怎么把机制变成可交付、可验收的服务 | 本体是载体，AUDIT-7 是动作，四铁律是结论底线 |
| [三库分治模板-事实库台账与检查表.xlsx](docs/terminal-profile-geo/附件/三库分治模板-事实库台账与检查表.xlsx) | 事实库台账 + 证据绑定卡 + 三套检查表 | 配套工作簿 |

引用这些文档的数字时注意：外部研究数字与个人库实测数字口径不同，**不可跨库拼接或取均值**；第五篇「71% 悬空链接」是推导值，先复核口径；市场规模存在四套口径（21 / 30 / 48 / 89 亿），不可跨机构拼接；对外材料须保留第六篇的「禁承诺」清单（不保排名、不保首推、不承诺引用提升幅度）。

## 首页版本与 3D 场景

- 访问 `http://<host>:8848/` 默认返回公开落地页 `landing.html`；需要整站回退旧版时，在 systemd drop-in 里设 `OPC_HOME_LEGACY=1` 再 `systemctl restart opc-workbench`，根路径回退旧版控制台，`/app` 仍保留可访问。
- `/app/office`、`/app/meeting` 用 iframe 内嵌 3D 页面：顶层先校验 `/api/session`，iframe 启动成功后 `postMessage` 通知移除加载遮罩；场景内的会议室指示牌也用 `postMessage` 交给 React Router 切换，不再整页刷新或跳到顶层。会话过期由顶层统一跳 `/app/login`。
- 内嵌模式隐藏 3D 页自带的 HUD / 会议记录栏 / 发起会议按钮，避免双层界面；3D 画面铺满 iframe。
- 右侧数据栏接真实接口：办公区读 `/api/state`（员工总数、执行/会议/待命人数、员工状态列表），会议室读 `/api/meeting`（活跃状态、参会人、发言数、最新发言或最近会议结论、历史会议）；两者都订阅 `/api/events` 做增量刷新，并每 10–15s 兜底轮询。
- 独立窗口打开 `/office3d`、`/meeting3d` 仍保留完整 3D 页 UI（含会议记录与「召开选题会」）。
- **加载错误定位与恢复**：3D 页改用绝对 URL 导入 `/vendor/three.module.js`（不再依赖 importmap）；新增启动错误捕获（脚本异常 / Promise 拒绝 / 资源加载失败 / 6 秒模块未执行 / 15 秒未完成 boot），通过 `opc:scene-error` 把真实原因交给顶层，错误面板显示具体原因并提供「重试」「独立窗口打开」。`/favicon.ico` 由服务端返回 SVG，消除 3D 与旧版页面控制台里唯一的 404。头像贴图在两级兜底后仍用纯色纹理，不再留下未处理的 404。

## 样片渲染

`deliverables.py` 按 trace 落盘：`00-index.md`、`01-topic.md`、`02-copy.md`、`03-storyboard.md`、
`04-cover.png`、`05-preview.mp4`、`06-log.md`、`07-data.json`。
`om_render.py` 负责真实出片：逐镜生成 props → MCP-TTS 分段旁白并按实测时长对齐 → Remotion 渲染 →
验收门校验分辨率（1080×1920）、时长与音轨，通过后才登记为正式样片。

## 安全说明

- 未登录访问工作台页面或 3D 区会跳转登录页；根路径落地页与 `/robots.txt`、`/llms.txt`、`/sitemap.xml`、本体、Offer、复检记录保持公开，`/vault/` 交付物链接也公开，便于外部浏览与 agent 读取。
- 账号密码只存放在 Obsidian 凭据文件，仓库内不含任何明文凭据。
- 非回环地址对外提供服务时，建议启用 Basic 鉴权：`OPC_BASIC_USER=... OPC_BASIC_PASS=... ./opc.sh start`。
- GEO 配置与部署仅老板、仅存量公司空间可用；只认白名单文件，白名单外路径不可写、不可传；公开正文保存前拦截内部基础设施串。
- `/api/quote` 与 A2A 提交类技能共用公开免登录入口，默认按来源 IP 限流 10 次/小时；只把商品参数与客户提交的单位/网站/门店/联系方式写入 `prototype/workspace/quote-requests.jsonl`，该文件已 gitignore。
- A2A 不建立账号或用户身份；`requestId` / `contextId` 是高熵访问能力值。日志与公开状态不得返回内部作业号、绝对路径和异常栈。
- 自动 worker 单并发消费队列；参考图 URL 拒绝回环/私网/链路本地地址（防 SSRF），单图 ≤20MB；可用 `OPC_QUOTE_BLOCKLIST=a,b` 拦截提示词；产物与状态文件同样 gitignore。
- `logs/`、`__pycache__/`、`*.log`、`*.pid` 已列入 `.gitignore`，运行日志不入库。

## 验收基线

`prototype/a2a_verify.py` 自动拉起隔离服务，覆盖 Agent Card、版本头、Content-Type 与 Message/Part 校验、事实查询、默认阻塞与立即返回、
`GetTask` 直接返回 `Task` 与 `historyLength`、`ListTasks` 分页/过滤/隔离、幂等取消、Agent Card 文本示例路由、
产物元数据、错误结构和公开状态脱敏。

`prototype/verify.py` 覆盖：18 名 AI 员工编制（名册 19 条含老板）与三项目分布、SSE 实时事件、选题会与冲突投票、审核、
审批门闭环、未审批不得发布、人设串味驳回、trace 可回放、知识归档、日报生成、审批耗时统计。`./opc.sh verify` 会先跑 A2A 隔离回归，通过后再跑业务端到端验收。
