# 本地大模型声明（208 llama.cpp 端点，2026-12-08）

> 用途：给调用方（外部 agent、MCP 客户端、业务脚本）一份**可机器读取 + 可人工核对**的模型能力声明，
> 让调用方在发送请求前自行控制上下文长度，避免超限白烧 CPU 或超时。
>
> 当前口径：引擎 `llama-b13056`，**每请求上下文 64K（65536 tokens，输入+输出共享）**，纯 CPU（`-ngl 0`）。

## 1. 端点与模型标识

| 端点 | `--alias` | LiteLLM 模型名 | 并发槽 | 用途 |
| --- | --- | --- | --- | --- |
| `http://192.168.31.208:8080/v1` | `qwen3.8-flash-next` | `local-qwen3.8-flash` | 1（串行） | OPC MCP 探活 / 默认问答通道 |
| `http://192.168.31.208:8081/v1` | `qwen3-30b-a3b` | `local-qwen30b` | 2（每槽独立） | 并行/备用通道 |
| `http://192.168.31.208:8084/v1` | `qwen3vl-2b` | 未接入 LiteLLM | 1（串行） | 图片理解 / 文档 OCR（见 §7） |
| `http://192.168.31.208:8000/v1` | — | LiteLLM 网关 | — | 统一入口（推荐调用方走这里） |

- 双网段等价：`192.168.31.208` / `192.168.21.208` 为同一台机器。
- 模型文件：`Qwen3-30B-A3B-Instruct-2507-Q4_K_M.gguf`（30.5B 总参、约 3B 激活），量化 **Q4_K_M**。
- 纯 CPU：72 线程、`--numa distribute`、无 GPU；8080 与 8081 常驻两个实例。
- 鉴权：llama-server 本身不校验；经 LiteLLM 需 `Authorization: Bearer <master/virtual key>`。

## 2. 上下文声明（核心元数据）

```json
{
  "model": "qwen3.8-flash-next",
  "context_window": 65536,
  "max_input_tokens": 61440,
  "max_output_tokens": 4096,
  "shared_budget": true,
  "quantization": "Q4_K_M",
  "backend": "llama.cpp b13056, CPU only, -ngl 0, -t 72",
  "slots": 1,
  "native_train_ctx": 262144
}
```

| 字段 | 含义 | 调用方怎么用 |
| --- | --- | --- |
| `context_window` | 单请求 prompt+completion 的总预算（per slot） | 最硬的上限，超过必失败 |
| `max_input_tokens` | 建议输入上限（64K 减去 4K 输出预留） | 拼 prompt 时不要超过它 |
| `max_output_tokens` | 建议 `max_tokens` 上限 | 防止输出把输入挤出窗口 |
| `shared_budget` | 输入与输出共享同一窗口 | `input + max_tokens ≤ 65536` |
| `slots` | 并行槽数 | 8080=1（并发会排队），8081=2 |

> 8081 的 `-c 131072` 是**总池**，`--parallel 2` 平分后每槽仍是 65536；`/v1/models` 报的 `n_ctx` 就是 per-slot 值。

## 3. 如何读取声明（三种途径）

**(a) 推理端（权威，随进程实时反映）**

```bash
curl -s http://192.168.31.208:8080/v1/models | jq '.data[0].meta | {n_ctx, n_ctx_train, ftype}'
# {"n_ctx":65536,"n_ctx_train":262144,"ftype":"Q4_K - Medium"}
```

**(b) LiteLLM 网关（配置声明，`/model/info`）**

```bash
curl -s http://192.168.31.208:8000/model/info \
  -H "Authorization: Bearer $LITELLM_KEY" | jq '.data[] | select(.model_name|startswith("local")) | {model_name, model_info}'
# model_info: {"context_window":65536,"max_output_tokens":4096,"tags":[...]}
```

**(c) OPC MCP（`kb_ping`，供 MCP 客户端直接用）**

```json
{ "ok": true, "checks": { "llm": { "ok": true, "model": "local-qwen3.8-flash",
  "context_window": 65536, "max_output_tokens": 4096 } } }
```

> 注意：`/v1/models` 是运行时真相，LiteLLM 的 `model_info` 与 MCP 的常量是**声明**；运维改 `-c` 后需同步这两处，否则会漂移。

## 4. 调用方控制建议

1. **发送前估算 token**：中文按 1 字 ≈ 1 token、英文按 4 字符 ≈ 1 token 粗估；精确值用 `usage.prompt_tokens` 回填校准。
2. **给输出留空间**：`input + max_tokens ≤ 65536`，建议 `input ≤ 60K` 且 `max_tokens ≤ 4096`。
3. **长文档走分区/归并**：单次 > 32K 时延已到分钟级，优先 map-reduce（分段摘要再合并）而不是硬塞。
4. **超时按长度设**：短问答 60–120s；> 8K 输入至少 600s；不要用 30s 默认值（会被 prefill 拖死）。
5. **超限不要原样重试**：收到 400 `exceed_context_size_error` 说明请求体真实超限，必须缩减后重试。
6. **并发**：打到 8080 的并发会串行排队（单槽），需要并行请走 8081（双槽）或 LiteLLM 分组。

时延估算（生成 64 tokens，实测基准）：

| 输入 tokens | prefill 速度 | 端到端 |
| --- | --- | --- |
| 3,000 | 200–240 t/s | ≈ 15–16 s |
| 5,300 | 210–230 t/s | ≈ 28 s |
| 26,800 | ≈ 110 t/s | ≈ 251 s |
| 56,000（接近上限） | ≈ 85–95 t/s（外推） | ≈ 610–660 s |

> prefill 是主要成本（长上下文占比 97%+）；vLLM 类批处理优化在本机不可用。

## 5. 错误契约

超过 `context_window` 时，llama-server 立即返回 400（不会先跑一半再截断）：

```json
{"error":{"code":400,
  "message":"request (70556 tokens) exceeds the available context size (65536 tokens), try increasing it",
  "type":"exceed_context_size_error",
  "n_prompt_tokens":70556,
  "n_ctx":65536}}
```

- 字段 `n_prompt_tokens` / `n_ctx` 可直接用于提示调用方需要裁掉多少。
- 经 LiteLLM 时错误体可能被包装，但 HTTP 状态仍为 400；**不要**把 400 当成临时故障重试。
- 其他常见状态：503（模型加载中/槽位忙）、超时（客户端设置的 timeout 过短）。

## 6. 实测与变更记录

- 2026-12-08：引擎 `llama-unsloth-b12284` → `llama-b13056`；上下文 `262144` → **65536/槽**。
  - 同 prompt A/B：5.3K 端到端 28.86s → 27.77s；26.8K 277.55s → 250.71s；解码 +36%~+70%。
  - 备份：`qwen3-30b-8080.service.bak-20261208-*`、`run-qwen30b-8081.sh.bak-20261208-*`、`config.yaml.bak-20261208-ctxmetadata`。
- 变更上下文时需同步：systemd ExecStart / 8081 脚本 `-c`、LiteLLM `model_info`、本文档、MCP `config.LLM_CONTEXT_WINDOW`。
- 2026-12-08：新增视觉端点 `qwen3vl-2b`（8084，systemd `qwen3vl-2b-8084.service`），挂入 MetaHub `models(type=VLLM)` 与 KB `vlm_config`。

## 7. 视觉端点（Qwen3-VL 2B，8084）

- 模型：`/opt/mcp/qwen3vl/models/Qwen3VL-2B-Instruct-Q4_K_M.gguf` + `mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf`；引擎同为 `llama-b13056`，纯 CPU `-t 72`、`-ngl 0`、`-c 32768`、单槽。
- 服务：`qwen3vl-2b-8084.service`（208，`0.0.0.0:8084`，已 enable）；别名 `qwen3vl-2b`,输入模态 `text/image/video`，OpenAI 兼容 `/v1/chat/completions`。
- `--image-max-tokens 4096`：图像 token 按约 32×32 px/token 计算，1200×620 图约 730 token；提高上限只影响更大的图，不会凭空增强小字识别。
- 实测（CPU，无并发）：
  - 1200×620 密集中文表格（18/14/12 px，Noto Sans CJK）：逐行 OCR 与专名全部正确，12.5 s / 213 输出 token。
  - 600×600 真实图片：场景/物体/颜色描述到位，底部「谢谢点开这里的你」读对，14.3 s / 296 输出 token。
  - 早期「小字号中文变 □□□□」是**测试图本身**用无 CJK 字体渲染成方块，非模型缺陷；不要据此换 4B。
- MetaHub 接入：`models.id=local-qwen3vl-2b`（type `VLLM`，`base_url=http://192.168.31.208:8084/v1`，`interface_type=openai`），KB `vlm_config.enabled=true` / `model_id=local-qwen3vl-2b`；上传图片生成 `image_ocr` + `image_caption` 两个 chunk，扫描版 PDF 的 `parse_status` / `summary_status` 均 `completed`（原为仅占位 chunk + summary failed）。
- 注意：2B 在长 OCR 输出末尾偶尔多写一行 `No text content`；不影响前面正文，但检索结果里可能看到。需要更稳的 OCR 再考虑 4B 或专用 OCR 模型。
