# CTO 节点台账

> 由 `opsctl` 自动生成于 2026-12-17 09:00:42；权威数据在 `nodes.db`，本文件每次巡检后重写。

## 节点

| 节点 | 主机 | 角色 | SSH 别名 | 备注 |
|---|---|---|---|---|
| comfy-21-157 | 192.168.21.157 | ComfyUI 出图与视频 | comfyui-21-157 | SSH 用户 rpdsql，密钥 opc_comfy_ed25519 |
| gw-21-208 | 192.168.21.208 | nginx 反向代理 / TLS | - | ai.boraydata.com 入口 |
| sup206 | 192.168.21.206 | 应用/媒体/邮件/TTS/ASR | - | 亦为 192.168.31.206（办公网直连） |

## 服务与最近状态

| 节点 | 服务 | 端口 | 协议 | 级别 | 最近状态 | 耗时 | 检查时间 | 说明 |
|---|---|---|---|---|---|---|---|---|
| comfy-21-157 | SSH | 22 | ssh | high | 正常 | 20212ms | 12-17 09:00 | localhost.localdomain /  09:00:22 up 165 days |
| comfy-21-157 | 模型资产 | - | files | high | 正常 | 20218ms | 12-17 09:00 | 权重 7/7 正常 |
| comfy-21-157 | ComfyUI 出图 | 8188 | http | high | 正常 | 13ms | 12-17 09:00 | HTTP 200 |
| comfy-21-157 | ComfyUI 视频 | 8189 | http | high | 正常 | 5ms | 12-17 09:00 | HTTP 200 |
| comfy-21-157 | 出图能力 | - | nodes | high | 正常 | 244ms | 12-17 09:00 | 节点 8/8 就绪 |
| comfy-21-157 | 视频音频能力 | - | nodes | high | 正常 | 212ms | 12-17 09:00 | 节点 8/8 就绪 |
| gw-21-208 | HTTP | 80 | tcp | mid | 正常 | 0ms | 12-17 09:00 | TCP 80 可连 |
| gw-21-208 | HTTPS | 443 | tcp | high | 正常 | 0ms | 12-17 09:00 | TCP 443 可连 |
| gw-21-208 | ai.boraydata.com | 443 | http | high | 正常 | 8ms | 12-17 09:00 | HTTP 200 |
| sup206 | 邮件 MCP | 9100 | mcp | high | 正常 | 5ms | 12-17 09:00 | MCP initialize HTTP 200 |
| sup206 | TTS MCP | 9101 | mcp | high | 正常 | 5ms | 12-17 09:00 | MCP initialize HTTP 200 |
| sup206 | ASR MCP | 9102 | mcp | mid | 正常 | 10ms | 12-17 09:00 | MCP initialize HTTP 200 |
| sup206 | 媒体引擎 | 9200 | http | high | 正常 | 9ms | 12-17 09:00 | HTTP 200 |
| sup206 | 调度服务 | 9120 | http | mid | 正常 | 3ms | 12-17 09:00 | HTTP 200 |
| sup206 | 调度 WS | 9121 | http | low | 正常 | 4ms | 12-17 09:00 | HTTP 426 |
| sup206 | 媒体生成 MCP | 9103 | http | mid | 正常 | 6ms | 12-17 09:00 | HTTP 200 |
| sup206 | workbench | 8848 | http | high | 正常 | 3ms | 12-17 09:00 | HTTP 200 |
| sup206 | hermes-llm-gw | 8642 | tcp | high | 正常 | 0ms | 12-17 09:00 | TCP 8642 可连 |
| sup206 | qwen-asr | 9312 | http | mid | 正常 | 3ms | 12-17 09:00 | HTTP 200 |
| sup206 | qwen-tts | 9311 | http | mid | 正常 | 2ms | 12-17 09:00 | HTTP 200 |
| sup206 | backup-db | - | fresh | high | 异常 | 2ms | 12-17 09:00 | 新鲜 0/1；.last_success:超龄173.4h |
| sup206 | backup-files | - | fresh | mid | 异常 | 0ms | 12-17 09:00 | 新鲜 0/1；.files_success:超龄173.4h |
| sup206 | ports-drift | 0 | ports | mid | 异常 | 32ms | 12-17 09:00 | 未登记 3350,3389,6379,6768,8888,9104,9105,9106,9107,9130,9140,9150；台账有但未监听 8384,18787,18788,22000,32971,33049（白名单 40 / 实际 60） |

## 最近一次巡检

- 时间：2026-12-16 09:00:01
- 结果：2026-12-16 09:00 巡检异常：3/23 项不可用（sup206/backup-db、sup206/backup-files、sup206/ports-drift）
- 报告：/opt/sefs/opc-workbench/ops/reports/20261216-0900.md

## 维护约定

- 新增机器：`opsctl add-node`；新增端口/服务：`opsctl add-svc`。
- 每次增删都会同时更新 `nodes.db` 与本文件，保证 MD 与 SQLite 一致。
- 巡检每日 09:00 由 cron 触发；异常时另出详细报告并通知老板。
