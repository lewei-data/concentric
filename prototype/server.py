#!/usr/bin/env python3
"""OPC 一人公司 · AI 员工工作台 —— Hermes 内核版 (v3)

与 v2 的差异：15 名员工不再由规则拼装文本，而是逐个调用真实 Hermes Agent
（/opt/sefs/hermes/run-hermes.sh -z，模型 deepseek-v4.1-flash），把模型返回的
JSON 结果写入原有类型化总线。规则仅保留“结构性护栏”（人设/素材归属校验），
语义判断交给 reviewer 的模型推理。

运行：python3 prototype/server.py   →  http://127.0.0.1:8848
环境变量：
  OPC_HERMES_CLI     Hermes 启动包装器（默认 /opt/sefs/hermes/run-hermes.sh）
  OPC_HERMES_MODE    hermes | rule（默认 hermes；rule 仅用于离线演示）
  OPC_HERMES_TIMEOUT 单次调用超时秒数（默认 180）
  OPC_HERMES_WORKERS 并发模型调用数（默认 6）
"""

import base64
import concurrent.futures
from pathlib import Path
import hashlib
import hmac
import json
import mimetypes
import os
import queue
import re
import secrets
import io
import shutil
import zipfile
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse
from urllib.request import urlopen as _urlopen, Request as _UrlRequest
from urllib.error import HTTPError as _HTTPError

import video_jobs
import geo_config
import quote_worker

# hermes 本体（config set 等本地子命令用；不经 run-hermes.sh 的 DNS 隔离包装）
# 大模型注册表（llm_models 表）的内置初始条目：仅在表为空时写入，之后以库里/CTO 修改为准
# priority 小者优先；alias 是 hermes 调用时附加的 --model 别名（空=内置默认模型）
# CTO 成本护栏：单轮 trace 累计 / 单次调用 token 上限；金额阈值默认关闭（0=不启用）
# 标定依据（2026-11-07 实测，hermes --usage-file 的 total_including_auxiliary.total_tokens）：
#   单次员工调用（含工具轮次）约 7k–650k；选题阶段约 2.6M；一轮完整编排实测 12.4M（含返工）。
# 默认阈值取 20M / 2M：正常整轮不触发，只拦截真正的失控消耗；可用环境变量按项目收紧。
# 首页默认进入新版 /app；设 OPC_HOME_LEGACY=1 可一键回退到旧版控制台（不改代码、不丢 /app）














# 配置以 Obsidian 为数据源：项目配置 + 员工名册；文件缺失或解析异常时回退内置默认

# 登录凭据放在 Obsidian 公司目录，每次登录实时读取（改文件即生效，不用重启服务）
# 素材库：首页卡片的数据源 + 只读文件发布目录（materials.json 里写相对路径即可）
# 多用户工作区：每个注册用户一个目录（opc.db / materials.json / workspace / 名册）；
# 默认放在 /mnt/sefs/conring/users/<手机号>/，存量数据归属 OWNER_PHONE（默认 18911789286）
# 表头别名 → 内部字段名；列顺序任意，缺列就留空






# =============================================================================
# 多用户：注册（手机号 + 密码 + 校验码）→ 独立工作区 → 按用户 Kernel/过程库
# =============================================================================











# ---------------- 简单校验码（无状态 HMAC 算术题，5 分钟有效） ----------------











# ---------------------------------------------------------------- 内部邮件






# 内容流水线定义（声明式）：阶段顺序/门禁/轮次以 config/pipeline.yaml 为准
import pipeline_defs as PIPE
# ---------------- 模块化拆分后的组合根：功能模块见下列各文件 ----------------
from opc_paths import *  # noqa: F401,F403 —— 路径与运行常量

# 浏览器能直接内嵌展示的类型：这些用 inline 下发，其余（zip/pptx 等）走 attachment
INLINE_MIME = re.compile(r"^(image/|video/|audio/|text/|application/pdf|application/json"
                         r"|application/vnd\.apple\.mpegurl)")

from utils import iso_now, uid, _to_int, _hotkey, _step_view, _iso_shift, _num

# ---------------- 崩溃留痕：HTTP 500 / 后台线程异常一律落盘 ----------------
# 主服务经常被手工启动（stdout 是 socket 而不是 logs/server.log），
# 异常现场不落盘的话，运维页报 500 之后完全无法复盘。
CRASH_LOG = os.path.normpath(os.path.join(BASE_DIR, "..", "logs", "server-crash.log"))
_CRASH_LOCK = threading.Lock()


def log_crash(where, exc=None):
    """写一份异常现场到 logs/server-crash.log，返回 8 位 traceId（同时进 obs 失败点）。"""
    import traceback as _tb
    tid = uuid.uuid4().hex[:8]
    try:
        os.makedirs(os.path.dirname(CRASH_LOG), exist_ok=True)
        with _CRASH_LOCK, open(CRASH_LOG, "a", encoding="utf-8") as f:
            f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} traceId={tid} "
                    f"where={where} pid={os.getpid()} =====\n")
            if exc is not None:
                f.write("".join(_tb.format_exception(type(exc), exc, exc.__traceback__)))
            else:
                f.write("".join(_tb.format_stack()[-8:]))
    except OSError:
        pass
    try:
        obs.log_event(where, exc, level="error", traceId=tid)
    except Exception:                       # noqa: BLE001 —— 留痕本身不能再抛
        pass
    return tid


def _thread_excepthook(args):
    """后台线程炸了也要留证据（默认只会往 stderr 打一行，socket 启动时等于丢失）。"""
    if args.exc_value is None:
        return
    try:
        name = args.thread.name if args.thread else "?"
    except Exception:                       # noqa: BLE001
        name = "?"
    log_crash(f"thread:{name}", args.exc_value)


threading.excepthook = _thread_excepthook


class OpcHTTPServer(ThreadingHTTPServer):
    """HTTP 层兜底：任何没被 handler 捕获的异常都落盘，返回体保持 500 但可追溯。"""

    daemon_threads = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        # 客户端主动断开（刷新、关标签、SSE 取消订阅、浏览器被关闭）在写 socket 时
        # 以 BrokenPipe/ConnectionReset 冒到这里。这是正常事件不是服务故障，
        # 记成 [error] 会污染告警并让 selfcheck 的「近 30 分钟错误」误报。
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        addr = client_address[0] if isinstance(client_address, tuple) else str(client_address)
        log_crash(f"http:{addr}", exc)
        super().handle_error(request, client_address)
from agent_defaults import DEFAULT_AGENT_SPEC, AGENTS_REQUIRED
import company_config as CC
import users as USERS
import org as ORG
import obs
import llm_registry as LREG
import mail as MAILM
from hermes_adapter import HERMES
from deps import *  # noqa: F401,F403 —— 基础设施单例（DBX/ING/DL/WK/OMR/asset_fill/insights/ops_monitor）
from kernel import BusyError
from pool import _kernel_for, _kernel_reset, pool_stats
import sancai as SC
import voice_bridge
import asset_audit
from users import (SESSIONS, SESS_LOCK, SESSION_COOKIE, SESSION_TTL,
                   LOGIN_FAILS, LOGIN_LOCK)




# 制片工厂的 13 类工艺基准：与 OpenMontage pipeline_defs/*.yaml 一一对应。
# 每个工艺一个"车间"（编号 01-13），CCO 按产品选题参考此表做选择并落库 product_crafts。

# ---- 工艺步骤（每个工艺的工序序列与名称都不同，CCO 定工艺时即定格） ----
# 定义源：/opt/sefs/OpenMontage/pipeline_defs/<craft_id>.yaml 的 stages 序列。
# OM 步骤 → 中文工序名（未收录的回退原词）
# OM 步骤 → OPC 流水线阶段（工厂中段）：工位进度按 OPC 阶段的 workshop_steps 映射





# 制片工厂的进/出厂边界（流水线 16 段中只有中段是工厂工序）：
# 进厂 = CCO 审批（工艺决策，在 assessment 内发流水号）；
# 出厂 = 质检审核（review）通过。前段（选题/开工审批）与后段（发布/归档/汇报）在 hermes 调度。














if PIPE.LOAD_NOTE:
    print(f"[boot] 流程定义：{PIPE.LOAD_NOTE}", flush=True)
CC.STAGES = CC.PIPELINE.item_stages    # 对外暴露的内容单状态名，唯一来源是流程定义

# 内置默认编制：18 名 AI 员工（不含老板本人）；owner 名册共 19 条 = 老板 1 + AI 员工 18。
# 话术口径：AI 员工一律 18 人，不含老板；编制表/名册行数才说 19 条（含老板）。用于
# ① owner 名册文件缺失时的回退；② 注册用户的默认编制模板（USERS._user_roster_md）

# 员工编制以 Obsidian 名册为唯一数据源；文件缺失或解析异常时回退上面的内置编制








# =============================================================================
# 组织配置（Web 可编辑）：制度 md / 员工名册 / SOUL / 技能 / 记忆 / config.yaml
# 写入全部走白名单 + 路径校验 + 审计日志（logs/org-changes.jsonl），仅老板可写
# =============================================================================
# key → (相对 VAULT 的路径, 标题, 是否允许编辑)；登录凭据永不开放












































# ---------------- 员工（profile）通道设置：读 config.yaml + 应用通道 ----------------











KERNEL = None  # 延迟绑定，见下方 Kernel












# ---------------- 多用户内核注册表：data_dir → Kernel（惰性创建） ----------------
# 流水线关键员工：用户名册缺任何一个即整份回退默认编制（保证编排可跑）






# 存量数据一次性迁移到 owner 工作区（幂等），然后建 owner 内核 + 全局大模型注册表
USERS._migrate_owner_workspace()
KERNEL = _kernel_for(OWNER_DATA_DIR)
if DBX:
    _st = DBX.store()
    if _st:
        _st.llm_seed(LREG.LLM_DEFAULTS)   # 全局 llm_models 注册表（默认路径库），空表时初始化
# 共享热点消息流：系统定时采集（HN / GitHub / 抖音 / 快手），公用区域全用户可见
FEED_STOP = threading.Event()
try:
    if os.environ.get("OPC_HOTSPOT_FEED", "1") == "1":
        import hotspot_feed
        hotspot_feed.start(interval_sec=1800, stop_event=FEED_STOP)
        print("[feed] 共享热点采集线程已启动（30 分钟一轮）", flush=True)
    else:
        print("[feed] 已按 OPC_HOTSPOT_FEED=0 关闭", flush=True)
except Exception as e:
    print(f"[feed] 采集线程启动失败：{type(e).__name__}: {e}", flush=True)

# 知识库管理：每日凌晨资产盘点（库/表/数据量、产品与工厂产出、素材库与知识库 → 报告落盘 + 邮件老板）
INVENTORY_STOP = threading.Event()
try:
    asset_audit.start(lambda: KERNEL, stop_event=INVENTORY_STOP)
    print(f"[inventory] 每日资产盘点线程已启动（{asset_audit.INVENTORY_AT}）", flush=True)
except Exception as e:
    print(f"[inventory] 盘点线程启动失败：{type(e).__name__}: {e}", flush=True)

# 素材「自动采集」：按用户各自的定时任务跑 hermes 采集 → 输出 users/<手机号>/downloads → CCO 分析出灵感
try:
    import collector
    collector.start(lambda data_dir: _kernel_for(data_dir))
    print("[collect] 自动采集调度线程已启动", flush=True)
except Exception as e:
    collector = None
    print(f"[collect] 自动采集调度启动失败：{type(e).__name__}: {e}", flush=True)


THUMB_DIR = os.path.join(tempfile.gettempdir(), "opc-workbench-thumbs")
THUMB_IMG = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "avif", "tif", "tiff", "heic"}
THUMB_SEM = threading.Semaphore(3)
THUMB_VID = {"mp4", "mov", "webm", "mkv", "avi", "m4v", "flv", "wmv", "mpg", "mpeg", "ts"}


def _ffmpeg_bin():
    """服务以普通用户跑，PATH 里未必有 ffmpeg，按常见位置兜底。"""
    for p in (shutil.which("ffmpeg"), "/home/boray/.local/bin/ffmpeg",
              "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if p and os.path.exists(p):
            return p
    return ""


def _thumb_for(src, width=420):
    """生成并缓存缩略图，返回 jpg 路径；失败返回空串。

    缓存键含大小和修改时间，文件被替换后会自动重算，不用手动清。
    """
    try:
        st = os.stat(src)
    except OSError:
        return ""
    key = hashlib.sha1(f"{src}|{st.st_size}|{st.st_mtime_ns}|{width}".encode()).hexdigest()
    out = os.path.join(THUMB_DIR, key[:2], key + ".jpg")
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    ext = os.path.splitext(src)[1].lower().lstrip(".")
    # 临时名必须保留 .jpg：ffmpeg 靠扩展名推断输出格式，写成 xxx.part 会直接报错
    tmp = out + ".part.jpg"
    # 照片墙一开就是几十个请求，每个都起 ffmpeg 会把机器压垮：排队取闸门，
    # 等太久的那批直接返回空，前端先显示类型图标，下次滚动再补
    if not THUMB_SEM.acquire(timeout=8):
        return ""
    try:
        if ext in THUMB_VID:
            exe = _ffmpeg_bin()
            if not exe:
                return ""
            scale = f"scale='min({width},iw)':-2"
            subprocess.run([exe, "-y", "-loglevel", "error", "-ss", "1", "-i", src,
                            "-frames:v", "1", "-vf", scale, tmp],
                           timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if not (os.path.exists(tmp) and os.path.getsize(tmp)):
                # 1 秒处可能是黑场或还没有关键帧，退到首帧再试一次
                subprocess.run([exe, "-y", "-loglevel", "error", "-i", src,
                                "-frames:v", "1", "-vf", scale, tmp],
                               timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            from PIL import Image
            im = Image.open(src)
            im = im.convert("RGB")
            im.thumbnail((width, width * 3))
            im.save(tmp, "JPEG", quality=82)
        if os.path.exists(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, out)
            return out
    except Exception:
        pass
    finally:
        THUMB_SEM.release()
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return ""


def _dir_sig(path, keep=None):
    """目录快照指纹：看直接子项的名字/大小/时间，用来判断有没有增删改。

    只看一层：浏览页展示的也只有一层，子目录内部变化由进入子目录时的指纹负责。
    keep 给白名单用（个人空间根只认 工具箱/obsidian），免得内部库文件一写就误报刷新。
    """
    h = hashlib.sha1()
    try:
        with os.scandir(path) as it:
            for e in sorted(it, key=lambda x: x.name):
                if e.name.startswith("."):
                    continue
                if keep is not None and e.name not in keep:
                    continue
                try:
                    st = e.stat()
                    h.update(f"{e.name}|{st.st_size}|{st.st_mtime_ns}\n".encode())
                except OSError:
                    h.update(f"{e.name}|?\n".encode())
    except OSError:
        return ""
    return h.hexdigest()


class Handler(BaseHTTPRequestHandler):
    server_version = "OPCWorkbench/3.0-hermes"
    protocol_version = "HTTP/1.1"
    # 单请求体上限：旧实现按 Content-Length 无限 read，超大 body 会把单线程内存打爆
    MAX_BODY = 32 * 1024 * 1024
    # 公开询价/下单入口的轻量限流（进程内，按来源 IP，1 小时窗口）
    QUOTE_LIMIT = int(os.environ.get("OPC_QUOTE_LIMIT", "10"))
    QUOTE_WINDOW = int(os.environ.get("OPC_QUOTE_WINDOW", "3600"))
    _quote_hits = {}
    _quote_lock = threading.Lock()
    QUOTE_PRODUCTS = {
        "image": {
            "name": "在线文生图 / 图生图",
            "price": 0.0,
            "lead": "异步队列，通常 1 个工作日内完成",
            "mode": "async-queue",
        },
        "video": {
            "name": "在线视频生成",
            "price": 0.0,
            "lead": "异步队列，耗时较长，通常 1–2 个工作日，繁忙时顺延",
            "mode": "async-queue",
        },
        "a2a": {
            "name": "A2A 审计报告",
            "price": 0.0,
            "listPrice": 99.99,
            "lead": "1 个工作日",
            "mode": "one-shot",
        },
    }

    def log_message(self, fmt, *args):
        if os.environ.get("OPC_QUIET") != "1":
            super().log_message(fmt, *args)

    def _json(self, obj, code=200, cookie=None):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_body(body)

    def _write_body(self, body):
        """HEAD 请求只发头不发体；GET 正常写。"""
        if getattr(self, "_head_only", False):
            return
        self.wfile.write(body)

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            # 坏长度头：旧实现直接抛 ValueError 穿透到 socketserver，客户端收不到任何响应
            self.close_connection = True
            return {}
        if length <= 0:
            return {}
        if length > self.MAX_BODY:
            # 超限不读；关连接避免残余字节污染 keep-alive 的下一个请求
            self.close_connection = True
            return {}
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return {}

    def _require_auth(self):
        """非回环来源必须携带 Basic 凭据；本机访问免登录（验收脚本、调试不受影响）。

        MCP 生成产物下载用同一把个人 key 自带鉴权，不走 Basic/网页会话，豁免。
        """
        if not AUTH_USER or self.client_address[0] in LOOPBACK:
            return True
        try:
            remote_path = unquote(urlparse(self.path).path).rstrip("/")
            # 这两类端点自己校验 MCP 个人 key / 签名参数，不走 Basic
            if (remote_path.startswith("/api/mcp/file/")
                    or remote_path.startswith("/api/video/jobs")):
                return True
        except Exception:
            pass
        header = self.headers.get("Authorization") or ""
        if header.startswith("Basic "):
            try:
                raw = base64.b64decode(header[6:].strip()).decode("utf-8")
            except Exception:
                raw = ""
            user, _, pwd = raw.partition(":")
            if hmac.compare_digest(user, AUTH_USER) and hmac.compare_digest(pwd, AUTH_PASS):
                return True
        body = b'{"error":"unauthorized"}'
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="同心元", charset="UTF-8"')
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        return False

    def _mcp_credential_phone(self):
        """解析 MCP 个人 key（X-Mail-Agent / Bearer / ?key=）或 session_token，返回手机号。

        与 MCP 工具共用同一把 key，不另设凭据；两种形态分别查 mcp/data/opc.db 的
        api_keys（sha256('opc-personal:'+key)）与 sessions 表。
        """
        raw = (self.headers.get("X-Mail-Agent")
               or self.headers.get("X-OPC-Token")
               or "").strip()
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            raw = raw or auth[7:].strip()
        if not raw:
            raw = (parse_qs(urlparse(self.path).query).get("key") or [""])[0].strip()
        if not raw:
            return ""
        try:
            import sqlite3
            db_path = os.environ.get("OPC_MCP_DB", "/opt/sefs/opc-workbench/mcp/data/opc.db")
            if not os.path.isfile(db_path):
                return ""
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
            try:
                digest = hashlib.sha256(("opc-personal:" + raw).encode("utf-8")).hexdigest()
                row = con.execute(
                    "SELECT phone FROM api_keys WHERE key_hash=? AND revoked=0 AND enabled=1 "
                    "AND (expires_at IS NULL OR expires_at>?)", (digest, time.time())).fetchone()
                if row:
                    return str(row[0])
                row = con.execute(
                    "SELECT phone FROM sessions WHERE token=? AND expires_at>?",
                    (raw, time.time())).fetchone()
                return str(row[0]) if row else ""
            finally:
                con.close()
        except Exception:
            return ""

    def _video_actor(self):
        """远程视频作业的调用方：网页会话用户，或同一把 MCP 个人 key 的手机号。"""
        user = self._session_user()
        if user and user.get("phone"):
            return str(user["phone"])
        return self._mcp_credential_phone()

    def _mcp_generated_file(self, file_key):
        """按 file_key + 同一把 MCP key 下发生成产物（支持 Range，禁止路径穿越）。"""
        file_key = str(file_key or "").strip().strip("/")
        if not re.fullmatch(r"[A-Za-z0-9]{16,64}", file_key):
            return self._json({"ok": False, "error": "file_key 格式不合法"}, 400)
        phone = self._mcp_credential_phone()
        if not phone:
            return self._json({"ok": False, "error": "需要 MCP 个人 key：X-Mail-Agent 或 Bearer session_token"}, 401)
        try:
            import sqlite3
            db_path = os.environ.get("OPC_MCP_DB", "/opt/sefs/opc-workbench/mcp/data/opc.db")
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
            con.row_factory = sqlite3.Row
            try:
                row = con.execute(
                    "SELECT phone, path, filename, mime FROM generated_files "
                    "WHERE file_key=? AND phone=?", (file_key, phone)).fetchone()
            finally:
                con.close()
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": f"读取产物登记失败：{type(e).__name__}: {e}"}, 500)
        # 个人产物未命中：回退到全局共享的员工照片（file_key 为 sp 前缀，任意有效 key 可下载）
        shared = None
        if not row and file_key.startswith("sp"):
            try:
                mcp_root = os.environ.get("OPC_MCP_ROOT", "/opt/sefs/opc-workbench/mcp")
                if mcp_root not in sys.path:
                    sys.path.insert(0, mcp_root)
                from opc_mcp.staff_photos import resolve as resolve_staff_photo
                shared = resolve_staff_photo(file_key)
            except Exception:
                shared = None
        if shared:
            full, ctype, _kind = shared
        else:
            if not row:
                return self._json({"ok": False, "error": "file_key 不存在或不属于当前用户"}, 404)
            user_root = os.environ.get("OPC_USER_ROOT", USERS_DIR)
            allowed = os.path.realpath(os.path.join(user_root, phone, "mcp"))
            full = os.path.realpath(str(row["path"] or ""))
            if not full.startswith(allowed + os.sep) or not os.path.isfile(full):
                return self._json({"ok": False, "error": "产物文件不存在或已过期"}, 404)
            ctype = str(row["mime"] or "") or None
        full = os.path.realpath(str(full))
        if not os.path.isfile(full):
            return self._json({"ok": False, "error": "文件不存在或已过期"}, 404)
        return self._serve_media(full, ctype)

    # ---------- 登录会话 ----------
    def _cookie_token(self):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == SESSION_COOKIE:
                return v
        return ""

    def _session_user(self):
        tok = self._cookie_token()
        if not tok:
            return None
        now = time.time()
        with SESS_LOCK:
            rec = SESSIONS.get(tok)
            if not rec:
                return None
            if rec["exp"] < now:
                SESSIONS.pop(tok, None)
                return None
            return dict(rec["user"])

    def _kernel(self):
        """当前会话用户工作区的内核（未登录/兜底 → owner 存量空间）。"""
        user = self._session_user() or {}
        return _kernel_for(str(user.get("dataDir") or OWNER_DATA_DIR))

    def _owner_tenant(self):
        """存量公司空间（老板/员工）才能动共享资源：组织配置、全局模型注册表等。"""
        user = self._session_user() or {}
        return user.get("tenant") == "owner"

    def _owner_only(self):
        """统一消息只对老板开放：其他角色 403。"""
        user = self._session_user() or {}
        if "老板" in str(user.get("role") or ""):
            return True
        self._json({"ok": False, "error": "forbidden"}, 403)
        return False

    def _need_login(self, path):
        """未登录：API 回 401，页面 302 到登录页（带 next 回跳地址）。"""
        if self._session_user():
            return True
        if path.startswith("/api/"):
            self._json({"error": "unauthorized", "login": "/login"}, 401)
            return False
        nxt = quote(self.path if self.path.startswith("/") else "/")
        self.send_response(302)
        self.send_header("Location", f"/login?next={nxt}")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def _register(self, body):
        """注册：手机号 + 密码 + 简单校验码 → 独立工作区 → 自动登录。"""
        ip = self.client_address[0]
        now = time.time()
        with LOGIN_LOCK:
            fails, until = LOGIN_FAILS.get(f"reg:{ip}", [0, 0])
        if until > now:
            return self._json({"ok": False, "error": f"尝试过于频繁，请 {int(until - now)} 秒后再试"}, 429)

        phone = re.sub(r"\D", "", str(body.get("phone") or ""))
        password = str(body.get("password") or "")
        answer = str(body.get("captcha") or body.get("captchaAnswer") or "")
        token = str(body.get("captchaToken") or "")
        if not re.fullmatch(r"1[3-9]\d{9}", phone):
            return self._json({"ok": False, "error": "手机号格式不正确（11 位，1 开头）"}, 400)
        if len(password) < 6:
            return self._json({"ok": False, "error": "密码至少 6 位"}, 400)
        if not USERS._captcha_verify(token, answer):
            with LOGIN_LOCK:
                f2 = fails + 1
                LOGIN_FAILS[f"reg:{ip}"] = [f2, now + 300 if f2 >= 5 else 0]
            return self._json({"ok": False, "error": "校验码不正确或已过期，请刷新后重试"}, 400)

        if USERS._user_get(phone):
            return self._json({"ok": False, "error": "该手机号已注册，请直接登录"}, 409)
        if phone == OWNER_PHONE:
            return self._json({"ok": False, "error": "该手机号不可注册"}, 400)
        row = USERS._user_create(phone, password)
        if not row:
            return self._json({"ok": False, "error": "注册失败，请稍后重试"}, 500)
        with LOGIN_LOCK:
            LOGIN_FAILS.pop(f"reg:{ip}", None)
        # 注册即登录，直接进入自己的工作空间
        user = {"id": phone, "role": "老板", "avatar": "", "email": "", "name": phone,
                "phone": phone, "dataDir": row["data_dir"], "tenant": "self"}
        tok = secrets.token_urlsafe(32)
        with SESS_LOCK:
            SESSIONS[tok] = {"user": user, "exp": now + SESSION_TTL}
        USERS.session_save(tok, user, now + SESSION_TTL)
        USERS.private_token(user.get("dataDir"), create=True)
        return self._json({"ok": True, "user": user},
                          cookie=f"{SESSION_COOKIE}={tok}; Path=/; HttpOnly; SameSite=Lax; "
                                 f"Max-Age={SESSION_TTL}")

    def _login(self, body):
        ip = self.client_address[0]
        now = time.time()
        with LOGIN_LOCK:
            fails, until = LOGIN_FAILS.get(ip, [0, 0])
        if until > now:
            return self._json({"ok": False, "error": f"失败次数过多，请 {int(until - now)} 秒后再试"}, 429)

        users = USERS.load_credentials()
        if not users:
            print(f"[auth] 登录失败：凭据文件缺失或没有密码字段 {CRED_FILE}", flush=True)
            return self._json({"ok": False, "error": "服务端未配置登录账号（见 Obsidian 公司/登录凭据.md）"}, 503)

        account = str(body.get("account") or body.get("user") or "").strip()
        pwd = str(body.get("password") or "")
        # 1) 注册用户（users.db，pbkdf2）优先；2) Obsidian 凭据（存量员工）兜底
        reg = USERS._user_get(account) if re.fullmatch(r"1[3-9]\d{9}", account) else None
        if reg and reg.get("password_hash"):
            if not hmac.compare_digest(USERS._hash_password(pwd, reg["salt"]),
                                       reg["password_hash"]):
                with LOGIN_LOCK:
                    f2 = fails + 1
                    LOGIN_FAILS[ip] = [f2, now + 60 if f2 >= 5 else 0]
                return self._json({"ok": False, "error": "账号或密码不正确"}, 401)
            with LOGIN_LOCK:
                LOGIN_FAILS.pop(ip, None)
            user = {"id": reg["phone"], "role": "老板",
                    "name": (reg["name"] or reg["phone"]),
                    "email": reg["email"] or "",
                    "avatar": "/api/account/avatar" if reg["avatar"] else "",
                    "phone": reg["phone"], "dataDir": reg["data_dir"], "tenant": "self"}
            tok = secrets.token_urlsafe(32)
            with SESS_LOCK:
                SESSIONS[tok] = {"user": user, "exp": now + SESSION_TTL}
            USERS.session_save(tok, user, now + SESSION_TTL)
            USERS.private_token(user.get("dataDir"), create=True)
            print(f"[auth] 注册用户登录成功 {ip} → {reg['phone']}", flush=True)
            return self._json({"ok": True, "user": user},
                              cookie=f"{SESSION_COOKIE}={tok}; Path=/; HttpOnly; SameSite=Lax; "
                                     f"Max-Age={SESSION_TTL}")
        u = USERS.find_user(account)
        if not u or not hmac.compare_digest(pwd, u["password"]):
            with LOGIN_LOCK:
                f2 = fails + 1
                LOGIN_FAILS[ip] = [f2, now + 60 if f2 >= 5 else 0]
            print(f"[auth] 登录失败 {ip} 第 {f2} 次（账号 {account or '空'}）", flush=True)
            return self._json({"ok": False, "error": "账号或密码不正确"}, 401)

        with LOGIN_LOCK:
            LOGIN_FAILS.pop(ip, None)
        role = u["role"]
        avatar = u["avatar"]
        if avatar and not avatar.startswith("/"):
            avatar = ""
        if not avatar and role == "老板":
            avatar = "/avatars/boss.png"
        user = {"id": "boss" if role == "老板" else "staff",
                "role": role, "avatar": avatar, "name": u["user"],
                "phone": (u.get("phone") or "").strip(),
                "dataDir": OWNER_DATA_DIR, "tenant": "owner"}
        tok = secrets.token_urlsafe(32)
        with SESS_LOCK:
            expired = [t for t, r in SESSIONS.items() if r["exp"] < now]
            for t in expired:
                SESSIONS.pop(t, None)
            SESSIONS[tok] = {"user": user, "exp": now + SESSION_TTL}
        USERS.session_save(tok, user, now + SESSION_TTL)
        USERS.private_token(user.get("dataDir"), create=True)
        cookie = f"{SESSION_COOKIE}={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}"
        print(f"[auth] 登录成功 {ip} → {user['name']}", flush=True)
        return self._json({"ok": True, "user": user}, cookie=cookie)

    def _org_save(self, path, body, user):
        """组织配置写入：白名单 + 路径校验 + 审计；返回 applied=immediate|restart。"""
        try:
            if path == "/api/org/reload":
                info = self._kernel().reload_config()
                ORG._org_audit(user, "config.reload", "公司/员工名册.md", str(info))
                return self._json({"ok": True, "applied": "immediate", **info})
            if path == "/api/org/policy":
                key = str(body.get("key") or "")
                if key not in ORG.POLICY_FILES:
                    return self._json({"ok": False, "error": "未知制度文件"}, 404)
                rel, title, editable = ORG.POLICY_FILES[key]
                if not editable:
                    return self._json({"ok": False, "error": f"{title} 为只读视图"}, 403)
                content = str(body.get("content") or "")
                if not content.strip():
                    return self._json({"ok": False, "error": "内容为空，拒绝写入"}, 400)
                ORG._org_write(os.path.join(VAULT, rel), content, expect_prefix=VAULT)
                ORG._org_audit(user, "policy.save", rel, f"{len(content)} chars")
                return self._json({"ok": True, "applied": "immediate", "key": key,
                                   "path": rel, "bytes": len(content.encode('utf-8'))})
            parts = [p for p in path[len("/api/org/agent/"):].split("/") if p]
            if not parts:
                return self._json({"ok": False, "error": "缺少员工 ID"}, 400)
            aid = parts[0]
            if len(parts) == 1:
                name, role, pid, tools, scope, project_label = ORG._org_update_roster(aid, body)
                tone = ORG._org_tone(pid)
                soul = ORG._org_sync_soul(aid, name, role, project_label, tone)
                ORG._org_sync_org_table(aid, name, role, project_label, tone, tools)
                info = self._kernel().reload_config()
                ORG._org_audit(user, "agent.update", aid,
                           f"{name}/{role}/{project_label}/{scope}/{','.join(tools)} soul={soul}")
                return self._json({"ok": True, "applied": "immediate", "soulSynced": soul,
                                   "agent": ORG._org_agent_detail(aid), "reload": info})
            action = parts[1]
            pdir = ORG._org_profile_dir(aid)
            if action == "soul":
                content = str(body.get("content") or "")
                if not content.strip():
                    return self._json({"ok": False, "error": "SOUL 内容为空"}, 400)
                ORG._org_write(os.path.join(pdir, "SOUL.md"), content, expect_prefix=pdir)
                ORG._org_audit(user, "soul.save", aid, f"{len(content)} chars")
                return self._json({"ok": True, "applied": "immediate", "path": "SOUL.md"})
            if action == "memory":
                mem_dir = os.path.join(pdir, "memories")
                changed = []
                for key, fname in (("memory", "MEMORY.md"), ("user", "USER.md")):
                    if key in body:
                        content = str(body.get(key) or "")
                        ORG._org_write(os.path.join(mem_dir, fname), content, expect_prefix=pdir)
                        changed.append(f"{fname}:{len(content)}")
                        ORG._org_audit(user, "memory.save", f"{aid}/{fname}", f"{len(content)} chars")
                if not changed:
                    return self._json({"ok": False, "error": "没有提供 memory 或 user"}, 400)
                return self._json({"ok": True, "applied": "immediate", "changed": changed})
            if action == "skill":
                name = str(body.get("name") or "")
                if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,40}", name):
                    return self._json({"ok": False, "error": "技能名只能用小写字母/数字/-/_（2-41 位）"}, 400)
                content = str(body.get("content") or "")
                if not content.strip():
                    return self._json({"ok": False, "error": "技能内容为空"}, 400)
                target = os.path.join(pdir, "skills", name, "SKILL.md")
                for rel, _cat, nm in ORG._org_skill_paths(pdir):
                    if nm == name:
                        target = os.path.join(pdir, "skills", rel, "SKILL.md")
                        break
                ORG._org_write(target, content, expect_prefix=pdir)
                ORG._org_audit(user, "skill.save", f"{aid}/{name}", f"{len(content)} chars")
                return self._json({"ok": True, "applied": "immediate", "name": name})
            if action == "config":
                content = str(body.get("content") or "")
                ORG._org_validate_config(content)
                ORG._org_write(os.path.join(pdir, "config.yaml"), content, expect_prefix=pdir)
                ORG._org_audit(user, "config.save", f"{aid}/config.yaml", f"{len(content)} chars")
                return self._json({"ok": True, "applied": "next-call",
                                   "note": "config.yaml 已保存；Hermes 每次 -z 调用都会重读，无需重启服务"})
            return self._json({"ok": False, "error": "not found"}, 404)
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:
            return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    def log_message(self, fmt, *args):
        print(f"[http] {self.address_string()} {fmt % args}", flush=True)

    def _strip_proxy_prefix(self):
        """公网经 /workbench 反代：nginx 通常已经把前缀去掉，这里再兜一次，
        保证 /workbench/private/...、/workbench/api/... 直连 8848 也能命中。"""
        p = urlparse(self.path).path
        if p == "/workbench" or p.startswith("/workbench/"):
            self.path = self.path[len("/workbench"):] or "/"

    def do_HEAD(self):
        """HEAD 复用 GET 路由，但不写响应体；供健康检查与静态资源探测使用。"""
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def do_OPTIONS(self):
        """A2A / 公开下单的 CORS 预检；不写入任何业务状态。"""
        self._strip_proxy_prefix()
        path = unquote(urlparse(self.path).path)
        if path not in ("/a2a", "/a2a/v1", "/api/quote"):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, A2A-Version, A2A-Extensions, Authorization")
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._strip_proxy_prefix()
        path = unquote(urlparse(self.path).path)
        if path != "/":
            path = path.rstrip("/")   # 允许 /office3d/ 或 /office3d%2F 这类结尾带斜杠的访问
        if not self._require_auth():
            return
        # GEO / A2A 可见性中枢：独立工程 MetaHubGeo，同源反代复用登录态
        if path == "/geohub" or path.startswith("/geohub/"):
            return self._proxy_geohub()
        # 登录页、登录信息、会话查询：未登录也可访问
        if path in ("/login", "/login.html"):
            return self._static("login.html", "text/html; charset=utf-8")
        if path == "/api/logininfo":
            users = USERS.load_credentials()
            return self._json({"ok": True, "ready": bool(users), "file": "公司/登录凭据.md"})
        if path == "/api/captcha":
            return self._json({"ok": True, **USERS._captcha_issue()})
        if path == "/api/session":
            user = self._session_user()
            if not user:
                return self._json({"ok": False, "login": "/login"}, 401)
            return self._json({"ok": True, "user": user})
        # 健康检查公开可查，按访问方式协商：
        #   浏览器页面（Accept 含 text/html）→ health.html 可视化页（风格同落地页）
        #   API/CLI（含 ?format=json 覆盖）→ 精简 JSON，仅 ok / version / time
        if path == "/api/health":
            fmt = (parse_qs(urlparse(self.path).query).get("format") or [""])[0]
            wants_html = "text/html" in (self.headers.get("Accept") or "") and fmt != "json"
            if wants_html:
                return self._health_page()
            return self._json({"ok": True, "version": "3.0", "time": iso_now()})
        # A2A Agent Card：公开发现文件（v1.0 约定在 /.well-known/agent-card.json）
        if path in ("/.well-known/agent-card.json", "/.well-known/agent.json",
                    "/agent-card.json"):
            return self._static("agent-card.json", "application/json; charset=utf-8")
        # 根路径下发「同心元 · A2A 服务体系」落地页（公开）；OPC_HOME_LEGACY=1 时
        # 放行走后面的旧版控制台分支，/app 新版工作台入口不受影响
        if path == "/" and not HOME_LEGACY:
            return self._static("landing.html", "text/html; charset=utf-8")
        # 行业案例独立页（公开）；与首页同一套视觉，首页只保留摘要与入口
        if path in ("/cases", "/cases/"):
            return self._static("cases.html", "text/html; charset=utf-8")
        # agent 检索基础设施：公开、只读、纯文本/XML；放在登录拦截之前。
        # 口径见 robots.txt / llms.txt 文件内注释与终端画像与GEO 调研系列。
        _agent_files = {
            "/robots.txt": ("robots.txt", "text/plain; charset=utf-8"),
            "/llms.txt": ("llms.txt", "text/plain; charset=utf-8"),
            "/sitemap.xml": ("sitemap.xml", "application/xml; charset=utf-8"),
            "/ontology.ttl": ("ontology.ttl", "text/turtle; charset=utf-8"),
            "/ontology-shacl.ttl": ("ontology-shacl.ttl", "text/turtle; charset=utf-8"),
            "/audit-log.txt": ("audit-log.txt", "text/plain; charset=utf-8"),
            "/offer.json": ("offer.json", "application/json; charset=utf-8"),
        }
        if path in _agent_files:
            rel, ctype = _agent_files[path]
            return self._static(rel, ctype)
        # 公开询价/下单页：对 Agent 与人类都返回 200，不要求登录
        if path == "/quote":
            return self._static("quote.html", "text/html; charset=utf-8")
        # 公开交付物：只允许 /quote-assets/<requestId>/<file>，由 worker 写入
        if path.startswith("/quote-assets/"):
            full = quote_worker.asset_file(path)
            if not full:
                return self._json({"error": "not found"}, 404)
            return self._serve_media(full)
        # 公开下单状态查询：不返回作业 ID、绝对路径或内部错误
        if path == "/api/quote/status":
            rid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
            out = quote_worker.status_for(rid)
            if not out:
                return self._json({"ok": False, "error": "unknown requestId"}, 404)
            return self._json(out)
        # 静态资源与交付物不拦登录（交付链接要能在外部浏览器直接打开）
        # 旧版控制台 / 登录页 / 3D 页未显式声明 icon，浏览器会请求 /favicon.ico；
        # 以前返回 404，控制台出现「Failed to load resource」被误判为 3D 加载失败。
        if path == "/favicon.ico":
            icon = (
                b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">'
                b'<circle cx="20" cy="20" r="19" fill="#2f6fed"/>'
                b'<circle cx="20" cy="20" r="13.5" fill="none" stroke="#fff" stroke-width="1.6" opacity=".7"/>'
                b'<circle cx="20" cy="20" r="8.5" fill="none" stroke="#fff" stroke-width="2"/>'
                b'<circle cx="20" cy="20" r="3.2" fill="#fff"/></svg>'
            )
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(icon)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self._write_body(icon)
            return
        if path == "/vendor/three.module.js":
            return self._static("vendor/three.module.js", "application/javascript; charset=utf-8")
        if path.startswith("/avatars/"):
            name = path[len("/avatars/"):]
            if not re.fullmatch(r"[a-z_]+\.png", name):
                return self._json({"error": "not found"}, 404)
            return self._static(os.path.join("assets", "avatars", name), "image/png")
        if path.startswith("/faces/"):
            name = path[len("/faces/"):]
            if not re.fullmatch(r"[a-z_]+\.png", name):
                return self._json({"error": "not found"}, 404)
            return self._static(os.path.join("assets", "faces", name), "image/png")
        if path.startswith("/vault/"):
            return self._vault(path[len("/vault/"):])
        # 对外发布目录：web/public 下挂的软链（downloads → conring/downloads）
        if path.startswith("/downloads/"):
            return self._public_file(path)
        # 个人空间（工具箱 / obsidian）：URL 带手机号但身份只认会话，绝不能像 /vault 那样免登录
        if path.startswith("/private/"):
            return self._private_file(path[len("/private/"):])
        if path.startswith("/my-obsidian/"):
            return self._my_obsidian_file(path[len("/my-obsidian/"):])
        # 新版前端（Refine）外壳与构建资源公开：页面本身不含数据，数据接口仍在 /api 层鉴权
        # 带内容哈希的 JS/CSS 用长缓存，其余（含 index.html）每次校验，避免发版后拿到旧壳
        if path.startswith("/app/assets/"):
            return self._web_dist(path[len("/app/"):], immutable=True)
        if path == "/app/legacy":
            self.send_response(302)
            self.send_header("Location", "/legacy")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/app":
            return self._web_dist("index.html")
        if path.startswith("/app/"):
            return self._web_dist(path[len("/app/"):])
        # MCP 生成产物（tts/image）取回：用生成时的同一把个人 key 鉴权，不设第二套 token
        if path.startswith("/api/mcp/file/"):
            return self._mcp_generated_file(path[len("/api/mcp/file/"):])
        # 素材库文件只读发布（可外部浏览器直接打开，与交付链接同口径不拦登录）
        if path.startswith("/materials/"):
            return self._material(path[len("/materials/"):])
        if path == "/api/materials":
            return self._json(self._materials_index())
        if path == "/api/materials/mcp":
            # MCP client 上传的素材在独立库里，只按当前会话手机号放行
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._materials_mcp_index())
        if path == "/api/materials/browse":
            # 两个互不相通的根：published=服务端发布目录，vault=Obsidian 素材目录
            # 会暴露真实目录结构，比静态发布更敏感，要求登录会话
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._materials_browse(urlparse(self.path).query))
        if path == "/api/materials/watch":
            # 长轮询，同样要求登录：私有目录的变动不能对外泄露
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._materials_watch(urlparse(self.path).query))
        if path == "/api/materials/thumb":
            # 照片墙一次要铺几十上百张，必须走缩略图：原图常见 2000px+，直接甩会把带宽吃满
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._materials_thumb(urlparse(self.path).query)
        # ---------- 素材「自动采集」：个人定时采集任务 ----------
        if path == "/api/collect/tasks":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._collect_tasks_get())
        if path == "/api/collect/runs":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._collect_runs(urlparse(self.path).query))
        if path == "/api/collect/ideas":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._collect_ideas(urlparse(self.path).query))
        # 音色表 / 克隆音色试听（会暴露 media-engine 的音色配置，要求登录）
        if path == "/api/toolbox/voices":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            try:
                return self._json({"ok": True, **self._kernel().toolbox_voices()})
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/toolbox/voice/ref":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            try:
                vid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
                return self._send_audio(self._kernel().toolbox_voice_ref(vid))
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/toolbox/voice/profile":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            try:
                vid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
                return self._json({"ok": True, **self._kernel().toolbox_voice_profile(vid)})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        # 工具箱：渠道规格 + 手工任务列表（会触发模型出图出片，要求登录）
        if path in ("/api/toolbox/channels", "/api/toolbox/jobs"):
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            try:
                kern = self._kernel()
                if path == "/api/toolbox/channels":
                    return self._json({"ok": True, **kern.toolbox_channels()})
                try:
                    lim = int((parse_qs(urlparse(self.path).query).get("limit") or ["40"])[0])
                except (TypeError, ValueError):
                    lim = 40
                return self._json({"ok": True, "items": kern.toolbox_jobs(lim)})
            except Exception as e:  # noqa: BLE001 - 直接把原因给前端
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        # 远程视频作业：会话或 MCP 个人 key 可读；/media 分支靠 URL 签名自鉴权
        if path.startswith("/api/video/jobs"):
            parts = path.strip("/").split("/")
            if len(parts) == 5 and parts[4] == "media":
                qs = parse_qs(urlparse(self.path).query)
                if not video_jobs.verify_url(parts[3], (qs.get("exp") or [""])[0],
                                             (qs.get("sig") or [""])[0]):
                    return self._json({"ok": False, "error": "链接无效或已过期"}, 403)
                found = self._kernel().video_media_file(parts[3])
                if not found:
                    return self._json({"ok": False, "error": "成片不存在或尚未生成"}, 404)
                full, ctype = found
                return self._serve_media(full, ctype)
            actor = self._video_actor()
            if not actor:
                return self._json({"ok": False, "error": "需要登录或 MCP 个人 key"}, 401)
            try:
                kern = self._kernel()
                if len(parts) == 3:
                    return self._json({"ok": True, "items": kern.video_recent(actor, 30)})
                if len(parts) == 4:
                    return self._json({"ok": True, **kern.video_status(parts[3], actor)})
                if len(parts) == 5 and parts[4] == "result":
                    return self._json({"ok": True, **kern.video_result(parts[3], actor)})
            except KeyError:
                return self._json({"ok": False, "error": "作业不存在"}, 404)
            except PermissionError as e:
                return self._json({"ok": False, "error": str(e)}, 403)
            except FileNotFoundError as e:
                return self._json({"ok": False, "error": str(e)}, 409)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": False, "error": "not found"}, 404)
        # 资产盘点日报：读最近一次自动/手动盘点的落盘报告（老板可见）
        if path == "/api/asset/inventory/latest":
            if not self._owner_only():
                return
            fp = os.path.join(asset_audit.REPORT_DIR, "最新.md")
            if not os.path.exists(fp):
                return self._json({"ok": False, "error": "尚无盘点报告"}, 404)
            try:
                with open(fp, encoding="utf-8") as f:
                    text = f.read()
            except OSError as e:
                return self._json({"ok": False, "error": str(e)}, 500)
            return self._json({"ok": True, "path": fp, "at": iso_now(),
                               "markdown": text})
        # 其余页面与接口一律要求登录
        if not self._need_login(path):
            return
        # /legacy 始终可用：新版顶栏与 /app/legacy 用它回退旧控制台
        if path in ("/", "/legacy", "/index.html"):
            return self._index()
        if path in ("/office3d", "/office3d.html"):
            return self._static("office3d.html", "text/html; charset=utf-8")
        if path in ("/meeting3d", "/meeting3d.html"):
            return self._static("meeting3d.html", "text/html; charset=utf-8")
        if path == "/api/meeting":
            return self._json(self._kernel().meeting_payload())
        if path.startswith("/api/meeting/"):
            rec = self._kernel().meeting_detail(path.rsplit("/", 1)[-1])
            return self._json(rec) if rec else self._json({"error": "meeting not found"}, 404)
        if path == "/api/knowledge":
            return self._json(self._kernel().knowledge_page(urlparse(self.path).query))
        if path == "/api/knowledge/categories":
            return self._json(self._kernel().knowledge_categories())
        if path == "/api/knowledge/relations":
            return self._json(self._kernel().knowledge_relations())
        if path == "/api/knowledge/brief":
            # 提问前的图谱简报：与内核注入同一套打分，前端可先看命中了什么
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0]
            return self._json({"ok": True, "q": q, "brief": self._kernel().kb_brief(q)})
        if path == "/api/directives":
            # C4：老板指令台账（原文/来源/生效范围/确认人），按 trace 可回指到具体交付
            qs = parse_qs(urlparse(self.path).query)
            limit = (qs.get("limit") or ["100"])[0]
            trace = (qs.get("trace") or [""])[0]
            return self._json({"ok": True,
                               "directives": self._kernel().directives_view(limit=limit, trace=trace)})
        if path == "/api/sancai":
            # 双维口径：8 显性（5 行 + 3 才）/ 7 隐性（生克乘侮…）+ 各对象的三才分布
            return self._json(self._sancai_overview())
        if path == "/api/knowledge/assets":
            return self._json(self._knowledge_assets_view(urlparse(self.path).query))
        if path == "/api/knowledge/questions":
            return self._json(self._knowledge_questions_view(urlparse(self.path).query))
        if path.startswith("/api/knowledge/"):
            rec = self._kernel().knowledge_detail(path.rsplit("/", 1)[-1])
            return self._json(rec) if rec else self._json({"error": "knowledge not found"}, 404)
        # ---------- 作品档案（交付物统一管理：名称 + 时间 + 处理流程） ----------
        if path == "/api/works":
            if WK is None:
                return self._json({"ok": False, "error": "作品档案模块未加载"}, 500)
            with self._kernel().lock:
                approvals = list(self._kernel().approvals)
            idx = self._kernel()._factory_works_index()
            factory, step_status = idx if idx else (None, None)
            return self._json(WK.page(parse_qs(urlparse(self.path).query), approvals,
                                      factory=factory, step_status=step_status,
                                      db=self._kernel().db))
        if path.startswith("/api/works/"):
            if WK is None:
                return self._json({"ok": False, "error": "作品档案模块未加载"}, 500)
            with self._kernel().lock:
                approvals = list(self._kernel().approvals)
            idx = self._kernel()._factory_works_index()
            factory, step_status = idx if idx else (None, None)
            rec = WK.detail(path[len("/api/works/"):], approvals,
                            factory=factory, step_status=step_status,
                            db=self._kernel().db)
            return self._json(rec) if rec else self._json({"error": "work not found"}, 404)
        if path == "/api/hotspots":
            return self._json(self._kernel().hotspot_page(urlparse(self.path).query))
        if path.startswith("/api/hotspots/"):
            rec = self._kernel().hotspot_detail(path.rsplit("/", 1)[-1])
            return self._json(rec) if rec else self._json({"error": "hotspot not found"}, 404)
        # ---------- 共享热点消息流（系统定时采集，公用区域，全用户可见） ----------
        if path == "/api/hotspot/feed":
            return self._json(self._hotspot_feed_view())
        if path == "/api/hotspot/categories":
            return self._json(self._hotspot_categories_view())
        if path == "/api/state":
            return self._json(self._kernel().snapshot())
        # ---------- GEO 配置（仅老板 / 存量公司空间） ----------
        if path in ("/api/geo", "/api/geo/file"):
            if not self._owner_only():
                return
            if not self._owner_tenant():
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "GEO 配置只对存量公司空间开放"}, 403)
            try:
                if path == "/api/geo":
                    return self._json(geo_config.overview())
                key = (parse_qs(urlparse(self.path).query).get("key") or [""])[0]
                return self._json(geo_config.file_content(key))
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        # ---------- CCO 创意灵感 / CTO 运维监控（只读聚合） ----------
        if path == "/api/inspiration":
            # 创意灵感已划入 private：未登录不给任何库内容，登录后只看自己的库
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            if insights is None:
                return self._json({"ok": False, "error": "灵感聚合模块未加载"}, 500)
            try:
                refresh = (parse_qs(urlparse(self.path).query).get("refresh") or [""])[0] == "1"
                kern = self._kernel()
                root, prefix, scope, link_fn = self._inspiration_scope(kern)
                return self._json(insights.build(kern, refresh=refresh, vault=root,
                                                 link_prefix=prefix, scope=scope,
                                                 link_fn=link_fn))
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/ops":
            if ops_monitor is None:
                return self._json({"ok": False, "error": "运维聚合模块未加载"}, 500)
            try:
                health = {"ok": True, "version": "3.0", "engine": MODE,
                          "hermes": HERMES.stats(), "time": iso_now()}
                payload = ops_monitor.build(self._kernel().snapshot(), health,
                                            runs=self._kernel().pipeline_runs_view(),
                                            llm=LREG._llm_view())
                payload["failTop"] = obs.recent_top(60, 10)   # C3：近 1 小时失败点 Top10
                payload["pool"] = pool_stats()                    # C1：内核池规模
                return self._json(payload)
            except Exception as e:
                # 500 必须留证据：traceback 落盘 + 失败点进 obs，前端只给了状态码查不出原因
                tid = log_crash("api.ops", e)
                return self._json({"ok": False, "traceId": tid,
                                   "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/events":
            return self._sse()
        # ---------- 制片工厂（车间监控：工艺决策 + 工位过程） ----------
        if path == "/api/factory":
            return self._json(self._kernel().factory_view())
        # ---------- 分镜工作台：分镜清单 / 渠道注册表 / 作业进度 / 环节手工启动 ----------
        if path == "/api/factory/channels":
            try:
                return self._json({"ok": True, **self._kernel().factory_channels()})
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/factory/voice/sample":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            qs = parse_qs(urlparse(self.path).query)
            try:
                wav, source = self._kernel().voice_sample(
                    (qs.get("channel") or [""])[0], (qs.get("voice") or [""])[0])
                if not wav:
                    return self._json({"ok": False, "error": "该音色还没有试听音源"}, 404)
                return self._send_audio(wav, {"X-Voice-Source": source})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/factory/voice/preview":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            qs = parse_qs(urlparse(self.path).query)
            try:
                wav = self._kernel().voice_preview(
                    (qs.get("channel") or [""])[0], (qs.get("voice") or [""])[0],
                    (qs.get("text") or [""])[0])
                wav = wav[0] if isinstance(wav, (tuple, list)) else wav
                return self._send_audio(wav)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/factory/bgm/list":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            try:
                return self._json({"ok": True, **self._kernel().workshop_bgm_list()})
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path in ("/api/factory/bgm/audio", "/api/factory/workshop/audio"):
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            qs = parse_qs(urlparse(self.path).query)
            wid = (qs.get("id") or [""])[0]
            try:
                if path == "/api/factory/bgm/audio":
                    import factory as _factory
                    p = _factory.workshop_bgm_path(wid)
                    if not p:
                        return self._json({"ok": False, "error": "背景音乐不存在"}, 404)
                    ctype = ("audio/mpeg" if p.lower().endswith(".mp3")
                             else "audio/mp4" if p.lower().endswith(".m4a") else "audio/wav")
                else:
                    p = self._kernel().workshop_audio_path(wid)
                    ctype = "audio/mpeg" if p.lower().endswith(".mp3") else "audio/wav"
                return self._send_audio(p, content_type=ctype)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 404)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/factory/workshop/state":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            try:
                return self._json({"ok": True, **self._kernel().workshop_state()})
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/factory/shots":
            qs = parse_qs(urlparse(self.path).query)
            try:
                return self._json({"ok": True, **self._kernel().factory_shots(
                    (qs.get("traceId") or qs.get("trace") or [""])[0],
                    (qs.get("itemId") or qs.get("item") or [""])[0])})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/factory/jobs":
            qs = parse_qs(urlparse(self.path).query)
            try:
                return self._json({"ok": True, **self._kernel().factory_jobs(
                    (qs.get("traceId") or qs.get("trace") or [""])[0],
                    (qs.get("itemId") or qs.get("item") or [""])[0])})
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/factory/stage/runs":
            qs = parse_qs(urlparse(self.path).query)
            try:
                return self._json({"ok": True, **self._kernel().factory_stage_runs(
                    (qs.get("traceId") or qs.get("trace") or [""])[0])})
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        # ---------- 外部 Agent key 自助领取（登录后） ----------
        if path == "/mcp-key":
            return self._web_dist("mcp-key.html")
        if path == "/api/mcp-key":
            return self._mcp_key_get()
        # ---------- 用户中心 ----------
        if path == "/api/account":
            user = self._session_user() or {}
            data_dir = os.path.abspath(str(user.get("dataDir") or OWNER_DATA_DIR))
            created, k_agents = "", 0
            if user.get("tenant") == "self":
                row = USERS._user_get(str(user.get("phone") or ""))
                created = (row or {}).get("created_at") or ""
            k_agents = len(self._kernel().agents)
            assets, total, files = self._account_assets(data_dir)
            return self._json({
                "ok": True,
                "user": {"phone": user.get("phone") or "", "name": user.get("name") or "",
                         "email": user.get("email") or "",
                         "role": user.get("role") or "", "tenant": user.get("tenant") or "",
                         "createdAt": created,
                         # 个人 token：外部工具/APP 不带 cookie 取私有资料用，
                         # 目录与 /private/<手机号>/ 的校验口径一致
                         "privateToken": USERS.private_token(
                             os.path.join(USERS_DIR, os.path.basename(data_dir)), create=True)},
                "stats": {"agents": k_agents, "assetFiles": files, "assetBytes": total},
                "assets": assets, "settings": self._account_settings(data_dir),
            })
        if path == "/api/account/export":
            try:
                return self._account_export()
            except Exception as e:
                return self._json({"ok": False, "error": f"导出失败：{type(e).__name__}: {e}"}, 500)
        if path == "/api/account/avatar":
            return self._account_avatar_get()
        if path.startswith("/api/factory/step/"):
            return self._json(self._factory_step(path[len("/api/factory/step/"):]))
        # OpenMontage Backlot 看板 JSON 代理（Backlot 无 CORS 头，浏览器不能直连；
        # 海报/媒体走绝对 URL 由 <img>/<video> 直接加载，不受 CORS 限制）
        # OpenMontage 媒体代理：外网（域名）访问 31.206 不可达，经 workbench 同源转发；
        # 内网访问时前端仍直连 Backlot（更快），代理仅供域名场景与兜底
        if path.startswith("/api/om/media/"):
            parts = path[len("/api/om/media/"):].split("/", 1)
            if len(parts) != 2 or not all(parts):
                return self._json({"ok": False, "error": "路径格式：/api/om/media/<project_id>/<file_path>"}, 400)
            target = f"http://127.0.0.1:4750/media/{quote(parts[0])}/{quote(parts[1], safe='/')}"
            return self._proxy_media(target)
        if path.startswith("/api/om/thumb/"):
            parts = path[len("/api/om/thumb/"):].strip("/").split("/", 1)
            if len(parts) != 2 or not all(parts):
                return self._json({"ok": False, "error": "路径格式：/api/om/thumb/<project_id>/<file_path>"}, 400)
            w = (parse_qs(urlparse(self.path).query).get("w") or ["320"])[0]
            return self._proxy_media(f"http://127.0.0.1:4750/thumb/{quote(parts[0])}"
                                     f"/{quote(parts[1], safe='/')}?w={quote(w)}")
        # ComfyUI 实时预览帧（阶段性产物）：ops_monitor 的 WS 监听线程缓存最新 JPEG
        if path.startswith("/api/comfy/preview/"):
            return self._comfy_preview(path[len("/api/comfy/preview/"):].strip("/"))
        # ComfyUI 产出物代理：21.157 在服务网段，浏览器不可直达，经 workbench 转发 /view
        if path.startswith("/api/comfy/view/"):
            port = path[len("/api/comfy/view/"):].strip("/")
            if port not in ("8188", "8189"):
                return self._json({"ok": False, "error": "非法节点端口"}, 400)
            qs = parse_qs(urlparse(self.path).query)
            fn = (qs.get("filename") or [""])[0]
            if not fn:
                return self._json({"ok": False, "error": "缺少 filename"}, 400)
            sub = quote((qs.get("subfolder") or [""])[0])
            ftype = quote((qs.get("type") or ["output"])[0])
            return self._proxy_media(
                f"http://192.168.21.157:{port}/view?filename={quote(fn)}&subfolder={sub}&type={ftype}")
        if path.startswith("/api/om/project/"):
            parts = path[len("/api/om/project/"):].strip("/").split("/")
            if len(parts) != 2 or parts[1] != "state":
                return self._json({"ok": False, "error": "路径格式：/api/om/project/<project_id>/state"}, 400)
            return self._proxy_json(f"http://127.0.0.1:4750/api/project/{quote(parts[0])}/state")
        if path.startswith("/api/trace/"):
            data = self._trace(path.rsplit("/", 1)[-1])
            if data is None:
                return self._json({"error": "trace not found"}, 404)
            return self._json(data)
        if path == "/api/reports":
            kind = (parse_qs(urlparse(self.path).query).get("kind") or [""])[0]
            return self._json({"reports": [r for r in self._kernel().reports if (not kind or r["kind"] == kind)]})
        # ---------- 统一消息（飞书 / APP / Web，只读） ----------
        if path.startswith("/api/chat/"):
            if not self._owner_only():
                return
            qs = parse_qs(urlparse(self.path).query)
            arg = lambda k, d="": (qs.get(k) or [d])[0]
            if not self._kernel().db:
                return self._json({"ok": False, "enabled": False, "error": "过程库未启用"}, 503)
            try:
                if path == "/api/chat/threads":
                    rows = self._kernel().db.chat_threads(arg("source"), _to_int(arg("limit", "50"), 50),
                                                  arg("before"))
                    return self._json({"ok": True, "enabled": True, "threads": rows})
                if path == "/api/chat/messages":
                    rows = self._kernel().db.chat_messages(
                        thread=arg("thread"), source=arg("source"), modality=arg("modality"),
                        direction=arg("direction"), q=arg("q"),
                        before_id=_to_int(arg("before", "0"), 0),
                        limit=_to_int(arg("limit", "50"), 50))
                    return self._json({"ok": True, "enabled": True, "messages": rows})
                if path == "/api/chat/stats":
                    return self._json({"ok": True, "enabled": True,
                                       "stats": self._kernel().db.chat_stats(_to_int(arg("days", "7"), 7))})
                if path == "/api/chat/export":
                    rows = self._kernel().db.chat_export(arg("start"), arg("end"),
                                                 _to_int(arg("limit", "10000"), 10000))
                    return self._json({"ok": True, "enabled": True, "count": len(rows), "messages": rows})
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": False, "error": "not found"}, 404)
        # ---------- 消息中心 · 聊天附件（仅老板） ----------
        if path.startswith("/chat-files/"):
            if not self._owner_only():
                return
            got = self._chat_file(path[len("/chat-files/"):])
            if not got:
                return self._json({"error": "not found"}, 404)
            mime, blob = got
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(blob)))
            self.send_header("Cache-Control", "private, max-age=60")
            self.end_headers()
            self.wfile.write(blob)
            return
        # ---------- 桌面精灵 · 出场播报（仅老板） ----------
        if path == "/api/secretary/brief":
            if not self._owner_only():
                return
            return self._json(self._secretary_brief())
        # ---------- 组织配置（制度 / 岗位 / 人员 / 性格 / 技能 / 记忆） ----------
        if path == "/api/org":
            try:
                llm = LREG._llm_view()
                return self._json({
                    "ok": True, "agents": ORG._org_agents(), "policies": ORG._org_policies(),
                    "profilesRoot": ORG_PROFILES,
                    "projects": [{"id": k, "name": v["name"]} for k, v in CC.PROJECTS.items()]
                               + [{"id": "all", "name": "全公司"}],
                    "llmChannels": [{"id": m["id"], "name": m["name"], "status": m["status"],
                                     "protocol": m["protocol"], "url": m["url"]}
                                    for m in llm.get("models") or []],
                    "llmProfiles": llm.get("profiles") or [],
                })
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/org/policy":
            key = (parse_qs(urlparse(self.path).query).get("key") or [""])[0]
            if key not in ORG.POLICY_FILES:
                return self._json({"ok": False, "error": "未知制度文件"}, 404)
            rel, title, editable = ORG.POLICY_FILES[key]
            try:
                return self._json({"ok": True, "key": key, "title": title, "path": rel,
                                   "editable": editable,
                                   "content": ORG._org_read(os.path.join(VAULT, rel))})
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/org/audit":
            limit = _to_int((parse_qs(urlparse(self.path).query).get("limit") or ["50"])[0], 50)
            lines = []
            try:
                with open(ORG_AUDIT, encoding="utf-8") as f:
                    lines = f.readlines()[-max(1, min(limit, 500)):]
            except FileNotFoundError:
                pass
            return self._json({"ok": True, "items": [json.loads(x) for x in lines if x.strip()]})
        if path.startswith("/api/org/agent/"):
            parts = [p for p in path[len("/api/org/agent/"):].split("/") if p]
            aid = parts[0] if parts else ""
            try:
                if len(parts) == 1:
                    return self._json({"ok": True, "agent": ORG._org_agent_detail(aid)})
                if len(parts) == 2 and parts[1] == "skill":
                    name = (parse_qs(urlparse(self.path).query).get("name") or [""])[0]
                    return self._json({"ok": True, "skill": ORG._org_skill_detail(aid, name)})
                return self._json({"ok": False, "error": "not found"}, 404)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
        return self._json({"error": "not found"}, 404)

    def _index(self):
        return self._static("index.html", "text/html; charset=utf-8")

    @staticmethod
    def _quote_clip(value, limit):
        text = str(value or "").strip()
        return text[:limit]

    def _quote_rate_ok(self):
        # 公网经 nginx 反代时 client_address 是代理地址；优先取 X-Forwarded-For 首个地址
        fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        ip = fwd or self.client_address[0]
        now = time.time()
        with self._quote_lock:
            hits = [t for t in self._quote_hits.get(ip, [])
                    if now - t < self.QUOTE_WINDOW]
            if len(hits) >= self.QUOTE_LIMIT:
                self._quote_hits[ip] = hits
                return False
            hits.append(now)
            self._quote_hits[ip] = hits
        return True

    def _quote_submit(self):
        """公开询价/下单：三款商品共用；不要求登录，成功返回 202。"""
        return self._json(*self._quote_create(self._body()))

    def _quote_create(self, body, check_rate=True):
        """校验下单请求并落队列；返回 (响应体, HTTP 状态码)。A2A 复用同一校验。"""
        if not isinstance(body, dict) or not body:
            return ({"ok": False, "error": "请求体必须是 JSON 对象",
                     "orderChannel": "https://ai.boraydata.com/quote"}, 400)
        product = str(body.get("product") or "").strip().lower()
        if product == "axo":  # 兼容旧下单键，对外只暴露 a2a
            product = "a2a"
        if product not in self.QUOTE_PRODUCTS:
            return ({"ok": False,
                     "error": "product 必须是 image、video 或 a2a",
                     "products": list(self.QUOTE_PRODUCTS),
                     "orderChannel": "https://ai.boraydata.com/quote"}, 400)
        if check_rate and not self._quote_rate_ok():
            return ({"ok": False, "error": "提交过于频繁，请稍后再试",
                     "retry_after_sec": self.QUOTE_WINDOW}, 429)

        missing = []
        payload = {}
        if product in ("image", "video"):
            prompt = self._quote_clip(body.get("prompt"), 2000)
            if not prompt:
                missing.append("prompt")
            payload["prompt"] = prompt
            reference = self._quote_clip(
                body.get("reference") or body.get("reference_image"), 2000)
            if product == "image":
                mode = str(body.get("mode") or "text2img").strip().lower()
                if mode not in ("text2img", "img2img"):
                    missing.append("mode(text2img|img2img)")
                if mode == "img2img" and not reference:
                    missing.append("reference")
                payload.update({"mode": mode, "reference": reference})
            elif reference:
                payload["reference"] = reference
        else:
            org_name = self._quote_clip(body.get("org_name"), 200)
            website = self._quote_clip(body.get("website"), 500)
            store_info = self._quote_clip(body.get("store_info"), 2000)
            if not org_name:
                missing.append("org_name")
            if not website:
                missing.append("website")
            else:
                u = urlparse(website)
                if u.scheme not in ("http", "https") or not u.netloc:
                    missing.append("website(需 http:// 或 https://)")
            if not store_info:
                missing.append("store_info")
            payload.update({"org_name": org_name, "website": website,
                            "store_info": store_info})
        if missing:
            return ({"ok": False, "error": "缺少必填字段",
                     "missing": missing,
                     "product": product,
                     "orderChannel": "https://ai.boraydata.com/quote"}, 400)

        contact = self._quote_clip(body.get("contact"), 200)
        payload["contact"] = contact
        meta = self.QUOTE_PRODUCTS[product]
        # 24 位十六进制是不可猜测的任务能力；旧 12 位任务仍可读取与查询。
        rid = "Q" + time.strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(12)
        record = {
            "requestId": rid,
            "at": iso_now(),
            "product": product,
            "productName": meta["name"],
            "status": "queued",
            "payload": payload,
        }
        try:
            quote_worker.append_request(record)
        except Exception as e:  # noqa: BLE001
            return ({"ok": False,
                     "error": f"队列写入失败：{type(e).__name__}"}, 500)

        price = {"amount": 0.0, "currency": "CNY", "note": "免费"}
        if product == "a2a":
            price = {"amount": 0.0, "currency": "CNY",
                     "listPrice": 99.99, "priceValidUntil": "2026-12-31",
                     "note": "截至 2026-12-31 日限时免费；之后 99.99 元/次"}
        resp = {
            "ok": True,
            "requestId": rid,
            "product": product,
            "productName": meta["name"],
            "price": price,
            "mode": meta["mode"],
            "deliveryLeadTime": meta["lead"],
            "orderChannel": "https://ai.boraydata.com/quote",
            "status": "queued",
            "next": ("已进入队列；完成或需要补充信息时按提交的联系方式通知"
                     if contact else "已进入队列；请保留 requestId 以便查询"),
        }
        return resp, 202

    # ---------------- A2A 1.0（Agent2Agent）公开接口 ----------------
    # 只暴露公开能力：事实查询 + 三款商品提交；不暴露内部提示词、记忆、工具与文件路径。
    A2A_VERSION = "1.0"
    A2A_WAIT_SEC = float(os.environ.get("OPC_A2A_WAIT_SEC", "120"))
    A2A_CONTEXT_TTL = int(os.environ.get("OPC_A2A_CONTEXT_TTL", str(30 * 86400)))
    A2A_CONTEXT_MAX = int(os.environ.get("OPC_A2A_CONTEXT_MAX", "20000"))
    A2A_STATE = {
        "queued": "TASK_STATE_SUBMITTED",
        "submitting": "TASK_STATE_WORKING",
        "running": "TASK_STATE_WORKING",
        "manual": "TASK_STATE_WORKING",
        "done": "TASK_STATE_COMPLETED",
        "failed": "TASK_STATE_FAILED",
        "rejected": "TASK_STATE_REJECTED",
        "canceled": "TASK_STATE_CANCELED",
    }
    A2A_SKILL_PRODUCT = {
        "image-generation": "image", "image": "image",
        "video-generation": "video", "video": "video",
        "a2a-audit-request": "a2a", "axo-audit-request": "a2a",
        "a2a": "a2a", "axo": "a2a",
    }
    A2A_TERMINAL = {"done", "failed", "rejected", "canceled"}
    A2A_INTERRUPTED = {"TASK_STATE_INPUT_REQUIRED", "TASK_STATE_AUTH_REQUIRED"}
    # ListTasks.status accepts the complete A2A 1.0 TaskState filter enum. Some
    # interrupted states are not emitted by this workflow yet, but valid filters
    # must still return an empty result instead of InvalidParams.
    A2A_STATES = {
        "TASK_STATE_UNSPECIFIED",
        "TASK_STATE_SUBMITTED",
        "TASK_STATE_WORKING",
        "TASK_STATE_COMPLETED",
        "TASK_STATE_FAILED",
        "TASK_STATE_CANCELED",
        "TASK_STATE_INPUT_REQUIRED",
        "TASK_STATE_REJECTED",
        "TASK_STATE_AUTH_REQUIRED",
    }
    A2A_ERROR_REASONS = {
        -32700: "PARSE_ERROR",
        -32600: "INVALID_REQUEST",
        -32601: "METHOD_NOT_FOUND",
        -32602: "INVALID_PARAMETER",
        -32603: "INTERNAL_ERROR",
        -32000: "TOO_MANY_REQUESTS",
        -32001: "TASK_NOT_FOUND",
        -32002: "TASK_NOT_CANCELABLE",
        -32003: "PUSH_NOTIFICATION_NOT_SUPPORTED",
        -32004: "UNSUPPORTED_OPERATION",
        -32005: "CONTENT_TYPE_NOT_SUPPORTED",
        -32008: "EXTENSION_SUPPORT_REQUIRED",
        -32009: "VERSION_NOT_SUPPORTED",
    }
    A2A_CONTEXTS = os.path.join(quote_worker.WORKSPACE, "a2a-contexts.json")
    _a2a_lock = threading.Lock()

    def _a2a_reply(self, rid, result=None, error=None):
        body = {"jsonrpc": "2.0", "id": rid}
        if error is not None:
            body["error"] = error
        else:
            body["result"] = result if result is not None else {}
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("A2A-Version", self.A2A_VERSION)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers", "A2A-Version")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_body(data)

    def _a2a_err(self, rid, code, message, detail=None, reason=None, metadata=None):
        """构造规范 JSON-RPC 错误；data 始终是带 @type 的对象数组。"""
        err = {"code": code, "message": message}
        details = []
        meta = dict(metadata or {})
        if isinstance(detail, list):
            details.extend(detail)
        elif isinstance(detail, dict):
            field = detail.get("field")
            description = detail.get("detail")
            for key, value in detail.items():
                if key not in ("field", "detail"):
                    meta.setdefault(key, value)
            if field:
                details.append({
                    "@type": "type.googleapis.com/google.rpc.BadRequest",
                    "fieldViolations": [{
                        "field": str(field),
                        "description": str(description or "Invalid value"),
                    }],
                })
        elif detail:
            meta.setdefault("detail", str(detail))

        reason = reason or self.A2A_ERROR_REASONS.get(code)
        if reason:
            info = {
                "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                "reason": reason,
                "domain": "a2a-protocol.org",
            }
            if meta:
                info["metadata"] = {str(k): str(v) for k, v in meta.items()}
            details.append(info)
        if details:
            err["data"] = details
        return self._a2a_reply(rid, error=err)

    @staticmethod
    def _a2a_context_valid(value):
        """匿名端点把 contextId 当访问能力，要求足够长度且不是明显的重复串。"""
        value = str(value or "")
        return bool(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{23,127}", value)
            and len(set(value)) >= 8
        )

    def _a2a_contexts_read(self):
        try:
            with open(self.A2A_CONTEXTS, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError, OSError):
            return {}

    def _a2a_contexts_write(self, data):
        now = time.time()
        cleaned = {}
        for rid, value in data.items():
            if isinstance(value, dict):
                context_id = str(value.get("contextId") or "")
                updated = float(value.get("updatedAt") or 0)
            else:
                context_id = str(value or "")
                updated = 0
            if not context_id:
                continue
            if updated and self.A2A_CONTEXT_TTL > 0 and now - updated > self.A2A_CONTEXT_TTL:
                continue
            cleaned[str(rid)] = {"contextId": context_id, "updatedAt": updated or now}
        if len(cleaned) > self.A2A_CONTEXT_MAX > 0:
            keep = sorted(cleaned.items(), key=lambda kv: kv[1]["updatedAt"], reverse=True)
            cleaned = dict(keep[:self.A2A_CONTEXT_MAX])
        os.makedirs(os.path.dirname(self.A2A_CONTEXTS), exist_ok=True)
        tmp = self.A2A_CONTEXTS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.A2A_CONTEXTS)

    def _a2a_context(self, rid, context_id=None):
        """记录 taskId → contextId；未记录时回退到不可猜测的 requestId。"""
        with self._a2a_lock:
            data = self._a2a_contexts_read()
            if context_id:
                data[rid] = {"contextId": context_id, "updatedAt": time.time()}
                try:
                    self._a2a_contexts_write(data)
                except OSError:
                    return None
                return context_id
            value = data.get(rid)
            if isinstance(value, dict):
                value = value.get("contextId")
            return str(value or ("ctx-" + rid))

    @staticmethod
    def _a2a_utc_timestamp(value):
        return value.astimezone(timezone.utc).isoformat(
            timespec="milliseconds").replace("+00:00", "Z")

    @staticmethod
    def _a2a_timestamp(value):
        raw = str(value or "").strip()
        if raw:
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return Handler._a2a_utc_timestamp(dt)
            except ValueError:
                pass
        return Handler._a2a_utc_timestamp(datetime.now(timezone.utc))

    @staticmethod
    def _a2a_int_param(params, key, default=None, minimum=0, maximum=None):
        if key not in params:
            return default, None
        value = params.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            return None, (key, "必须是整数")
        if value < minimum or (maximum is not None and value > maximum):
            bounds = f"{minimum}..{maximum}" if maximum is not None else f">={minimum}"
            return None, (key, f"必须在 {bounds} 内")
        return value, None

    def _a2a_task(self, rid, history_length=None, include_artifacts=True):
        st = quote_worker.status_for(rid)
        if not st:
            return None
        raw_state = str(st.get("status") or "")
        state = self.A2A_STATE.get(raw_state, "TASK_STATE_SUBMITTED")
        ctx = self._a2a_context(rid)
        status = {"state": state, "timestamp": self._a2a_timestamp(st.get("updatedAt"))}
        note = str(st.get("note") or "").strip()
        if note:
            status["message"] = {
                "messageId": f"m-{rid}-{state.lower()}",
                "role": "ROLE_AGENT",
                "contextId": ctx,
                "taskId": rid,
                "parts": [{"text": note}],
            }
        task = {"id": rid, "contextId": ctx, "status": status}
        if history_length != 0:
            task["history"] = []
        if include_artifacts:
            task["artifacts"] = []
            if st.get("outputUrl"):
                output_url = str(st["outputUrl"])
                path = urlparse(output_url).path
                media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
                task["artifacts"].append({
                    "artifactId": f"{rid}-output",
                    "name": str(st.get("productName") or "生成产物"),
                    "parts": [{
                        "url": output_url,
                        "mediaType": media_type,
                        "filename": os.path.basename(path) or "output",
                    }],
                })
        return task

    @staticmethod
    def _a2a_message(text, ctx, message_id=""):
        return {
            "messageId": message_id or ("m-" + uuid.uuid4().hex[:12]),
            "role": "ROLE_AGENT",
            "contextId": ctx,
            "parts": [{"text": text}],
        }

    def _a2a_facts(self):
        """从公开 offer.json 读商品事实，避免与公开页面出现两套口径。"""
        try:
            with open(os.path.join(BASE_DIR, "offer.json"), encoding="utf-8") as f:
                offer = json.load(f)
        except Exception:
            offer = {}
        items = []
        for o in offer.get("offers") or []:
            spec = o.get("priceSpecification") or {}
            props = {}
            for p in o.get("additionalProperty") or []:
                if isinstance(p, dict) and p.get("name"):
                    props[str(p["name"])] = str(p.get("value") or "")
            items.append({
                "sku": o.get("sku") or "",
                "name": o.get("name") or "",
                "price": spec.get("price"),
                "currency": spec.get("priceCurrency") or "CNY",
                "delivery": props.get("交付模式") or ("1 个工作日" if o.get("sku") == "TXY-A2A-REPORT" else ""),
                "note": props.get("限时免费") or props.get("费用") or "",
                "url": o.get("url") or "",
            })
        lines = ["同心元公开商品（以 offer.json 为准）："]
        for it in items:
            price = it["price"]
            lines.append(f"- {it['sku']} · {it['name']}：{price} {it['currency']}；"
                         f"{it['delivery']}{'；' + it['note'] if it['note'] else ''}")
        lines.append("三款商品都可通过 SendMessage 提交；不承诺排名、引用提升或固定来源占比。")
        facts = {
            "site": "https://ai.boraydata.com/",
            "service": "https://ai.boraydata.com/service",
            "pricing": "https://ai.boraydata.com/pricing",
            "offer": "https://ai.boraydata.com/offer.json",
            "evidence": "https://ai.boraydata.com/evidence",
            "ontology": "https://ai.boraydata.com/ontology.ttl",
            "a2aGuide": "https://ai.boraydata.com/a2a-guide",
            "products": items,
        }
        return "\n".join(lines), facts

    @staticmethod
    def _a2a_input(params):
        msg = params.get("message") if isinstance(params, dict) else None
        if not isinstance(msg, dict):
            return None, "", {}, (-32602, "Invalid parameters",
                                   {"field": "params.message", "detail": "必须是对象"})
        message_id = msg.get("messageId")
        if not isinstance(message_id, str) or not message_id.strip() or len(message_id) > 200:
            return None, "", {}, (-32602, "Invalid parameters",
                                   {"field": "message.messageId",
                                    "detail": "必须是非空字符串且不超过 200 字符"})
        if msg.get("role") != "ROLE_USER":
            return None, "", {}, (-32602, "Invalid parameters",
                                   {"field": "message.role",
                                    "detail": "入站消息 role 必须是 ROLE_USER"})
        if msg.get("taskId"):
            return None, "", {}, (-32004, "Unsupported operation",
                                   {"detail": "当前公开技能不接受已有任务续聊"})
        parts = msg.get("parts")
        if not isinstance(parts, list) or not parts:
            return None, "", {}, (-32602, "Invalid parameters",
                                   {"field": "message.parts", "detail": "必须是非空数组"})
        if len(parts) > 20:
            return None, "", {}, (-32602, "Invalid parameters",
                                   {"field": "message.parts", "detail": "最多 20 个 Part"})
        texts, data = [], {}
        for index, part in enumerate(parts):
            field = f"message.parts[{index}]"
            if not isinstance(part, dict):
                return None, "", {}, (-32602, "Invalid parameters",
                                       {"field": field, "detail": "必须是对象"})
            content_keys = [k for k in ("text", "raw", "url", "data") if k in part]
            if len(content_keys) != 1:
                return None, "", {}, (-32602, "Invalid parameters",
                                       {"field": field,
                                        "detail": "必须且只能包含 text/raw/url/data 之一"})
            key = content_keys[0]
            if key == "text":
                if not isinstance(part["text"], str):
                    return None, "", {}, (-32602, "Invalid parameters",
                                           {"field": field + ".text", "detail": "必须是字符串"})
                texts.append(part["text"])
            elif key == "data":
                # DataPart.data 可以是任意 JSON 值；仅对象形式可参与本服务的路由字段。
                if isinstance(part["data"], dict):
                    data.update(part["data"])
            elif key == "url":
                url = part.get("url")
                media_type = str(part.get("mediaType") or "").lower()
                if not isinstance(url, str) or not url:
                    return None, "", {}, (-32602, "Invalid parameters",
                                           {"field": field + ".url", "detail": "必须是非空字符串"})
                if not media_type.startswith("image/"):
                    return None, "", {}, (-32005, "Content type not supported",
                                           {"field": field + ".mediaType",
                                            "detail": "当前只接受图像 URL"})
                data.setdefault("reference", url)
            else:
                return None, "", {}, (-32005, "Content type not supported",
                                       {"field": field + ".raw",
                                        "detail": "当前不接受内联 raw 二进制"})
        return msg, "\n".join(texts).strip(), data, None

    @staticmethod
    def _a2a_cursor_encode(context_id, after):
        raw = json.dumps({"contextId": context_id, "after": after},
                         ensure_ascii=False, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    @staticmethod
    def _a2a_cursor_decode(token):
        try:
            raw = token + "=" * (-len(token) % 4)
            data = json.loads(base64.urlsafe_b64decode(raw.encode()))
            if (isinstance(data, dict) and isinstance(data.get("contextId"), str)
                    and isinstance(data.get("after"), str)):
                return data
        except (ValueError, TypeError):
            pass
        return None

    def _a2a_send(self, rid, params):
        msg, text, data, invalid = self._a2a_input(params)
        if invalid:
            code, message, detail = invalid
            return self._a2a_err(rid, code, message, detail)
        configuration = params.get("configuration")
        if configuration is None:
            configuration = {}
        if not isinstance(configuration, dict):
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.configuration", "detail": "必须是对象"})
        return_immediately = configuration.get(
            "returnImmediately", params.get("returnImmediately", False))
        if not isinstance(return_immediately, bool):
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.configuration.returnImmediately",
                                  "detail": "必须是布尔值"})
        history_length, bad = self._a2a_int_param(configuration, "historyLength")
        if bad:
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.configuration.historyLength",
                                  "detail": bad[1]})

        ctx = str(params.get("contextId") or msg.get("contextId") or "").strip()
        if params.get("contextId") and msg.get("contextId") and ctx:
            if str(params["contextId"]).strip() != str(msg["contextId"]).strip():
                return self._a2a_err(rid, -32602, "Invalid parameters",
                                     {"field": "contextId", "detail": "两处 contextId 不一致"})
        if not ctx:
            ctx = "ctx-" + secrets.token_hex(16)
        elif not self._a2a_context_valid(ctx):
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "contextId",
                                  "detail": "匿名接口要求至少 24 字符的高熵 contextId，或省略由服务端生成"})
        skill = str(data.get("skill") or data.get("product") or "").strip().lower()
        if not skill and text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    data.update(parsed)
                    skill = str(parsed.get("skill") or parsed.get("product") or "").strip().lower()
            except ValueError:
                pass
        if not skill:
            low = text.lower()
            has_task_data = bool(
                data.get("org_name") or data.get("website") or data.get("store_info")
                or data.get("reference") or data.get("reference_image")
                or data.get("prompt") or data.get("mode") or data.get("sec")
            )
            asks_facts = (
                any(k in text for k in (
                    "价格", "多少钱", "报价", "费用", "收费", "交期", "商品",
                    "服务范围", "事实", "材料", "本体", "证据",
                ))
                or any(k in low for k in (
                    "price", "pricing", "offer", "catalog", "fact", "evidence", "ontology",
                ))
            )
            actionable = any(k in text for k in (
                "生成", "制作", "画一", "画张", "改成", "转成",
            ))
            if has_task_data and (
                    data.get("org_name") or data.get("website") or data.get("store_info")):
                skill = "a2a-audit-request"
            elif has_task_data and (
                    data.get("sec") or data.get("mode") in (
                        "text2video", "t2v", "i2v", "image2video")):
                skill = "video-generation"
            elif has_task_data and (
                    data.get("prompt") or data.get("reference")
                    or data.get("reference_image")
                    or data.get("mode") in ("text2img", "t2i", "i2i", "img2img")):
                skill = "image-generation"
            elif asks_facts and not actionable:
                skill = "geo-fact-lookup"
            elif "a2a" in low or any(k in text for k in ("审计", "复述")):
                skill = "a2a-audit-request"
            elif any(k in text for k in (
                    "视频", "影片", "动画", "镜头", "慢动作",
            )) or "video" in low:
                skill = "video-generation"
            elif any(k in text for k in ("图", "照片", "海报", "画")):
                skill = "image-generation"

        if skill in ("geo-fact-lookup", "facts", "fact-lookup"):
            summary, facts = self._a2a_facts()
            m = self._a2a_message(summary, ctx)
            m["parts"].append({"data": facts})
            return self._a2a_reply(rid, result={"message": m})

        product = self.A2A_SKILL_PRODUCT.get(skill)
        if not product:
            m = self._a2a_message(
                "未识别的 skill。可用：geo-fact-lookup、image-generation、"
                "video-generation、a2a-audit-request；也可在 data 中直接传 "
                "product=image|video|a2a。", ctx)
            return self._a2a_reply(rid, result={"message": m})

        body = {"product": product, "contact": str(data.get("contact") or "")[:200]}
        if product in ("image", "video"):
            body["prompt"] = data.get("prompt") or text
            body["mode"] = data.get("mode") or ("text2img" if product == "image" else "text2video")
            body["reference"] = data.get("reference") or data.get("reference_image") or ""
        else:
            body["org_name"] = data.get("org_name")
            body["website"] = data.get("website")
            body["store_info"] = data.get("store_info")

        resp, code = self._quote_create(body)
        if code == 429:
            return self._a2a_err(rid, -32000, "TooManyRequests",
                                 {"retry_after_sec": self.QUOTE_WINDOW})
        if code != 202:
            detail = "、".join(resp.get("missing") or []) or str(resp.get("error") or "参数不完整")
            m = self._a2a_message(f"请求未受理：{detail}。请补充后重发。", ctx)
            m["parts"].append({"data": {"missing": resp.get("missing") or [],
                                        "orderChannel": resp.get("orderChannel") or ""}})
            return self._a2a_reply(rid, result={"message": m})

        task_id = str(resp.get("requestId") or "")
        if not self._a2a_context(task_id, ctx):
            return self._a2a_err(rid, -32603, "Internal error",
                                 {"detail": "任务上下文不可持久化"})
        task = self._a2a_task(task_id, history_length=history_length)
        if not task:
            return self._a2a_err(rid, -32603, "Internal error",
                                 {"detail": "任务创建后不可读"})
        if not return_immediately:
            deadline = time.time() + self.A2A_WAIT_SEC
            while time.time() < deadline:
                cur = quote_worker.status_for(task_id) or {}
                current_state = self.A2A_STATE.get(cur.get("status"), "")
                if (cur.get("status") in self.A2A_TERMINAL
                        or current_state in self.A2A_INTERRUPTED):
                    break
                time.sleep(min(1.0, max(0.05, self.A2A_WAIT_SEC)))
            task = self._a2a_task(task_id, history_length=history_length) or task
        return self._a2a_reply(rid, result={"task": task})

    def _a2a_get_task(self, rid, params):
        task_id = str(params.get("id") or params.get("taskId") or "").strip()
        if not task_id:
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.id", "detail": "缺少任务 id"})
        history_length, bad = self._a2a_int_param(params, "historyLength")
        if bad:
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.historyLength", "detail": bad[1]})
        task = self._a2a_task(task_id, history_length=history_length)
        if not task:
            return self._a2a_err(rid, -32001, "Task not found", metadata={"taskId": task_id})
        return self._a2a_reply(rid, result=task)

    def _a2a_cancel(self, rid, params):
        task_id = str(params.get("id") or params.get("taskId") or "").strip()
        if not task_id:
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.id", "detail": "缺少任务 id"})
        task = self._a2a_task(task_id)
        if not task:
            return self._a2a_err(rid, -32001, "Task not found", metadata={"taskId": task_id})
        if task["status"]["state"] == "TASK_STATE_CANCELED":
            return self._a2a_reply(rid, result=task)
        if task["status"]["state"] in ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED",
                                       "TASK_STATE_REJECTED"):
            return self._a2a_err(rid, -32002, "Task not cancelable",
                                 metadata={"taskId": task_id,
                                           "state": task["status"]["state"]})
        ok, status = quote_worker.cancel(task_id)
        if status == "canceled":
            ok = True
        if not ok:
            latest = self._a2a_task(task_id) or task
            return self._a2a_err(rid, -32002, "Task not cancelable",
                                 metadata={"taskId": task_id,
                                           "state": latest["status"]["state"]})
        return self._a2a_reply(rid, result=self._a2a_task(task_id))

    def _a2a_list(self, rid, params):
        ctx = str(params.get("contextId") or "").strip()
        if not ctx:
            # 无鉴权的公开端点不提供全量枚举，避免泄露他人 requestId。
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.contextId",
                                  "detail": "ListTasks 必须提供自己的 contextId"})
        if not self._a2a_context_valid(ctx):
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.contextId",
                                  "detail": "contextId 必须是高熵访问能力值"})
        limit, bad = self._a2a_int_param(params, "pageSize", default=50,
                                         minimum=1, maximum=100)
        if bad:
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.pageSize", "detail": bad[1]})
        history_length, bad = self._a2a_int_param(params, "historyLength", default=50)
        if bad:
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.historyLength", "detail": bad[1]})
        include_artifacts = params.get("includeArtifacts", False)
        if not isinstance(include_artifacts, bool):
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.includeArtifacts",
                                  "detail": "必须是布尔值"})
        status_filter = str(params.get("status") or "").strip()
        if status_filter and status_filter not in self.A2A_STATES:
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params.status",
                                  "detail": "不是受支持的 TASK_STATE_* 值"})

        status_timestamp_after = None
        after_value = params.get("statusTimestampAfter")
        if after_value is None:
            # 兼容早期文档中的别名；新客户端应使用规范字段。
            after_value = params.get("lastUpdatedAfter")
        if after_value:
            try:
                dt = datetime.fromisoformat(
                    str(after_value).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                status_timestamp_after = self._a2a_utc_timestamp(dt)
            except ValueError:
                return self._a2a_err(rid, -32602, "Invalid parameters",
                                     {"field": "params.statusTimestampAfter",
                                      "detail": "必须是 ISO 8601 时间"})

        tasks = []
        for req in quote_worker._requests():
            if str(req.get("requestId") or "") == "":
                continue
            task = self._a2a_task(str(req.get("requestId") or ""),
                                  history_length=history_length,
                                  include_artifacts=include_artifacts)
            if not task or task.get("contextId") != ctx:
                continue
            if status_filter and task["status"]["state"] != status_filter:
                continue
            if (status_timestamp_after
                    and task["status"]["timestamp"] < status_timestamp_after):
                continue
            tasks.append(task)
        tasks.sort(key=lambda item: (item["status"]["timestamp"], item["id"]), reverse=True)
        total_size = len(tasks)

        page_token = str(params.get("pageToken") or "").strip()
        if page_token:
            cursor = self._a2a_cursor_decode(page_token)
            if not cursor or cursor.get("contextId") != ctx:
                return self._a2a_err(rid, -32602, "Invalid parameters",
                                     {"field": "params.pageToken",
                                      "detail": "分页令牌无效或不属于当前 contextId"})
            ids = [item["id"] for item in tasks]
            if cursor["after"] not in ids:
                return self._a2a_err(rid, -32602, "Invalid parameters",
                                     {"field": "params.pageToken",
                                      "detail": "分页游标已失效，请从第一页重试"})
            tasks = tasks[ids.index(cursor["after"]) + 1:]

        page = tasks[:limit]
        next_page_token = ""
        if len(tasks) > limit and page:
            next_page_token = self._a2a_cursor_encode(ctx, page[-1]["id"])
        return self._a2a_reply(rid, result={
            "tasks": page,
            "nextPageToken": next_page_token,
            "pageSize": limit,
            "totalSize": total_size,
        })

    def _a2a_post(self):
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type not in ("application/json", "application/a2a+json"):
            return self._a2a_err(None, -32600, "Invalid Request",
                                 {"detail": "Content-Type 必须是 application/json "
                                            "或 application/a2a+json"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > self.MAX_BODY:
            self.close_connection = True
            return self._a2a_err(None, -32600, "Invalid Request",
                                 {"detail": "请求体过大"})
        try:
            payload = json.loads(self._raw_body() or b"{}")
        except ValueError:
            return self._a2a_err(None, -32700, "Parse error")
        if not isinstance(payload, dict):
            return self._a2a_err(None, -32600, "Invalid Request")
        rid = payload.get("id")
        if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
            return self._a2a_err(rid, -32600, "Invalid Request")
        version = (self.headers.get("A2A-Version") or "").strip()
        if version != self.A2A_VERSION:
            return self._a2a_err(rid, -32009, "Version not supported",
                                 {"detail": "请携带请求头 A2A-Version: 1.0"})
        method = payload["method"]
        params = payload.get("params", {})
        if not isinstance(params, dict):
            return self._a2a_err(rid, -32602, "Invalid parameters",
                                 {"field": "params", "detail": "必须是对象"})
        if method == "SendMessage":
            return self._a2a_send(rid, params)
        if method in ("GetTask", "tasks/get"):
            return self._a2a_get_task(rid, params)
        if method in ("CancelTask", "tasks/cancel"):
            return self._a2a_cancel(rid, params)
        if method in ("ListTasks", "tasks/list"):
            return self._a2a_list(rid, params)
        if method in ("SendStreamingMessage", "SubscribeToTask"):
            return self._a2a_err(rid, -32004, "Unsupported operation",
                                 {"detail": "本项目不声明 streaming；请用 SendMessage + GetTask"})
        if method in ("CreateTaskPushNotificationConfig", "GetTaskPushNotificationConfig",
                      "ListTaskPushNotificationConfigs", "DeleteTaskPushNotificationConfig"):
            return self._a2a_err(rid, -32003, "Push notifications not supported")
        if method == "GetExtendedAgentCard":
            return self._a2a_err(rid, -32004, "Unsupported operation",
                                 {"detail": "公开 Agent Card 已包含全部技能"})
        return self._a2a_err(rid, -32601, "Method not found")

    def _health_page(self):
        """健康页：读 health.html 模板并服务端注入实时数值（风格跟随落地页）。"""
        h = HERMES.stats()
        vals = {
            "{{OK}}": "ok",
            "{{VERSION}}": "3.0",
            "{{TIME}}": iso_now(),
            "{{ENGINE}}": str(MODE),
            "{{MODEL}}": str(h.get("model") or "-"),
            "{{WORKERS}}": str(h.get("workers", "-")),
            "{{CALLS}}": str(h.get("calls", 0)),
            "{{FAILURES}}": str(h.get("failures", 0)),
            "{{FAIL_CLS}}": "" if not h.get("failures") else "warn",
            "{{AVG_LATENCY}}": str(h.get("avgLatencyMs", 0)),
        }
        try:
            html = open(os.path.join(BASE_DIR, "health.html"), encoding="utf-8").read()
        except FileNotFoundError:
            return self._json({"error": "health.html missing"}, 404)
        for k, v in vals.items():
            html = html.replace(k, v)
        body = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_body(body)

    def _static(self, rel, ctype):
        """白名单静态文件：仅 index.html / office3d.html / meeting3d.html / vendor 下的 three.js"""
        file = os.path.join(BASE_DIR, rel)
        try:
            body = open(file, "rb").read()
        except FileNotFoundError:
            return self._json({"error": f"{rel} missing"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self._write_body(body)

    def _web_dist(self, rel, immutable=False):
        """提供 Refine 前端构建产物（web/dist）；未命中的路径回退 index.html 以支持 SPA 路由。"""
        # 个人空间软链就挂在 public 下，绝不能走静态兜底：命中一次就等于把所有人
        # 的手机号目录（含 users.db）全量公开。它只走 /my-obsidian/（带会话校验）。
        if os.path.normpath(rel or "").split(os.sep)[0] == "private_obsidian":
            return self._json({"error": "not found"}, 404)
        root = WEB_DIST
        target = os.path.normpath(os.path.join(root, rel or "index.html"))
        if not (target == root or target.startswith(root + os.sep)):
            return self._json({"error": "bad path"}, 404)
        if not os.path.isfile(target):
            # 构建不再复制 public（那里挂着 4.2G 的 downloads 软链），静态资源回落到 public 直取
            # 注意 private_obsidian 已在本函数开头硬拒绝，不会走到这里
            pub = os.path.normpath(os.path.join(WEB_PUBLIC, rel or ""))
            if rel and pub.startswith(WEB_PUBLIC + os.sep) and os.path.isfile(pub):
                return self._serve_media(pub)
            # 带扩展名的是资源请求，不该回退成首页（否则图片 404 时会返回一坨 HTML）
            if os.path.splitext(rel or "")[1]:
                return self._json({"error": "not found"}, 404)
            target = os.path.join(root, "index.html")
        if not os.path.isfile(target):
            return self._json({"error": "web/dist 未构建，先在 web/ 执行 npm run build"}, 404)
        body = open(target, "rb").read()
        self.send_response(200)
        self.send_header("Content-Type", WEB_MIME.get(os.path.splitext(target)[1].lower(),
                                                     "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        if immutable:
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self._write_body(body)

    def _knowledge_assets_view(self, query):
        """知识条目 ↔ 原料/成品 的关联查询。

        ?kb_id=              这条知识挂了哪些资产
        ?asset_kind=&asset_ref=  这份资产被哪些知识引用（反查，补 kb_title）
        """
        q = parse_qs(query or "")
        kb_id = (q.get("kb_id") or [""])[0].strip()
        kind = (q.get("asset_kind") or [""])[0].strip()
        ref = (q.get("asset_ref") or [""])[0].strip()
        kern = self._kernel()
        if not kern.db:
            return {"ok": True, "items": []}
        if kb_id:
            rows = kern.db.list_asset_links(kb_id=kb_id)
        elif ref:
            rows = kern.db.list_asset_links(asset_kind=kind or "raw", asset_ref=ref)
        else:
            rows = kern.db.list_asset_links()
        items = [{"id": r["id"], "kb_id": r["kb_id"], "asset_kind": r["asset_kind"],
                  "asset_ref": r["asset_ref"], "role": r["role"],
                  "note": r.get("note") or "", "created_at": r.get("created_at") or ""}
                 for r in rows]
        if ref and not kb_id:          # 反查时补标题，前端不必再逐条请求
            title_of = {str(k.get("id")): str(k.get("title") or "") for k in kern.knowledge}
            for it in items:
                it["kb_title"] = title_of.get(it["kb_id"], "")
        return {"ok": True, "items": items}

    def _knowledge_questions_view(self, query):
        """问题池：库里只有答案没有疑问，认知就失去生长动力。"""
        q = parse_qs(query or "")
        status = (q.get("status") or [""])[0].strip()
        kern = self._kernel()
        if not kern.db:
            return {"ok": True, "items": [], "counts": {}}
        title_of = {str(k.get("id")): str(k.get("title") or "") for k in kern.knowledge}
        items = [{"id": r["id"], "question": r["question"], "status": r.get("status") or "open",
                  "asked_by": r.get("asked_by") or "", "origin_ref": r.get("origin_ref") or "",
                  "answer_kb_id": r.get("answer_kb_id") or "",
                  "answer_title": title_of.get(str(r.get("answer_kb_id") or ""), ""),
                  "created_at": r.get("created_at") or ""}
                 for r in kern.db.list_questions(status or None)]
        counts = {}
        for it in items:
            counts[it["status"]] = counts.get(it["status"], 0) + 1
        return {"ok": True, "items": items, "counts": counts}

    def _materials_index(self):
        """首页「素材库」清单：读当前用户工作区的 materials.json，改文件下次刷新即生效。"""
        try:
            with open(self._kernel().materials_file, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {"ok": False, "error": "materials.json 缺失", "items": []}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "items": []}
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            items = []
        out = []
        for it in items:
            if not isinstance(it, dict) or not it.get("url"):
                continue
            title = str(it.get("title") or "未命名素材")
            category = str(it.get("category") or "其他")
            out.append({
                "id": str(it.get("id") or ""),
                "title": title,
                "category": category,
                "desc": str(it.get("desc") or ""),
                "url": str(it["url"]),
                "meta": str(it.get("meta") or ""),
                # 三才：素材默认属「地」；显式标注优先，其次按标题/分类关键词推断
                "sancai": SC.norm(it.get("sancai")) or SC.infer(
                    {"title": title, "category": category, "desc": str(it.get("desc") or "")},
                    "material"),
                # 五行五维评分（prototype/asset_score.py --apply 写入 materials.json）
                "score": it.get("score"),
                "grade": it.get("grade"),
            })
        return {"ok": True, "updated": str(data.get("updated") or ""), "items": out}

    def _sancai_overview(self):
        """三才总览：口径（8 显性 / 7 隐性）+ 素材/热点/知识/作品/处理过程 的分布。"""
        ker = self._kernel()
        sources = {}

        def tally(name, items, kind):
            try:
                sources[name] = SC.counts(list(items or []), kind)
            except Exception as e:
                sources[name] = {"error": f"{type(e).__name__}: {e}"}

        tally("knowledge", ker._knowledge_all(), "knowledge")
        tally("hotspot", ker._hotspot_view(10 ** 6), "hotspot")
        try:
            tally("material", self._materials_index().get("items") or [], "material")
        except Exception as e:
            sources["material"] = {"error": f"{type(e).__name__}: {e}"}
        if WK is not None:
            try:
                with ker.lock:
                    approvals = list(ker.approvals)
                idx = ker._factory_works_index()
                factory, step_status = idx if idx else (None, None)
                tally("work", WK.scan(approvals, factory, step_status, self._kernel().db), "work")
            except Exception as e:
                sources["work"] = {"error": f"{type(e).__name__}: {e}"}
        stages = [{"key": st.id, "label": st.name, "sancai": SC.stage_of(st.id)}
                  for st in getattr(PIPE.PIPELINE, "stages", []) or []]
        sources["stage"] = SC.counts(stages, "stage")
        return {"ok": True, "schema": SC.describe(), "sources": sources, "stages": stages}

    def _materials_root_of(self, root_name):
        """解析浏览根，返回 (root, err)。private 的根由会话手机号决定，不接受参数指定别人的目录。"""
        if root_name == "published":
            return os.path.realpath(MATERIALS_ROOT), ""
        if root_name == "factory":
            # 「工厂专区」= OpenMontage 制作工作区（过程性素材：图/视频/音频/分镜），只读浏览
            return os.path.realpath(os.environ.get(
                "OPC_OM_ROOT", "/opt/sefs/OpenMontage/projects")), ""
        if root_name == "downloads":
            # 其它渠道落到 conring/downloads 的文件，经 public/downloads 软链统一浏览
            return os.path.realpath(os.path.join(WEB_PUBLIC, "downloads")), ""
        if root_name == "private":
            root = self._my_private_root()
            if root:
                return root, ""
            if not self._session_user():
                return "", "需要登录后才能查看个人空间"
            return "", "该账号下还没有个人空间目录（conring/users/<手机号>/）"
        if root_name == "collect":
            # 「自动采集」标签 = 个人私有目录 users/<手机号>/downloads（定时采集任务输出）
            root = self._my_private_root()
            if not root:
                if not self._session_user():
                    return "", "需要登录后才能查看自动采集目录"
                return "", "该账号下还没有个人空间目录（conring/users/<手机号>/）"
            d = os.path.join(root, "downloads")
            try:
                os.makedirs(d, exist_ok=True)
            except OSError:
                pass
            return os.path.realpath(d), ""
        return os.path.realpath(os.path.join(self._kernel().vault_dir, "素材")), ""

    def _materials_resolve(self, root_name, rel):
        """根 + 相对路径 → 绝对路径，带越界、隐藏目录、存在性检查（浏览与监听共用一套口径）。"""
        root, err = self._materials_root_of(root_name)
        if err:
            return root, "", err
        full = os.path.realpath(os.path.join(root, rel)) if rel else root
        if full != root and not full.startswith(root + os.sep):
            return root, "", "越界访问"
        # 根目录自身 relpath 结果是 "."，不能当成隐藏目录，否则"共享资料"根永远打不开
        if full != root and any(p.startswith(".") for p in os.path.relpath(full, root).split(os.sep) if p):
            return root, "", "隐藏目录不可访问"
        if not os.path.isdir(full):
            return root, "", "目录不存在"
        return root, full, ""

    def _materials_mcp_index(self):
        """MCP client 上传的素材：只读 mcp/data/opc.db，按当前会话手机号隔离。

        与 materials.json 的「素材清单」是两条数据线：这里列的是外部 Agent
        经 MCP 上传的原始文件；前端按 day 字段分组展示。
        """
        phone = str((self._session_user() or {}).get("phone") or "").strip()
        if not re.fullmatch(r"1[3-9]\d{9}", phone):
            return {"ok": False, "error": "需要登录", "items": []}
        db_path = os.environ.get("OPC_MCP_DB", "/opt/sefs/opc-workbench/mcp/data/opc.db")
        if not os.path.isfile(db_path):
            return {"ok": True, "phone": phone, "items": [], "error": "MCP 素材库尚未建立"}
        try:
            import sqlite3
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
            con.row_factory = sqlite3.Row
            try:
                rows = con.execute(
                    "SELECT id, filename, size, mime, status, reason, created_at "
                    "FROM materials WHERE phone=? ORDER BY created_at DESC LIMIT 500",
                    (phone,)).fetchall()
            finally:
                con.close()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"读取 MCP 素材失败：{type(e).__name__}: {e}",
                    "items": []}
        tz = timezone(timedelta(hours=8))
        items = []
        for r in rows:
            try:
                dt = datetime.fromtimestamp(float(r["created_at"] or 0), tz)
            except (TypeError, ValueError, OSError):
                dt = None
            items.append({
                "id": r["id"], "filename": r["filename"] or r["id"],
                "size": int(r["size"] or 0), "mime": r["mime"] or "",
                "status": r["status"] or "", "reason": r["reason"] or "",
                "day": dt.strftime("%Y-%m-%d") if dt else "未知日期",
                "createdAt": dt.isoformat(timespec="seconds") if dt else "",
                "url": f"/materials/mcp/{r['id']}",
            })
        return {"ok": True, "phone": phone, "items": items}

    def _materials_browse(self, query):
        """素材目录浏览（只列直接子项，不递归、不读文件内容）。

        素材库在系统里有两套根，互不相通，这里同时开放：
          published → MATERIALS_ROOT（materials.json 的 url 指向此处）
          vault     → <vault>/素材（19G 原始素材实际所在地）
        """
        q = parse_qs(query or "")
        root_name = (q.get("root") or ["vault"])[0].strip()
        rel = (q.get("path") or [""])[0].strip().strip("/")
        root, full, err = self._materials_resolve(root_name, rel)
        if err:
            return {"ok": False, "error": err, "root": root_name, "path": rel}
        dirs, files, dir_err = [], [], 0
        try:
            with os.scandir(full) as it:
                for e in it:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir():
                            dirs.append({"name": e.name})
                        else:
                            st = e.stat()
                            files.append({"name": e.name, "size": st.st_size,
                                          "mtime": int(st.st_mtime),
                                          "ext": os.path.splitext(e.name)[1].lower().lstrip(".")})
                    except OSError:
                        dir_err += 1
        except OSError as ex:
            return {"ok": False, "error": f"{type(ex).__name__}: {ex}", "root": root_name, "path": rel}
        if root_name == "private" and not rel:
            # 个人空间根下还躺着 opc.db / media_jobs.db 这类内部库，既不该下载也不该删除，
            # 干脆不列出来，只暴露白名单子目录（工具箱 / obsidian）
            dirs = [d for d in dirs if d["name"] in self.PRIVATE_SUBS]
            files = []
        dirs.sort(key=lambda x: x["name"])
        files.sort(key=lambda x: -x["mtime"])
        # 单文件评分（prototype/asset_score.py --apply 生成）：逐文件回带 score/grade
        try:
            _fs_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "ops", "asset_file_scores.json")
            with open(_fs_path, encoding="utf-8") as _f:
                fscores = json.load(_f).get("files", {})
        except Exception:
            fscores = {}
        if fscores:
            for f in files:
                s = fscores.get(os.path.join(full, f["name"]))
                if s:
                    f["score"], f["grade"] = s["score"], s["grade"]
        # 指纹给前端长轮询用：服务器上直接增删文件时，页面能自己发现并刷新
        keep = self.PRIVATE_SUBS if (root_name == "private" and not rel) else None
        resp = {"ok": True, "root": root_name, "path": rel,
                "dirs": dirs[:300], "files": files[:500], "skipped": dir_err,
                "counts": {"dirs": len(dirs), "files": len(files)},
                "sig": _dir_sig(full, keep)}
        if root_name in ("private", "collect"):
            # 前端拼 /private/<手机号>/... 用；这个值只反映会话本人，不接受外部指定
            resp["phone"] = os.path.basename(self._my_private_root() or "")
        return resp

    def _materials_file_of(self, root_name, rel):
        """根 + 相对路径 → 文件绝对路径（越界、隐藏目录口径与浏览完全一致）。"""
        root, err = self._materials_root_of(root_name)
        if err:
            return "", err
        full = os.path.realpath(os.path.join(root, rel)) if rel else root
        if not full.startswith(root + os.sep):
            return "", "越界访问"
        if any(p.startswith(".") for p in os.path.relpath(full, root).split(os.sep) if p):
            return "", "隐藏目录不可访问"
        if not os.path.isfile(full):
            return "", "文件不存在"
        return full, ""

    def _materials_thumb(self, query):
        """缩略图：图片用 PIL 缩小，视频用 ffmpeg 抽一帧，统一回 JPEG。"""
        q = parse_qs(query or "")
        root_name = (q.get("root") or ["vault"])[0].strip()
        rel_dir = (q.get("path") or [""])[0].strip().strip("/")
        name = (q.get("name") or [""])[0].strip()
        if not name or name.startswith(".") or "/" in name or "\\" in name:
            return self._json({"ok": False, "error": "文件名无效"}, 400)
        rel = f"{rel_dir}/{name}" if rel_dir else name
        full, err = self._materials_file_of(root_name, rel)
        if err:
            return self._json({"ok": False, "error": err}, 404)
        ext = os.path.splitext(name)[1].lower().lstrip(".")
        if ext not in THUMB_IMG and ext not in THUMB_VID:
            return self._json({"ok": False, "error": "该格式不支持缩略图"}, 415)
        out = _thumb_for(full, 420)
        if not out:
            return self._json({"ok": False, "error": "缩略图生成失败"}, 404)
        try:
            with open(out, "rb") as f:
                data = f.read()
        except OSError:
            return self._json({"ok": False, "error": "缩略图读取失败"}, 500)
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        # 私有目录的缩略图不能被共享缓存留下
        self.send_header("Cache-Control", "private, max-age=86400")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _materials_watch(self, query):
        """长轮询：目录没变就挂着，变了立刻回，最多等 25 秒。

        在服务器上直接维护文件（scp、同步盘、命令行删文件）的人不用手动刷新页面。
        目录被删也算"变了"，前端重新拉一次 browse 后会自己回退到上级。
        """
        q = parse_qs(query or "")
        root_name = (q.get("root") or ["vault"])[0].strip()
        rel = (q.get("path") or [""])[0].strip().strip("/")
        want = (q.get("sig") or [""])[0].strip()
        _, full, err = self._materials_resolve(root_name, rel)
        if err:
            return {"ok": True, "changed": True, "sig": ""}
        keep = self.PRIVATE_SUBS if (root_name == "private" and not rel) else None
        deadline = time.time() + 25
        cur = _dir_sig(full, keep)
        while time.time() < deadline:
            if cur != want:
                return {"ok": True, "changed": True, "sig": cur}
            time.sleep(1.0)
            if not os.path.isdir(full):
                return {"ok": True, "changed": True, "sig": ""}
            cur = _dir_sig(full, keep)
        return {"ok": True, "changed": False, "sig": cur}

    def _materials_delete(self, body):
        """删除个人空间里的文件/目录。

        只接受 root=private / collect：
          private → <个人空间>/<白名单子目录（工具箱 / obsidian / downloads）>
          collect → <个人空间>/downloads（「自动采集」标签，path 相对该目录）
        downloads / vault / published 都是公共或共享目录，网页端一律不提供删除，
        那属于管理员在服务器上直接处理的范围。
        """
        root_name = str(body.get("root") or "").strip()
        rel = str(body.get("path") or "").strip().strip("/")
        recursive = bool(body.get("recursive"))
        # 先认人再谈权限：_require_auth 只是运维层 Basic，且本机来源放行，
        # 真正的用户身份在 cookie 会话里，未登录一律 401
        if not self._session_user():
            return self._json({"ok": False, "error": "需要登录"}, 401)
        if root_name not in ("private", "collect"):
            return self._json(
                {"ok": False,
                 "error": "只允许删除个人空间的内容；downloads 等公共目录由管理员在服务器上处理"}, 403)
        if not rel:
            return self._json({"ok": False, "error": "缺少 path"}, 400)
        base = os.path.realpath(self._my_private_root() or "")
        if not base:
            return self._json({"ok": False, "error": "个人空间不可用"}, 403)
        if root_name == "collect":
            root = os.path.realpath(os.path.join(base, "downloads"))
            if not root.startswith(base + os.sep):
                return self._json({"ok": False, "error": "越界路径"}, 403)
            sub = rel
        else:
            segs = [s for s in rel.split("/") if s]
            if not segs or segs[0] not in self.PRIVATE_SUBS:
                return self._json({"ok": False, "error": "该目录不允许经网页删除"}, 403)
            root = os.path.realpath(os.path.join(base, segs[0]))
            sub = "/".join(segs[1:])
        full = os.path.realpath(os.path.join(root, sub)) if sub else root
        if full == root:
            return self._json({"ok": False, "error": "不能删除空间根目录"}, 403)
        if not full.startswith(root + os.sep):
            return self._json({"ok": False, "error": "越界路径"}, 403)
        if any(p.startswith(".") for p in os.path.relpath(full, root).split(os.sep)):
            return self._json({"ok": False, "error": "隐藏项不可删除"}, 403)
        if os.path.islink(full):
            return self._json({"ok": False, "error": "软链不可删除"}, 400)
        if not os.path.exists(full):
            return self._json({"ok": False, "error": "已经不存在了"}, 404)
        is_dir = os.path.isdir(full)
        if is_dir and not recursive:
            # 目录必须显式 recursive：先报数量，让前端二次确认，绝不一次点击删掉整棵子树
            try:
                n = len(os.listdir(full))
            except OSError as ex:
                return self._json({"ok": False, "error": f"{type(ex).__name__}: {ex}"}, 500)
            if n:
                return self._json({"ok": False, "error": f"目录里还有 {n} 项",
                                   "needConfirm": True, "count": n}, 409)
        try:
            if is_dir:
                if recursive:
                    shutil.rmtree(full)
                else:
                    os.rmdir(full)
            else:
                os.remove(full)
        except OSError as ex:
            return self._json({"ok": False, "error": f"{type(ex).__name__}: {ex}"}, 500)
        # 工具箱成品删掉后，作业库里那条记录不该再指向一个必然 404 的地址
        try:
            self._kernel().forget_output(full)
        except Exception as ex:
            print(f"[materials] 清空产物记录失败：{type(ex).__name__}: {ex}", flush=True)
        return self._json({"ok": True, "path": rel, "kind": "dir" if is_dir else "file"})

    # ---------------- 素材「自动采集」：个人定时采集任务 ----------------

    def _collect_ctx(self):
        """当前会话的 (手机号, 工作区目录)；owner 与普通用户都走 users/<手机号>。"""
        user = self._session_user()
        if not user:
            return "", ""
        data_dir = str(user.get("dataDir") or "").strip()
        phone = os.path.basename(os.path.realpath(data_dir)) if data_dir else ""
        return phone, os.path.realpath(data_dir) if data_dir else ""

    def _collect_tasks_get(self):
        if not collector:
            return {"ok": False, "error": "采集模块未启动", "tasks": []}
        phone, data_dir = self._collect_ctx()
        if not phone:
            return {"ok": False, "error": "取不到手机号/工作区", "tasks": []}
        try:
            tasks = collector.list_tasks(data_dir, phone)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "tasks": []}
        return {"ok": True, "tasks": tasks,
                "sources": [{"key": k, "label": v} for k, v in collector.SOURCES],
                "hermes": True}

    def _collect_tasks_post(self, body):
        if not collector:
            return {"ok": False, "error": "采集模块未启动"}
        phone, data_dir = self._collect_ctx()
        if not phone:
            return {"ok": False, "error": "取不到手机号/工作区"}
        payload = body if isinstance(body, dict) else {}
        res = collector.save_task(data_dir, phone, payload)
        if res.get("ok"):
            # 保存即保证输出目录存在，前端切到「自动采集」标签能立刻浏览
            collector.downloads_dir(data_dir)
            print(f"[collect] 任务已保存 phone={phone} id={res['task']['id']}", flush=True)
        return res

    def _collect_delete(self, body):
        if not collector:
            return {"ok": False, "error": "采集模块未启动"}
        phone, data_dir = self._collect_ctx()
        tid = str((body or {}).get("id") or "").strip()
        if not tid:
            return {"ok": False, "error": "缺少 id"}
        return collector.delete_task(data_dir, phone, tid)

    def _collect_run(self, body):
        """立即采集：后台线程跑，HTTP 只回"已开始"，前端靠列表状态刷新。"""
        if not collector:
            return {"ok": False, "error": "采集模块未启动"}
        phone, data_dir = self._collect_ctx()
        tid = str((body or {}).get("id") or "").strip()
        if not tid:
            return {"ok": False, "error": "缺少 id"}
        return collector.trigger(data_dir, phone, tid, lambda dd: _kernel_for(dd))

    def _collect_runs(self, query):
        if not collector:
            return {"ok": False, "error": "采集模块未启动", "runs": []}
        phone, data_dir = self._collect_ctx()
        q = parse_qs(query or "")
        tid = (q.get("taskId") or [""])[0].strip()
        try:
            rows = collector.runs(data_dir, phone, task_id=tid or None, limit=20)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "runs": []}
        return {"ok": True, "runs": rows}

    def _collect_ideas(self, query):
        if not collector:
            return {"ok": False, "error": "采集模块未启动", "ideas": []}
        phone, data_dir = self._collect_ctx()
        q = parse_qs(query or "")
        try:
            limit = int((q.get("limit") or ["50"])[0])
        except ValueError:
            limit = 50
        try:
            rows = collector.ideas(data_dir, "", limit=max(1, min(limit, 200)))
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "ideas": []}
        return {"ok": True, "ideas": rows}

    def _material(self, rel):
        """素材库只读发布：/materials/... → MATERIALS_ROOT/...（限定目录、无隐藏目录）。

        om/ 前缀透传：/materials/om/<slug>/<rel> → OpenMontage projects/<slug>/<rel>，
        「工厂专区」入口（素材页卡片预览用）；OM 是内部制作工作区，比静态发布严一档——要求登录。
        """
        if rel.startswith("mcp/"):
            # MCP client 上传的原始文件：按 material_id 反查路径，只给上传者本人
            mid = rel[len("mcp/"):].strip("/")
            user = self._session_user()
            if not user or not re.fullmatch(r"[A-Za-z0-9_-]+", mid):
                return self._json({"error": "not found"}, 404)
            phone = str(user.get("phone") or "").strip()
            db_path = os.environ.get("OPC_MCP_DB", "/opt/sefs/opc-workbench/mcp/data/opc.db")
            try:
                import sqlite3
                con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
                con.row_factory = sqlite3.Row
                try:
                    row = con.execute(
                        "SELECT phone, path, mime FROM materials WHERE id=?", (mid,)).fetchone()
                finally:
                    con.close()
            except Exception:
                return self._json({"error": "not found"}, 404)
            if not row or row["phone"] != phone:
                return self._json({"error": "not found"}, 404)
            user_root = os.environ.get("OPC_USER_ROOT", USERS_DIR)
            allowed = os.path.realpath(os.path.join(user_root, phone, "mcp", "materials"))
            full = os.path.realpath(str(row["path"] or ""))
            if not full.startswith(allowed + os.sep) or not os.path.isfile(full):
                return self._json({"error": "not found"}, 404)
            if any(p.startswith(".") for p in os.path.relpath(full, allowed).split(os.sep)):
                return self._json({"error": "not found"}, 404)
            ctype = FILE_MIME.get(os.path.splitext(full)[1].lower()) or row["mime"]
            return self._serve_media(full, ctype)
        if rel.startswith("om/"):
            if not self._session_user():
                return self._json({"error": "not found"}, 404)
            om_root = os.path.realpath(os.environ.get(
                "OPC_OM_ROOT", "/opt/sefs/OpenMontage/projects"))
            full = os.path.realpath(os.path.join(om_root, rel[len("om/"):]))
            if not full.startswith(om_root + os.sep) or not os.path.isfile(full):
                return self._json({"error": "not found"}, 404)
            if any(p.startswith(".") for p in os.path.relpath(full, om_root).split(os.sep)):
                return self._json({"error": "not found"}, 404)
            ext = os.path.splitext(full)[1].lower()
            ctype = FILE_MIME.get(ext) or "application/octet-stream"
            return self._serve_media(full, ctype)
        root = os.path.realpath(MATERIALS_ROOT)
        full = os.path.realpath(os.path.join(root, rel))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._json({"error": "not found"}, 404)
        if any(p.startswith(".") for p in os.path.relpath(full, root).split(os.sep)):
            return self._json({"error": "not found"}, 404)
        ext = os.path.splitext(full)[1].lower()
        # 与 /vault/ /private/ 共用同一张表，避免素材库里的 bmp/avif/heic 等被当二进制下载
        ctype = FILE_MIME.get(ext) or {
            ".html": "text/html; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".woff2": "font/woff2",
        }.get(ext, "application/octet-stream")
        return self._serve_media(full, ctype)

    # 对外发布：web/public 下的软链目录 → URL 前缀
    # 工具箱成品已改为私有（落在 conring/users/<手机号>/工具箱），不再从这里公开下发
    PUBLIC_DIRS = {"downloads": "downloads"}

    def _public_file(self, path):
        """/downloads/... → web/public 下的公开软链目录（支持 Range）。"""
        head, _, rest = path.lstrip("/").partition("/")
        sub = self.PUBLIC_DIRS.get(head)
        if not sub:
            return self._json({"error": "not found"}, 404)
        base = os.path.join(WEB_PUBLIC, sub)
        root = os.path.realpath(base)
        full = os.path.realpath(os.path.join(base, rest))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._json({"error": "not found"}, 404)
        if any(p.startswith(".") for p in os.path.relpath(full, root).split(os.sep)):
            return self._json({"error": "not found"}, 404)
        return self._serve_media(full)

    # 个人空间下允许经 web 访问的子目录（白名单，避免 opc.db / media_jobs.db 被下发）
    # downloads = 素材页「自动采集」定时任务的输出目录
    PRIVATE_SUBS = {"工具箱", "obsidian", "downloads"}

    def _my_private_root(self):
        """当前会话用户的个人空间根：conring/users/<手机号>/。

        必须经 public/private_obsidian 软链进入，再校验软链解析结果确实是该用户目录：
        软链被改指别处、或目录不存在，一律返回 None（fail closed，不做任何回退兜底）。
        """
        user = self._session_user()
        if not user:
            return None
        raw = str(user.get("dataDir") or "").strip()
        if not raw:
            return None
        data_dir = os.path.realpath(raw)
        if not os.path.isdir(data_dir):
            return None
        via_link = os.path.realpath(os.path.join(
            WEB_PUBLIC, "private_obsidian", os.path.basename(data_dir)))
        if via_link != data_dir:
            print(f"[private] 软链指向与用户目录不一致，拒绝访问：{via_link} != {data_dir}", flush=True)
            return None
        return data_dir

    def _my_obsidian_root(self):
        """当前会话用户的个人 Obsidian 根：<users>/<手机号>/obsidian。"""
        base = self._my_private_root()
        if not base:
            return None
        want = os.path.join(base, "obsidian")
        return want if os.path.isdir(want) else None

    def _inspiration_scope(self, kern):
        """创意灵感的读取范围：老板读公司共享库，其他人只读自己的空间。

        个人空间以 <dataDir> 为根（obsidian / 素材 / 工具箱 / vault 都在里面），
        不混入公司共享内容。个人空间里只有 obsidian 有独立下载路由，
        其余目录的条目只给内联要点，不做无效链接。
        """
        if getattr(kern, "is_owner", False):
            return kern.vault_dir, "/vault/", "owner", None

        base = self._my_private_root()

        def _link(rel):
            relp = rel.replace(os.sep, "/")
            if relp.startswith("obsidian/"):
                return "/my-obsidian/" + quote(relp[len("obsidian/"):], safe="/")
            return ""

        if base:
            return base, "/vault/", "personal", _link
        return kern.vault_dir, "/vault/", "personal", None

    def _private_file(self, path):
        """/private/<手机号>/<子目录>/... → 只允许本人，且只放行白名单子目录。

        URL 里带手机号是为了可读，但绝不作为身份依据：必须与会话用户的手机号一致，
        不一致直接 404（用 403 会暴露"该号码存在"）。
        """
        head, _, rest = path.lstrip("/").partition("/")
        user = self._session_user()
        base = None
        if user:
            me = os.path.basename(os.path.realpath(str(user.get("dataDir") or "").strip() or "/nonexistent"))
            if not me or head != me:
                return self._json({"error": "not found"}, 404)
            base = self._my_private_root()
        else:
            # 没有 cookie 时用个人默认 token 兜底：APP / 外部工具直接取私有资料，
            # token 存在用户自己的工作目录里，登录时初始化
            given = (parse_qs(urlparse(self.path).query).get("token") or [""])[0]
            if not given:
                return self._json(
                    {"error": "需要登录", "hint": "或在链接后带 ?token=<个人 token>"}, 401)
            cand = os.path.realpath(os.path.join(USERS_DIR, head))
            if not os.path.isdir(cand) or not USERS.private_token_ok(cand, given):
                # 不区分"号码不存在"和"token 错"，避免试探
                return self._json({"error": "not found"}, 404)
            base = cand
        sub, _, rel = rest.partition("/")
        if sub not in self.PRIVATE_SUBS:
            return self._json({"error": "not found"}, 404)
        if not base:
            return self._json({"error": "not found"}, 404)
        root = os.path.realpath(os.path.join(base, sub))
        full = os.path.realpath(os.path.join(root, rel))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._json({"error": "not found"}, 404)
        if any(p.startswith(".") for p in os.path.relpath(full, root).split(os.sep)):
            return self._json({"error": "not found"}, 404)
        return self._serve_media(full)

    def _my_obsidian_file(self, rel):
        """/my-obsidian/... → 会话用户的 obsidian 目录（登录态 + 手机号隔离，支持 Range）。"""
        root = self._my_obsidian_root()
        if not root:
            return self._json({"error": "需要登录"}, 401)
        full = os.path.realpath(os.path.join(root, rel))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._json({"error": "not found"}, 404)
        if any(p.startswith(".") for p in os.path.relpath(full, root).split(os.sep)):
            return self._json({"error": "not found"}, 404)
        return self._serve_media(full)

    def _vault(self, rel):
        """交付物只读发布：/vault/... → 当前用户 vault/...，支持 Range（视频拖动进度条要用）。"""
        # 未登录不给任何 vault 内容：/api/* 已有会话校验，静态资源同样必须校验，
        # 否则组织编制/会议纪要/交付物可被同网段任意人直接下载（404 不暴露存在性）
        if not self._session_user():
            return self._json({"error": "not found"}, 404)
        vault_root = self._kernel().vault_dir
        root = os.path.realpath(vault_root)
        full = os.path.realpath(os.path.join(vault_root, rel))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._json({"error": "not found"}, 404)
        # 登录凭据与隐藏目录不对外发布
        rel_parts = os.path.relpath(full, root).split(os.sep)
        rel_str = "/".join(rel_parts)
        # 台账 / 凭据 / 运维手册一律不发布：含账号、端口、凭据位置与恢复步骤，
        # 等于给攻击者一张地图（2026-11-16 加）。正常交付物走 素材/ 与 项目 目录，不受影响。
        if (full == os.path.realpath(CRED_FILE)
                or any(p.startswith(".") for p in rel_parts)
                or "运维手册" in rel_str
                or re.search(r"(台账|凭据|拓扑)\.md$", rel_str)):
            return self._json({"error": "not found"}, 404)
        return self._serve_media(full)

    def _serve_media(self, full, ctype=None):
        """只读下发一个已通过越界检查的文件：支持 Range（含 bytes=-N 尾段），非 Range 分块（不整文件入内存）。"""
        ext = os.path.splitext(full)[1].lower()
        ctype = ctype or FILE_MIME.get(ext, "application/octet-stream")
        size = os.path.getsize(full)
        if getattr(self, "_head_only", False):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        m = re.match(r"bytes=(\d*)-(\d*)$", (self.headers.get("Range") or "").strip())
        start, end = 0, size - 1
        partial = False
        unsatisfiable = False
        if m and (m.group(1) or m.group(2)):
            if not m.group(1):
                # bytes=-N 表示"最后 N 个字节"。以前当成 0-N 处理，
                # 返回的是文件头 N 字节，图片/视频只能解出最前面一小块（"只显示一部分"就是这个原因）
                n = int(m.group(2) or 0)
                start, end = max(0, size - n), size - 1
            else:
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            end = min(end, size - 1)
            if start >= size or start > end:
                unsatisfiable = True
            else:
                partial = True
        self.send_response(416 if unsatisfiable else (206 if partial else 200))
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        # 图片/视频/PDF/文本一律 inline：新窗口打开时是"看"，而不是被浏览器下载
        self.send_header("Content-Disposition",
                         "inline" if INLINE_MIME.match(ctype) else "attachment")
        self.send_header("Cache-Control", "no-cache")
        if unsatisfiable:
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if partial:
            with open(full, "rb") as f:
                f.seek(start)
                body = f.read(end - start + 1)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        # 非 Range 请求分块下发：素材里有上 G 的 mp4，整文件读入会打满内存
        self.send_header("Content-Length", str(size))
        self.end_headers()
        try:
            with open(full, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 256 * 1024)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _comfy_preview(self, spec):
        """返回节点当前执行任务的最新预览帧（JPEG）；无帧时 204。"""
        port = spec.split("/", 1)[0].strip("/")
        body = b""
        if port in ("8188", "8189"):
            try:
                import ops_monitor as _OM
                st = _OM._COMFY_WS.get(port) or {}
                if st.get("preview") and st.get("curPid"):
                    body = st["preview"]
            except Exception:
                body = b""
        self.send_response(200 if body else 204)
        self.send_header("Content-Type", "image/jpeg" if body else "text/plain")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _proxy_media(self, url):
        """只读媒体流代理：透传 Range（视频拖动播放）与长度/类型头，流式写回。"""
        headers = {}
        rng = self.headers.get("Range")
        if rng:
            headers["Range"] = rng
        try:
            req = _UrlRequest(url, headers=headers)
            with _urlopen(req, timeout=15) as resp:
                self.send_response(resp.status)
                for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    v = resp.headers.get(h)
                    if v:
                        self.send_header(h, v)
                self.send_header("Cache-Control", "private, max-age=600")
                self.end_headers()
                shutil.copyfileobj(resp, self.wfile, 64 * 1024)
        except Exception as e:
            try:
                self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 502)
            except Exception:
                pass

    def _proxy_json(self, url):
        """只读 JSON 代理（Backlot 看板等无 CORS 头的内网服务）；失败返回 502 结构。"""
        try:
            with _urlopen(url, timeout=4) as resp:
                return self._json(json.loads(resp.read(240000).decode("utf-8", "replace")))
        except Exception as e:
            return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 502)

    def _proxy_geohub(self):
        """MetaHubGeo 同源反代：/geohub/* → 127.0.0.1:9130/*。

        GEO 中枢是独立工程（/opt/sefs/MetaHubGeo），这里只做同源转发，
        让 /app 的入口页可以 iframe 嵌入，且复用工作台登录态。
        """
        raw_path = urlparse(self.path).path
        qs = urlparse(self.path).query
        if raw_path == "/geohub":
            # 补尾斜杠，保证前端相对路径（api/...）解析到 /geohub/api/...
            self.send_response(302)
            self.send_header("Location", "/geohub/" + (("?" + qs) if qs else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        suffix = raw_path[len("/geohub"):] if raw_path.startswith("/geohub") else "/"
        if not suffix.startswith("/"):
            suffix = "/" + suffix
        target = "http://127.0.0.1:9130" + (suffix or "/") + (("?" + qs) if qs else "")

        data = None
        if self.command in ("POST", "PUT", "PATCH", "DELETE"):
            length = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(length) if length else b""

        headers = {"Accept": self.headers.get("Accept") or "*/*"}
        ctype = self.headers.get("Content-Type")
        if ctype:
            headers["Content-Type"] = ctype
        try:
            req = _UrlRequest(target, data=data, headers=headers, method=self.command)
            with _urlopen(req, timeout=120) as resp:
                body = resp.read()
                status = resp.status
                resp_type = resp.headers.get("Content-Type") or "application/octet-stream"
        except _HTTPError as e:
            body = e.read()
            status = e.code
            resp_type = e.headers.get("Content-Type") or "application/json"
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False,
                               "error": f"MetaHubGeo 不可用：{type(e).__name__}: {e}"}, 502)

        self.send_response(status)
        self.send_header("Content-Type", resp_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # ---------- 外部 Agent 个人 API key：登录后按手机号自助领取 ----------
    def _mcp_key_context(self):
        phone = str((self._session_user() or {}).get("phone") or "").strip()
        if not re.fullmatch(r"1[3-9]\d{9}", phone):
            return None, self._json({"ok": False,
                                     "error": "当前账号未绑定手机号，无法领取 MCP key"}, 400)
        mcp_dir = os.path.normpath(os.path.join(BASE_DIR, "..", "mcp"))
        if mcp_dir not in sys.path:
            sys.path.insert(0, mcp_dir)
        from opc_mcp import auth as m_auth, config as m_config
        from opc_mcp.store import Store as McpStore
        m_config.USER_ROOT = Path(OWNER_DATA_DIR).parent   # 与工作台 dataDir 同源
        return (phone, m_auth, m_config, McpStore(m_config.DB_PATH)), None

    @staticmethod
    def _mcp_key_view(row):
        def fmt(ts):
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else None
        return {
            "id": row["id"], "key_id": row["id"],
            "label": row.get("label") or "", "source": row.get("source") or "",
            "createdAt": fmt(row["created_at"]), "lastUsed": fmt(row.get("last_used")),
            "expiresAt": fmt(row.get("expires_at")),
            "enabled": bool(row.get("enabled", 1)), "revoked": bool(row.get("revoked", 0)),
        }

    def _mcp_key_get(self):
        ctx, err = self._mcp_key_context()
        if err:
            return err
        phone, _auth, m_conf, store = ctx
        try:
            rows = store.api_keys(phone)
            active = [r for r in rows if not r["revoked"] and r.get("enabled", 1)]
            current = active[0] if active else None
            items = [self._mcp_key_view(r) for r in rows]
            return self._json({
                "ok": True, "phone": phone, "configured": bool(current),
                "keys": items, "count": len(rows), "activeCount": len(active),
                # 兼容旧领 key 页：仍回显最新一把有效 key 的摘要
                "key_id": current["id"] if current else None,
                "label": (current.get("label") or "") if current else "",
                "created_at": self._mcp_key_view(current)["createdAt"] if current else None,
                "last_used": self._mcp_key_view(current)["lastUsed"] if current else None,
                "note": "新增 key 不会覆盖旧 key；key 只存哈希，页面无法回显完整内容。",
                "dataDir": str(m_conf.phone_root(phone)),
                "vault": str(m_conf.user_vault(phone)),
                "mcp_url": "https://ai.boraydata.com/mcp",
                "upload_url": "https://ai.boraydata.com/conring/upload/",
                "apply_url": m_conf.KEY_APPLY_URL,
            })
        finally:
            store.db.close()

    def _mcp_key_post(self, body):
        ctx, err = self._mcp_key_context()
        if err:
            return err
        phone, m_auth, m_conf, store = ctx
        try:
            action = str(body.get("action") or "create").lower()
            if action not in ("create", "update", "revoke"):
                return self._json({"ok": False,
                                   "error": "action 需为 create/update/revoke（旧 rotate 等同 create，不再覆盖旧 key）"}, 400)

            # 单 key 管理：改开关/名称/来源/有效期/撤销，必须带 id 且属于当前手机号
            if action in ("update", "revoke"):
                key_id = body.get("id") or body.get("key_id")
                if not key_id:
                    return self._json({"ok": False, "error": "update/revoke 需提供 id"}, 400)
                row = store.api_key(key_id)
                if not row or row["phone"] != phone:
                    return self._json({"ok": False, "error": "key 不存在或不属于当前账号"}, 403)
                if action == "revoke":
                    store.revoke_api_key(key_id=key_id)
                    return self._json({"ok": True, "revoked": True, "id": int(key_id)})
                days = body.get("days")
                expires_at = time.time() + float(days) * 86400 if days not in (None, "") else None
                updated = store.update_api_key(
                    key_id, phone=phone,
                    label=body.get("label"), source=body.get("source"),
                    enabled=(None if body.get("enabled") is None else bool(body.get("enabled"))),
                    expires_at=expires_at,
                    clear_expires=bool(body.get("forever")))
                return self._json({"ok": True, "item": self._mcp_key_view(updated)})

            # create：追加新 key，不撤销任何旧 key；来源标注名称
            key = "opc_" + secrets.token_urlsafe(32)
            source = str(body.get("source") or "").strip().lower()[:40]
            label = str(body.get("label") or "").strip()[:80]
            if not label:
                label = {"workbuddy": "WorkBuddy", "doubao": "豆包",
                         "cli": "命令行", "": "工作台自助领取"}.get(source, source or "工作台自助领取")
            days = body.get("days")
            expires_at = time.time() + float(days) * 86400 if days not in (None, "") else None
            row = store.add_api_key(phone, m_auth.hash_key(key), label,
                                    source=source or None, expires_at=expires_at)
            return self._json({
                "ok": True, "phone": phone, "configured": True, "revoked": False,
                "key": key, "key_id": row["id"], "label": label, "source": source,
                "expiresAt": self._mcp_key_view(row)["expiresAt"],
                "mcp_url": "https://ai.boraydata.com/mcp",
                "header": "X-Mail-Agent: " + key,
                "doubao_url": "https://ai.boraydata.com/conring/opc/%s/mcp" % key,
                "note": "新 key 已追加，旧 key 仍然有效；key 只显示这一次，请立即复制。",
                "apply_url": m_conf.KEY_APPLY_URL,
            })
        finally:
            store.db.close()

    # ---------- 用户中心：基本信息 / 参数设置 / 数据资产导出与导入 ----------

    _ASSET_LABELS = {
        "opc.db": ("过程数据库", "trace / 审批 / 成本 / 消息记录"),
        "materials.json": ("素材清单", "首页素材库索引"),
        "素材": ("素材文件", "视频 / 音频 / 图片等个人素材"),
        "vault": ("知识库与工作文档", "知识库 / 热点采集 / 交付物 / 会议纪要 / 邮件"),
        "workspace": ("运行时与设置", "运行态日志与用户中心参数"),
        "logs": ("日志", "运行日志"),
        "员工名册.md": ("AI 员工编制", "名册快照"),
    }

    def _sessions_touch(self, phone, **fields):
        """更新某手机号全部在线会话的用户信息（改名/邮箱/头像后立即生效）。"""
        with SESS_LOCK:
            for rec in SESSIONS.values():
                if rec["user"].get("phone") == phone:
                    rec["user"].update({k: v for k, v in fields.items() if v is not None})

    def _account_profile_save(self, body):
        """修改个人基本资料（姓名 / 邮箱）：仅注册用户（存量账号由公司凭据文件管理）。"""
        user = self._session_user() or {}
        if user.get("tenant") != "self":
            return self._json({"ok": False, "error":
                "存量账号的基本信息由 公司/登录凭据.md 管理，用户中心暂不开放修改"}, 403)
        phone = str(user.get("phone") or "")
        name = str(body.get("name") or "").strip()[:24]
        email = str(body.get("email") or "").strip()[:64]
        if not name:
            return self._json({"ok": False, "error": "姓名不能为空"}, 400)
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            return self._json({"ok": False, "error": "邮箱格式不正确"}, 400)
        con = USERS._users_conn()
        try:
            with con:
                con.execute("UPDATE users SET name=?, email=? WHERE phone=?",
                            (name, email, phone))
        finally:
            con.close()
        self._sessions_touch(phone, name=name, email=email)
        ORG._org_audit(user, "account-profile", phone, f"name={name} email={email or '-'}")
        return self._json({"ok": True, "user": {**user, "name": name, "email": email}})

    _AVATAR_TYPES = {b"\x89PNG": ("png", "image/png"),
                     b"\xff\xd8\xff": ("jpg", "image/jpeg"),
                     b"RIFF": ("webp", "image/webp")}

    def _account_avatar_upload(self):
        """上传头像照片（png/jpg/webp，≤5MB）：存到个人工作区，回写注册表与会话。"""
        user = self._session_user() or {}
        if user.get("tenant") != "self":
            return self._json({"ok": False, "error": "存量账号暂不支持修改头像"}, 403)
        phone = str(user.get("phone") or "")
        raw = self._raw_body()
        if not raw:
            return self._json({"ok": False, "error": "请求体为空（应上传图片文件）"}, 400)
        if len(raw) > 5 * 1024 * 1024:
            return self._json({"ok": False, "error": "图片超过 5MB 上限"}, 413)
        ext = ctype = None
        for magic, (e, ct) in self._AVATAR_TYPES.items():
            if raw.startswith(magic):
                ext, ctype = e, ct
                break
        if not ext:
            return self._json({"ok": False, "error": "仅支持 png / jpg / webp 图片"}, 400)
        fname = f"avatar.{ext}"
        ws = os.path.join(data_dir := os.path.abspath(
            str(user.get("dataDir") or OWNER_DATA_DIR)), "workspace")
        os.makedirs(ws, exist_ok=True)
        with open(os.path.join(ws, fname), "wb") as f:
            f.write(raw)
        # 清掉其他格式的旧头像，避免展示旧图
        for e, _ in self._AVATAR_TYPES.values():
            if e != ext:
                try:
                    os.remove(os.path.join(ws, f"avatar.{e}"))
                except OSError:
                    pass
        con = USERS._users_conn()
        try:
            with con:
                con.execute("UPDATE users SET avatar=? WHERE phone=?", (fname, phone))
        finally:
            con.close()
        self._sessions_touch(phone, avatar="/api/account/avatar")
        ORG._org_audit(user, "account-avatar", phone, fname)
        return self._json({"ok": True, "avatar": "/api/account/avatar"})

    def _account_avatar_get(self):
        """读取当前用户头像（无头像 404）。"""
        user = self._session_user() or {}
        if user.get("tenant") != "self":
            return self._json({"ok": False, "error": "not found"}, 404)
        data_dir = os.path.abspath(str(user.get("dataDir") or OWNER_DATA_DIR))
        ws = os.path.join(data_dir, "workspace")
        for e, ct in self._AVATAR_TYPES.values():
            p = os.path.join(ws, f"avatar.{e}")
            if os.path.exists(p):
                self.send_response(200)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(os.path.getsize(p)))
                self.send_header("Cache-Control", "private, max-age=60")
                self.end_headers()
                with open(p, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, 64 * 1024)
                return
        return self._json({"ok": False, "error": "not found"}, 404)

    # ---------- 共享热点消息流：定时采集（公用区域）+ 用户订阅 ----------
    _SUBSCRIBE_KEYS = {"hn", "github", "douyin", "kuaishou"}

    def _subscriptions(self, data_dir):
        try:
            with open(os.path.join(data_dir, "workspace", "subscriptions.json"),
                      encoding="utf-8") as f:
                subs = json.load(f)
            if isinstance(subs, list):
                return [s for s in subs if s in self._SUBSCRIBE_KEYS]
        except Exception:
            pass
        return []   # 未订阅 = 查看全部

    def _hotspot_feed_view(self):
        subs = self._subscriptions(os.path.abspath(
            str((self._session_user() or {}).get("dataDir") or OWNER_DATA_DIR)))
        view = hotspot_feed.feed_view(limit=120)
        mine = [s for s in view["sources"] if s["id"] in subs] if subs else []
        return {"ok": True, "sources": view["sources"], "items": view["items"],
                "subscribed": subs, "subscribedItems": [s["id"] for s in mine]}

    def _hotspot_categories_view(self):
        """热点分类表（订阅页直接展示的清单）：分类说明 + 各源的采集说明与运行状态。"""
        subs = self._subscriptions(os.path.abspath(
            str((self._session_user() or {}).get("dataDir") or OWNER_DATA_DIR)))
        view = hotspot_feed.categories_view()
        view["subscribed"] = subs
        return view

    # ---------- 消息中心 · 桌面精灵（小秘书对话：文字 / 语音 / 文件） ----------
    _CHAT_AUDIO_EXT = {"wav", "mp3", "ogg", "m4a", "amr", "webm", "aac", "flac"}
    _CHAT_FILE_MAX = 25 * 1024 * 1024
    # 小秘书可以指挥 Web 端跳转的页面白名单（整页跳转 window.location.assign）
    _CHAT_NAV = {"/", "/materials", "/inspiration", "/ops", "/works", "/factory", "/hotspots",
                 "/knowledge", "/messages", "/org", "/account", "/account/assets",
                 "/account/settings", "/account/help", "/office", "/meeting"}
    _CHAT_FILES_RE = re.compile(
        r"[\w\u4e00-\u9fa5\-]+\.(wav|webm|mp3|m4a|ogg|flac|aac|png|jpg|jpeg|gif|pdf|txt|md|docx|xlsx|pptx|zip)", re.I)
    _CHAT_MIME = {"wav": "audio/wav", "webm": "audio/webm", "mp3": "audio/mpeg",
                  "m4a": "audio/mp4", "ogg": "audio/ogg", "flac": "audio/flac",
                  "aac": "audio/aac", "png": "image/png", "jpg": "image/jpeg",
                  "jpeg": "image/jpeg", "gif": "image/gif", "pdf": "application/pdf",
                  "txt": "text/plain; charset=utf-8", "md": "text/plain; charset=utf-8",
                  "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                  "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                  "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                  "zip": "application/zip"}

    def _chat_dir(self):
        d = os.path.join(OWNER_DATA_DIR, "workspace", "chat")
        os.makedirs(d, exist_ok=True)
        return d

    # 统一消息通道的来源：Web 桌面精灵 / APP 语音模式共用同一套线程与流水线
    _CHAT_SOURCE_TITLES = {"web": "Web · 小秘书", "app": "APP · 小秘书", "mcp": "MCP · 外部 Agent"}
    _CHAT_SOURCE_LABELS = {"web": "Web 消息中心", "app": "APP 语音模式", "mcp": "MCP 外部 Agent"}

    def _chat_source(self, qs):
        """query 里的 source（web / app），非法值一律按 web 处理。"""
        raw = (qs.get("source") or ["web"])[0].strip().lower()
        return raw if raw in self._CHAT_SOURCE_TITLES else "web"

    def _chat_put_inbound(self, db, *, modality, content, content_kind="text",
                          meta=None, asr=None, source="web"):
        """老板发来的一条消息 → <source>:secretary 线程；返回线程 ID。

        Web 桌面精灵与 APP 语音模式走同一个入口：入库后小秘书立即给一条「收到」回执，
        正式回复由后台任务完成后再异步到达（SSE chat.message + /api/chat/messages 可查）。
        """
        tid = f"{source}:secretary"
        now = iso_now()
        db.chat_upsert_thread(tid, source, self._CHAT_SOURCE_TITLES.get(source, "小秘书"),
                              [{"id": "boss", "name": "老板"},
                               {"id": "secretary", "name": "小秘书"}], now, now)
        db.chat_insert({"thread_id": tid, "source": source, "modality": modality,
                        "direction": "inbound", "sender_id": "boss", "sender_name": "老板",
                        "content": str(content)[:4000], "content_kind": content_kind,
                        "origin_table": "chat_web", "origin_id": uid("cw"),
                        "asr": asr, "meta": meta, "created_at": now})
        # 即时回执
        if modality == "voice":
            ack = f"收到，老板。已听到「{str(content)[:24]}」，马上处理。"
        elif modality == "file":
            ack = f"收到，老板。《{(meta or {}).get('name', '文件')}》已收到，马上查看。"
        else:
            ack = "收到，老板。马上处理，稍后向你汇报。"
        k = self._kernel()
        db.chat_insert({"thread_id": tid, "source": source, "modality": "text",
                        "direction": "outbound", "sender_id": "secretary",
                        "sender_name": k.agents.get("secretary", {}).get("name", "小秘书"),
                        "content": ack, "content_kind": "text",
                        "origin_table": "chat_web", "origin_id": uid("cw"),
                        "meta": {"ack": 1}, "created_at": iso_now()})
        k.emit("chat.message", "", {"threadId": tid, "source": source,
                                    "direction": "outbound", "content": ack, "ack": 1})
        return tid

    def _chat_reply_async(self, k, tid, user_text, note="", source="web"):
        """后台调小秘书（hermes）回复；回复落库 + TTS 语音 + SSE 推送。"""
        chat_dir = self._chat_dir()
        secret_name = k.agents.get("secretary", {}).get("name", "小秘书")
        channel = self._CHAT_SOURCE_LABELS.get(source, "Web 消息中心")

        def work():
            reply, audio, err, nav = "", "", "", ""
            try:
                task = user_text if not note else f"{user_text}\n（附带：{note}）"
                data, meta = k.call_agent(
                    "secretary",
                    f"老板通过{channel}给你发来一条消息，请直接回应或执行：\n{task}",
                    context=f"这是老板的私人指令通道（{channel}）。回复简短口语化、先给结论；"
                            "老板在 Web 端能看到你引用的资料链接。需要查资料/操作网页可用 browser_exec。"
                            "如果老板想看某个页面（报表/工厂/作品等），用 navigate 给出页面路径，"
                            "老板的浏览器会自动整页跳转过去展示。",
                    schema={"summary": "给老板的回复文本（≤200字，先结论）", "done": "是否已完成，布尔",
                            "detail": "可选：执行结果细节或资料出处",
                            "navigate": "可选：老板要看页面路径，仅限 / /inspiration /works /factory "
                                        "/hotspots /knowledge /ops /messages 之一"})
                if isinstance(data, dict):
                    reply = str(data.get("summary") or data.get("reply")
                                or data.get("detail") or "").strip()
                    nav_cand = str(data.get("navigate") or "").strip()
                    if nav_cand in self._CHAT_NAV and nav_cand != "/":
                        nav = nav_cand
                if not reply:
                    reply = "（我没有得出有效结论，请换种说法再试一次）"
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                print(f"[chat] 小秘书处理失败：{err}", flush=True)
                reply = f"我这边处理出错了（{type(e).__name__}），请稍后再试或换个说法。"
            try:
                wav = voice_bridge.tts_synthesize(reply, os.path.join(
                    chat_dir, f"{datetime.now(TZ).strftime('%Y%m%d-%H%M%S')}-reply.wav"))
                if wav:
                    audio = f"/chat-files/{os.path.basename(wav)}"
            except Exception as e:
                print(f"[chat] TTS 失败：{type(e).__name__}: {e}", flush=True)
            try:
                now = iso_now()
                k.db.chat_insert({
                    "thread_id": tid, "source": source, "modality": "voice" if audio else "text",
                    "direction": "outbound", "sender_id": "secretary", "sender_name": secret_name,
                    "content": reply, "content_kind": "text",
                    "origin_table": "chat_web", "origin_id": uid("cw"), "reply_to": None,
                    "meta": {"audio": audio, "error": err, "navigate": nav}, "created_at": now})
                k.emit("chat.message", "", {"threadId": tid, "source": source,
                                            "direction": "outbound", "content": reply[:160],
                                            "audio": audio, "navigate": nav})
            except Exception as e:
                print(f"[chat] 回复落库失败：{type(e).__name__}: {e}", flush=True)

        threading.Thread(target=work, daemon=True).start()

    def _notify_boss(self, text, level="info", source="ops", voice=True):
        """内部通知：写入小秘书线程 + SSE 推送；voice=True 时额外 TTS 语音播报。

        只给本机调用方（CTO 巡检、cron、运维脚本）用；不对公网开放（非回环需登录）。
        返回 spoken=False 表示 TTS 失败，调用方应降级为纯邮件。
        """
        k = self._kernel()
        db = k.db
        if not db:
            raise ValueError("过程库未启用，无法播报")
        tid = "web:secretary"
        now = iso_now()
        db.chat_upsert_thread(tid, "web", "Web · 小秘书",
                              [{"id": "boss", "name": "老板"},
                               {"id": "secretary", "name": "小秘书"}], now, now)
        audio = ""
        err = ""
        spoken = str(text)                     # 语音/正文统一用中文任务名，不念裸 trace
        try:
            import task_names as TN
            spoken = TN.speech(text, db)
        except Exception:                      # noqa: BLE001
            pass
        if voice:
            try:
                wav = voice_bridge.tts_synthesize(
                    spoken[:300], os.path.join(
                        self._chat_dir(), f"{datetime.now(TZ).strftime('%Y%m%d-%H%M%S')}-alert.wav"))
                if wav:
                    audio = f"/chat-files/{os.path.basename(wav)}"
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"
                print(f"[notify] TTS 失败：{err}", flush=True)
        secret = k.agents.get("secretary", {}).get("name", "小秘书")
        body = f"【{level.upper()}】{spoken}"
        db.chat_insert({"thread_id": tid, "source": "web",
                        "modality": "voice" if audio else "text",
                        "direction": "outbound", "sender_id": "secretary",
                        "sender_name": secret, "content": body[:4000], "content_kind": "text",
                        "origin_table": "chat_web", "origin_id": uid("cw"), "reply_to": None,
                        "meta": {"alert": 1, "level": level, "source": source,
                                 "audio": audio, "error": err}, "created_at": iso_now()})
        k.emit("chat.message", "", {"threadId": tid, "source": "web",
                                    "direction": "outbound", "content": body[:160],
                                    "audio": audio, "alert": 1, "level": level})
        return {"threadId": tid, "audio": audio, "spoken": bool(audio),
                "level": level, "source": source}

    def _content_enqueue(self, full, name, source, preset_text=""):
        """附件/语音 → 素材内容化队列。入队失败绝不影响原上传/聊天流程。"""
        try:
            import material_content as MC
            phone = str((self._session_user() or {}).get("phone") or "")
            res = MC.enqueue(full, filename=name, source=source, phone=phone,
                             preset_text=preset_text)
            if res.get("ok"):
                MC.kick()
        except Exception as e:  # noqa: BLE001
            print(f"[content] 入队失败：{type(e).__name__}: {e}", flush=True)

    def _chat_file(self, name):
        """读取 workspace/chat 下老板自己的聊天附件（realpath 防目录穿越）。"""
        if not self._CHAT_FILES_RE.fullmatch(name):
            return None
        base = os.path.realpath(self._chat_dir())
        full = os.path.realpath(os.path.join(base, name))
        if not full.startswith(base + os.sep) or not os.path.isfile(full):
            return None
        ext = name.rsplit(".", 1)[-1].lower()
        mime = self._CHAT_MIME.get(ext, "application/octet-stream")
        try:
            with open(full, "rb") as f:
                return mime, f.read()
        except OSError:
            return None

    def _secretary_brief(self):
        """出场播报：小秘书登录问候 + 最新消息摘要（热点/留言/报告，逐项降级）。"""
        k = self._kernel()
        items = []
        try:
            feed = hotspot_feed.feed_view(limit=6)
            for it in (feed.get("items") or [])[:2]:
                title = str(it.get("title") or "").strip()
                if title:
                    items.append({"kind": "hotspot",
                                  "text": f"{it.get('sourceName') or it.get('source') or '热点'}：{title[:56]}"})
        except Exception:
            pass
        try:
            if k.db:
                rows = k.db.chat_messages(thread="web:secretary", limit=5)
                last = [r for r in rows if r.get("direction") == "outbound"]
                if last:
                    items.append({"kind": "chat",
                                  "text": f"我上次留言：{str(last[-1].get('content'))[:56]}"})
        except Exception:
            pass
        try:
            rep = next((r for r in reversed(k.reports or [])
                        if isinstance(r, dict) and r.get("title")), None)
            if rep:
                items.append({"kind": "report", "text": f"最新报告：{str(rep.get('title'))[:56]}"})
        except Exception:
            pass
        if not items:
            items = [{"kind": "idle", "text": "各系统运行正常，随时吩咐。"}]
        return {"ok": True, "greeting": "老板好，小秘书上线了，今日要点：", "items": items[:4]}

    def _chat_binary_post(self, path):
        """二进制直传路由：/api/asr（只识别）、/api/chat/voice（语音消息）、/api/chat/upload（文件）。"""
        if not self._owner_only():
            return
        k = self._kernel()
        # /api/asr 只做识别、不落库，过程库没启用也能用
        if not k.db and path != "/api/asr":
            return self._json({"ok": False, "enabled": False, "error": "过程库未启用"}, 503)
        try:
            blob = self._raw_body()
            if not blob:
                return self._json({"ok": False, "error": "请求体为空"}, 400)
            if len(blob) > self._CHAT_FILE_MAX:
                return self._json({"ok": False, "error": "超过 25MB 上限"}, 413)
            qs = parse_qs(urlparse(self.path).query)
            source = self._chat_source(qs)
            stamp = datetime.now(TZ).strftime("%Y%m%d-%H%M%S")
            if path in ("/api/asr", "/api/chat/voice"):
                ext = (qs.get("ext") or ["webm"])[0].strip().lower()
                if ext not in self._CHAT_AUDIO_EXT:
                    ext = "webm"
                fname = f"{stamp}-voice.{ext}"
                with open(os.path.join(self._chat_dir(), fname), "wb") as f:
                    f.write(blob)
                # APP 语音模式：先单独识别（/api/asr），拿到文字后让老板决定发文字还是发语音，
                # 发语音时把已识别的文字一起带回来（text=...），整条链路只做一次 ASR。
                preset = (qs.get("text") or [""])[0].strip()
                if path == "/api/chat/voice":
                    self._content_enqueue(os.path.join(self._chat_dir(), fname),
                                          fname, "web-voice", preset)
                transcript = preset
                if not transcript:
                    try:
                        transcript = voice_bridge.asr_transcribe(
                            base64.b64encode(blob).decode())
                    except Exception as e:
                        return self._json({"ok": False,
                                           "error": f"语音识别失败：{type(e).__name__}"}, 502)
                    transcript = (transcript or "").strip()
                    if not transcript:
                        return self._json({"ok": False, "error": "没有识别到语音内容"}, 400)
                if path == "/api/asr":
                    # 纯识别：不建线程、不触发回复，只把音频留档并把文字交给客户端确认
                    return self._json({"ok": True, "transcript": transcript,
                                       "audio": f"/chat-files/{fname}",
                                       "bytes": len(blob)})
                tid = self._chat_put_inbound(k.db, modality="voice", content=transcript,
                                             asr=1, meta={"audio": f"/chat-files/{fname}"},
                                             source=source)
                self._chat_reply_async(k, tid, transcript, note="这是一条语音消息的转写",
                                       source=source)
                return self._json({"ok": True, "threadId": tid, "transcript": transcript})
            # /api/chat/upload
            name = (qs.get("name") or ["附件"])[0]
            name = os.path.basename(name.replace("\\", "/"))[:80] or "附件"
            fname = f"{stamp}-{re.sub(r'[\\/:*?\"<>|]', '_', name)}"
            if not self._CHAT_FILES_RE.fullmatch(fname):
                fname = f"{stamp}-file.bin"
            with open(os.path.join(self._chat_dir(), fname), "wb") as f:
                f.write(blob)
            self._content_enqueue(os.path.join(self._chat_dir(), fname), name, "web-file")
            tid = self._chat_put_inbound(k.db, modality="file", content=f"发来文件：{name}",
                                         content_kind="file",
                                         meta={"file": f"/chat-files/{fname}", "name": name,
                                               "size": len(blob)}, source=source)
            self._chat_reply_async(k, tid, f"老板发来了一个文件：{name}（{len(blob)} 字节）",
                                   note="文件已存到你的工作区 chat 目录，可先确认能否读取并给老板反馈",
                                   source=source)
            return self._json({"ok": True, "threadId": tid, "file": fname})
        except Exception as e:
            return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    def _hotspot_subscribe(self, body):
        subs = body.get("sources")
        if not isinstance(subs, list):
            return self._json({"ok": False, "error": "sources 应为源 ID 数组"}, 400)
        subs = [s for s in subs if s in self._SUBSCRIBE_KEYS]
        data_dir = os.path.abspath(str((self._session_user() or {}).get("dataDir") or OWNER_DATA_DIR))
        os.makedirs(os.path.join(data_dir, "workspace"), exist_ok=True)
        with open(os.path.join(data_dir, "workspace", "subscriptions.json"),
                  "w", encoding="utf-8") as f:
            json.dump(subs, f, ensure_ascii=False, indent=2)
        user = self._session_user() or {}
        ORG._org_audit(user, "hotspot-subscribe", str(user.get("phone") or ""), ",".join(subs) or "全部")
        return self._json({"ok": True, "subscribed": subs})

    def _raw_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        return self.rfile.read(n) if n > 0 else b""

    def _send_file(self, path, filename):
        """附件下载：流式写回 + Content-Disposition（UTF-8 文件名）。"""
        size = os.path.getsize(path)
        quoted = quote(filename)
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition",
                         f"attachment; filename*=UTF-8''{quoted}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile, 256 * 1024)

    def _send_audio(self, path, extra_headers=None, content_type="audio/wav"):
        """试听用：inline 返回音频，不弹下载框。"""
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile, 128 * 1024)

    def _account_assets(self, data_dir):
        """数据资产清单：按顶层条目聚合文件数与体积（全部打包进导出 zip）。"""
        items = []
        for name, (label, desc) in self._ASSET_LABELS.items():
            full = os.path.join(data_dir, name)
            if not os.path.exists(full):
                continue
            files, total = 0, 0
            if os.path.isdir(full):
                for dp, dn, fn in os.walk(full):
                    dn[:] = [d for d in dn if not d.startswith(".")]
                    files += len(fn)
                    for f in fn:
                        try:
                            total += os.path.getsize(os.path.join(dp, f))
                        except OSError:
                            pass
            else:
                files, total = 1, os.path.getsize(full)
            items.append({"key": name, "label": label, "desc": desc,
                          "files": files, "bytes": total, "included": True})
        return items, sum(i["bytes"] for i in items), sum(i["files"] for i in items)

    _SETTING_DEFAULTS = {"sound": True, "autoRefreshSec": 15, "signature": ""}

    def _account_settings(self, data_dir):
        path = os.path.join(data_dir, "workspace", "settings.json")
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
        except Exception:
            saved = {}
        return {**self._SETTING_DEFAULTS, **saved}

    def _account_settings_save(self, data_dir, patch):
        merged = self._account_settings(data_dir)
        for key in self._SETTING_DEFAULTS:
            if key in patch:
                merged[key] = patch[key]
        merged["autoRefreshSec"] = max(5, min(120, int(merged.get("autoRefreshSec") or 15)))
        merged["signature"] = str(merged.get("signature") or "")[:50]
        merged["sound"] = bool(merged.get("sound"))
        os.makedirs(os.path.join(data_dir, "workspace"), exist_ok=True)
        with open(os.path.join(data_dir, "workspace", "settings.json"),
                  "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=2)
        return merged

    def _account_export(self):
        """一键导出：过程库（sqlite backup 保证一致性）+ 素材 + vault + 名册 → zip 下载。"""
        user = self._session_user() or {}
        data_dir = os.path.abspath(str(user.get("dataDir") or OWNER_DATA_DIR))
        phone = str(user.get("phone") or user.get("name") or "user")
        tmp_fd, tmp_path = tempfile.mkstemp(prefix="opc-export-", suffix=".zip")
        os.close(tmp_fd)
        try:
            with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
                manifest = {"version": 1, "phone": phone, "exportedAt": iso_now(),
                            "dataDir": os.path.basename(data_dir), "items": []}
                for name in sorted(os.listdir(data_dir)):
                    full = os.path.join(data_dir, name)
                    if name == "opc.db":
                        # 过程库一致性快照（含 WAL 数据）
                        try:
                            import sqlite3
                            src = sqlite3.connect(full, timeout=5)
                            snap = tmp_path + ".db"
                            with src:
                                src.backup(snap)
                            src.close()
                            zf.write(snap, "opc.db")
                            os.remove(snap)
                        except Exception as e:
                            zf.write(full, "opc.db")
                            print(f"[export] {phone} 过程库快照失败（直拷）：{e}", flush=True)
                    elif name.endswith(("-wal", "-shm")):
                        continue
                    elif os.path.isdir(full):
                        for dp, dn, fn in os.walk(full):
                            dn[:] = [d for d in dn if not d.startswith(".")]
                            for f in fn:
                                p = os.path.join(dp, f)
                                zf.write(p, os.path.relpath(p, data_dir))
                    else:
                        zf.write(full, name)
                    manifest["items"].append(name)
                zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            ORG._org_audit(user, "account-export", phone, f"items={len(manifest['items'])}")
            fname = f"opc-{phone}-{iso_now()[:10]}.zip"
            return self._send_file(tmp_path, fname)
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    _IMPORT_MAX = 512 * 1024 * 1024   # 上传 zip 上限 512MB

    def _account_import(self):
        """上传 zip → 校验 → 替换个人数据 → 重置内核（下次访问按新数据重建）。"""
        user = self._session_user() or {}
        data_dir = os.path.abspath(str(user.get("dataDir") or OWNER_DATA_DIR))
        raw = self._raw_body()
        if not raw:
            return self._json({"ok": False, "error": "请求体为空（应上传 zip 文件）"}, 400)
        if len(raw) > self._IMPORT_MAX:
            return self._json({"ok": False, "error": "压缩包超过 512MB 上限"}, 413)
        import zipfile as _zip
        try:
            zf = _zip.ZipFile(io.BytesIO(raw))
        except Exception as e:
            return self._json({"ok": False, "error": f"不是有效的 zip 文件：{type(e).__name__}"}, 400)
        names = zf.namelist()
        # zip-slip 防护：拒绝绝对路径 / 路径穿越 / 符号链接
        for n in names:
            if n.startswith("/") or ".." in n.replace("\\", "/").split("/") or ":" in n:
                return self._json({"ok": False, "error": f"压缩包含不安全路径：{n}"}, 400)
        if not ("manifest.json" in names or "opc.db" in names):
            return self._json({"ok": False, "error": "压缩包缺少 manifest.json / opc.db，"
                               "请使用本系统导出的资产包"}, 400)
        # 解压到暂存目录，校验通过后逐项替换
        staging = tempfile.mkdtemp(prefix="opc-import-")
        try:
            zf.extractall(staging)
            if "manifest.json" in names:
                try:
                    json.loads(open(os.path.join(staging, "manifest.json"),
                                    encoding="utf-8").read())
                except ValueError:
                    return self._json({"ok": False, "error": "manifest.json 损坏"}, 400)
            imported = []
            for name in sorted(set(names)):
                top = name.split("/")[0]
                if top in imported or top in ("manifest.json",) or top.endswith(("-wal", "-shm")):
                    continue
                src = os.path.join(staging, top)
                if not os.path.exists(src):
                    continue
                dst = os.path.join(data_dir, top)
                if os.path.isdir(src):
                    shutil.rmtree(dst, ignore_errors=True)
                elif top == "opc.db":
                    for suffix in ("-wal", "-shm"):
                        try:
                            os.remove(dst + suffix)
                        except OSError:
                            pass
                try:
                    shutil.move(src, dst)
                    imported.append(top)
                except OSError as e:
                    return self._json({"ok": False, "error": f"写入 {top} 失败：{e}"}, 500)
            _kernel_reset(data_dir)
            ORG._org_audit(user, "account-import", str(user.get("phone") or ""),
                       f"items={','.join(imported)}")
            print(f"[users] {user.get('phone')} 导入个人数据 {len(imported)} 项", flush=True)
            return self._json({"ok": True, "imported": imported,
                               "note": "个人数据已替换，工作台数据在下次刷新时按新数据重建"})
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _factory_step(self, spec):
        """车间工位详情：/api/factory/step/<trace_id>/<stage_id> → 工位记录 + 时间段内事件。"""
        parts = spec.split("/", 1)
        if len(parts) != 2:
            return {"ok": False, "error": "路径格式：/api/factory/step/<trace_id>/<stage_id>"}
        trace_id, stage_id = parts[0], parts[1]
        if not self._kernel().db:
            return {"ok": False, "error": "过程库未启用（OPC_DB=0）"}
        step = self._kernel().db.workshop_step(trace_id, stage_id)
        if not step:
            return {"ok": False, "error": "step not found"}
        started, finished = step.get("started_at") or "", step.get("finished_at") or ""
        # 工位边界各放宽 2 秒：缓冲写库/同一秒内的事件不至于被时间窗切掉
        lo = _iso_shift(started, -2) if started else ""
        hi = _iso_shift(finished, +2) if finished else iso_now()   # 进行中：取到当前时刻
        events = self._kernel().db.trace_events_between(trace_id, lo, hi)
        artifacts = []
        if WK is not None:
            try:
                idx = self._kernel()._factory_works_index()
                artifacts = WK.step_artifacts(trace_id, stage_id, (idx or (None,))[0])
            except Exception as e:
                print(f"[factory] 阶段成果扫描失败：{type(e).__name__}: {e}", flush=True)
        return {"ok": True, "step": _step_view(step),
                "events": events, "artifacts": artifacts,
                "traceId": trace_id, "stageId": stage_id}

    def _trace(self, trace):
        ker = self._kernel()
        with ker.lock:
            msgs = [m for m in ker.messages if m.get("traceId") == trace]
            contents = [c for c in ker.contents if c.get("traceId") == trace]
            meta = dict(ker.traces.get(trace) or {})
            known = trace in ker.traces or bool(msgs) or bool(contents)
            out = None
            if known:
                out = {"traceId": trace, "meta": meta,
                       "messages": msgs, "contents": contents,
                       "approvals": [a for a in ker.approvals if a.get("traceId") == trace],
                       "reports": [r for r in ker.reports if r.get("traceId") == trace],
                       "knowledge": [k for k in ker.knowledge if k.get("traceId") == trace],
                       "messageCount": len(msgs)}
        # 查库必须在锁外：_trace_from_db 要新开连接读 SQLite，持锁查库时 emit() 抢不到锁，
        # 一次慢查询就能让所有 SSE 推送集体卡住（表现为前端"实时流停了"）
        if out is None:
            return self._trace_from_db(trace) if ker.db else None
        # 内存里没有这条 trace 的元数据（重启后）或事件：从过程库补齐
        if ker.db:
            db_meta, events = self._db_trace_parts(trace)
            if not out["meta"] and db_meta:
                out["meta"] = db_meta
            if events:
                out["events"] = events
                out["source"] = "db+mem" if msgs else "db"
        return out

    def _db_trace_parts(self, trace):
        row = self._kernel().db.trace_row(trace)
        if not row:
            return None, []

        def dec(value):
            try:
                return json.loads(value) if value else None
            except (TypeError, ValueError):
                return value

        meta = {"traceId": row.get("trace_id"), "status": row.get("status"),
                "startedAt": row.get("started_at"), "closedAt": row.get("closed_at"),
                "engine": row.get("engine"),
                "hotspot": {"id": row.get("hotspot_id"), "title": row.get("hotspot_title")}}
        for src, dst in (("review_gate", "reviewGate"), ("review_history", "reviewHistory"),
                         ("hermes", "hermes"), ("meta", "meta")):
            if row.get(src):
                meta[dst] = dec(row[src])
        if row.get("abort_reason"):
            meta["abortReason"] = row["abort_reason"]
        return meta, self._kernel().db.trace_events(trace, 500)

    def _trace_from_db(self, trace):
        """内存已随重启清空的历史 trace：从过程库还原骨架 + 事件序列。"""
        meta, events = self._db_trace_parts(trace)
        if meta is None:
            return None
        return {"traceId": trace, "meta": meta, "events": events,
                "messages": [e["data"] for e in events
                             if e.get("kind") == "message" and isinstance(e.get("data"), dict)],
                "contents": [], "approvals": [], "reports": [], "knowledge": [],
                "messageCount": sum(1 for e in events if e.get("kind") == "message"),
                "source": "db"}

    def _sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        q = queue.Queue(maxsize=500)
        self._kernel().bus.subscribe(q)

        def chunk(payload):
            raw = payload.encode()
            self.wfile.write(f"{len(raw):X}\r\n".encode() + raw + b"\r\n")
            self.wfile.flush()

        try:
            chunk(f"data: {json.dumps({'kind': 'state', 'traceId': '', 'at': iso_now(), 'data': self._kernel().snapshot()}, ensure_ascii=False)}\n\n")
            last = time.time()
            while True:
                try:
                    env = q.get(timeout=1.0)
                    chunk(f"data: {json.dumps(env, ensure_ascii=False)}\n\n")
                except queue.Empty:
                    if time.time() - last > 10:
                        chunk(f"data: {json.dumps({'kind': 'heartbeat', 'at': iso_now(), 'traceId': '', 'data': {}}, ensure_ascii=False)}\n\n")
                        last = time.time()
        except (BrokenPipeError, ConnectionResetError, ValueError):
            pass
        finally:
            try:
                self._kernel().bus.unsubscribe(q)
            finally:
                try:
                    self.wfile.write(b"0\r\n\r\n")   # 客户端先断时这里必抛 BrokenPipe
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

    def do_POST(self):
        self._strip_proxy_prefix()
        path = urlparse(self.path).path
        if not self._require_auth():
            return
        # GEO / A2A 可见性中枢（MetaHubGeo）：/geohub/api/run 等写操作
        if path == "/geohub" or path.startswith("/geohub/"):
            return self._proxy_geohub()
        # 公开询价/下单：不要求登录，Agent 与人类共用同一入口
        if path == "/api/quote":
            return self._quote_submit()
        # A2A 1.0 JSON-RPC：公开发现 + 任务提交/查询；能力边界见 /a2a-guide
        if path in ("/a2a", "/a2a/v1"):
            return self._a2a_post()
        # 内部紧急通知：CTO/巡检脚本在本机调用，让小秘书给老板语音播报（邮件之外的强提醒）
        if path == "/api/notify/boss":
            body = self._body()
            text = str(body.get("text") or "").strip()
            if not text:
                return self._json({"ok": False, "error": "text 不能为空"}, 400)
            try:
                res = self._notify_boss(text, str(body.get("level") or "info"),
                                        str(body.get("source") or "ops"),
                                        voice=bool(body.get("voice", True)))
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": True, **res})
        # 二进制直传路由（不走 JSON 解析，body 是原始音频/文件）
        # /api/asr：APP 语音模式的「只识别」；/api/chat/voice：语音消息；/api/chat/upload：文件
        if path in ("/api/asr", "/api/chat/voice", "/api/chat/upload"):
            return self._chat_binary_post(path)
        # 图生视频首帧：无损直传（先于 _body() 拦截，否则 body 会被当 JSON 预读成空）
        if path == "/api/toolbox/frame":
            try:
                name = self._kernel().toolbox_save_frame(self._raw_body())
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": True, "frame": name})
        # 音色克隆：body 是原始录音字节，名称/参考文本走 query（同 frame，先于 _body() 拦截）
        if path == "/api/toolbox/voice/clone":
            q = parse_qs(urlparse(self.path).query)
            name = (q.get("name") or [""])[0].strip()[:24]
            text = (q.get("text") or [""])[0].strip()
            u = self._session_user() or {}
            owner = str(u.get("name") or u.get("phone") or "")[:20]
            try:
                res = self._kernel().toolbox_clone_voice(self._raw_body(), name, text, owner)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": True, **res})
        if path == "/api/toolbox/voice/delete":
            vid = str(self._body().get("id") or "").strip()
            try:
                self._kernel().toolbox_delete_voice(vid)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": True, "id": vid})
        # 音色微调：body 可为空（只按方向调），换新录音时是原始音频字节；参数走 query
        if path == "/api/toolbox/voice/tune":
            q = parse_qs(urlparse(self.path).query)
            vid = (q.get("id") or [""])[0].strip()
            direction = (q.get("direction") or [""])[0].strip()
            text = (q.get("text") or [""])[0].strip()
            try:
                res = self._kernel().toolbox_tune_voice(vid, direction, self._raw_body(), text)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": True, **res})
        if path == "/api/toolbox/voice/undo":
            vid = str(self._body().get("id") or "").strip()
            try:
                res = self._kernel().toolbox_undo_voice(vid)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": True, **res})
        body = self._body()
        # 素材页删除：只放行个人空间（工具箱 / obsidian / downloads），公共目录一律拒绝
        if path == "/api/materials/delete":
            return self._materials_delete(body)
        # 素材「自动采集」：保存/删除任务、立即采集
        if path == "/api/collect/tasks":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._collect_tasks_post(body))
        if path == "/api/collect/delete":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._collect_delete(body))
        if path == "/api/collect/run":
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            return self._json(self._collect_run(body))
        # 知识图谱关系边的人工维护：确认 AI 抽取结果 / 手动连边 / 删除
        if path == "/api/knowledge/relations":
            action = str(body.get("action") or "upsert").strip().lower()
            rel_id = str(body.get("id") or "").strip()
            kern = self._kernel()
            if action == "delete":
                if not rel_id:
                    return self._json({"ok": False, "error": "缺少 id"}, 400)
                if kern.db:
                    kern.db.delete_relation(rel_id)
                    kern.db.flush()
                return self._json({"ok": True, "id": rel_id})
            src = str(body.get("src") or "").strip()
            dst = str(body.get("dst") or "").strip()
            if not src or not dst or src == dst:
                return self._json({"ok": False, "error": "src/dst 不能为空或相同"}, 400)
            known = {str(k.get("id")) for k in kern.knowledge}
            if src not in known or dst not in known:
                return self._json({"ok": False, "error": "src/dst 必须是已存在的知识条目"}, 400)
            a, b = (src, dst) if src < dst else (dst, src)
            rid = f"{a}|{b}"
            if kern.db:
                kern.db.upsert_relation({"id": rid, "src": src, "dst": dst,
                                         "kind": str(body.get("kind") or "manual"),
                                         "label": str(body.get("label") or "人工关联"),
                                         "weight": 1, "origin": "manual", "confirmed": True})
                kern.db.flush()
            return self._json({"ok": True, "id": rid})
        # 资料 ↔ 认知：把原料/成品挂到知识条目上
        if path == "/api/knowledge/assets":
            kern = self._kernel()
            if not kern.db:
                return self._json({"ok": False, "error": "数据库未就绪"}, 500)
            action = str(body.get("action") or "upsert").strip().lower()
            if action == "delete":
                lid = str(body.get("id") or "").strip()
                if not lid:
                    return self._json({"ok": False, "error": "缺少 id"}, 400)
                kern.db.delete_asset_link(lid)
                kern.db.flush()
                return self._json({"ok": True, "id": lid})
            kid = str(body.get("kb_id") or "").strip()
            ref = str(body.get("asset_ref") or "").strip()
            kind = str(body.get("asset_kind") or "raw").strip()
            role = str(body.get("role") or "evidence").strip()
            if kind not in ("raw", "work"):
                return self._json({"ok": False, "error": "asset_kind 只支持 raw / work"}, 400)
            if role not in ("evidence", "applied", "produced", "verified", "refutes"):
                return self._json({"ok": False, "error": "role 不在允许范围"}, 400)
            known = {str(k.get("id")) for k in kern.knowledge}
            if kid not in known:
                return self._json({"ok": False, "error": "kb_id 必须是已存在的知识条目"}, 400)
            if not ref:
                return self._json({"ok": False, "error": "asset_ref 不能为空"}, 400)
            lid = kern.db.upsert_asset_link({"kb_id": kid, "asset_kind": kind,
                                             "asset_ref": ref, "role": role,
                                             "note": str(body.get("note") or "")})
            kern.db.flush()
            return self._json({"ok": True, "id": lid})
        # 问题池：提问 / 标记已被某条知识回答
        if path == "/api/knowledge/questions":
            kern = self._kernel()
            if not kern.db:
                return self._json({"ok": False, "error": "数据库未就绪"}, 500)
            action = str(body.get("action") or "upsert").strip().lower()
            if action == "answer":
                qid = str(body.get("id") or "").strip()
                akid = str(body.get("answer_kb_id") or "").strip()
                if not qid:
                    return self._json({"ok": False, "error": "缺少 id"}, 400)
                cur = [q for q in kern.db.list_questions() if q["id"] == qid]
                if not cur:
                    return self._json({"ok": False, "error": "问题不存在"}, 404)
                old = cur[0]
                kern.db.upsert_question({"id": qid, "question": old["question"],
                                         "status": "answered" if akid else "open",
                                         "asked_by": old.get("asked_by"),
                                         "origin_ref": old.get("origin_ref"),
                                         "answer_kb_id": akid})
                kern.db.flush()
                return self._json({"ok": True, "id": qid})
            text = str(body.get("question") or "").strip()
            if not text:
                return self._json({"ok": False, "error": "问题不能为空"}, 400)
            qid = kern.db.upsert_question({"question": text,
                                           "asked_by": str(body.get("asked_by") or ""),
                                           "origin_ref": str(body.get("origin_ref") or "")})
            kern.db.flush()
            return self._json({"ok": True, "id": qid})
        # 声音车间：同步配音 / BGM 选择 / 同步混音（前端在线等待，不进队列）
        if path in ("/api/factory/workshop/tts", "/api/factory/workshop/tts/confirm",
                    "/api/factory/workshop/bgm/select", "/api/factory/workshop/mix",
                    "/api/factory/workshop/mix/confirm"):
            if not self._session_user():
                return self._json({"ok": False, "error": "需要登录"}, 401)
            kern = self._kernel()
            try:
                if path == "/api/factory/workshop/tts":
                    res = kern.workshop_tts_sync(
                        body.get("channel") or "", body.get("voice") or "",
                        body.get("text") or "", body.get("params"))
                elif path == "/api/factory/workshop/tts/confirm":
                    res = kern.workshop_tts_confirm(body.get("id") or "")
                elif path == "/api/factory/workshop/bgm/select":
                    res = kern.workshop_bgm_select(body.get("id") or "",
                                                   body.get("volume") if body.get("volume") is not None else 0.16)
                elif path == "/api/factory/workshop/mix":
                    res = kern.workshop_mix_sync(body.get("voiceId") or "",
                                                 body.get("bgmId") or "", body.get("volume"))
                else:
                    res = kern.workshop_mix_confirm(body.get("id") or "")
                return self._json({"ok": True, **res})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        # 工具箱：手工提交单技能任务，进 media_jobs 队列，成品落个人空间 工具箱/（私有）
        if path == "/api/toolbox/jobs":
            try:
                kern = self._kernel()
                params = body.get("params")
                res = kern.toolbox_run(
                    kind=body.get("kind"),
                    channels=body.get("channels") or [],
                    prompt=body.get("prompt") or "",
                    line=body.get("line") or "",
                    sec=body.get("sec") or 0,
                    params=params if isinstance(params, dict) else {},
                    frame=body.get("frame") or "",
                )
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            jobs = res.get("jobs") or []
            warn = res.get("warnings") or []
            note = (f"已发布 {len(jobs)} 条任务到工厂，成品完成后在「素材」中查看"
                    if jobs else "任务未入队")
            return self._json({"ok": bool(jobs), "note": note, "warnings": warn,
                               "traceId": res.get("traceId"),
                               "outDir": res.get("outDir"), "jobs": jobs})
        # 远程视频作业：提交 / 审批（MCP 个人 key 或登录会话）
        if path.startswith("/api/video/jobs"):
            if not body and int(self.headers.get("Content-Length") or 0) > 0:
                return self._json({"ok": False, "error": "请求体不是合法 JSON"}, 400)
            actor = self._video_actor()
            if not actor:
                return self._json({"ok": False, "error": "需要登录或 MCP 个人 key"}, 401)
            parts = path.strip("/").split("/")
            try:
                kern = self._kernel()
                if len(parts) == 3:
                    res = kern.video_submit(
                        actor, body.get("brief") or "", body.get("requirements") or "",
                        body.get("project") or "", body.get("sourceRefs"),
                        body.get("idempotencyKey") or "")
                    return self._json({"ok": True, **res})
                if len(parts) == 5 and parts[4] == "approve":
                    res = kern.video_approve(parts[3], actor,
                                             body.get("decision") or "approve")
                    return self._json({"ok": True, **res})
                if len(parts) == 5 and parts[4] == "cancel":
                    res = kern.video_cancel(parts[3], actor, body.get("reason") or "")
                    return self._json({"ok": True, **res})
            except video_jobs.Busy as e:
                return self._json({"ok": False, "error": "流水线忙", "detail": str(e)[:200],
                                   "retry_after_sec": 30}, 409)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except PermissionError as e:
                return self._json({"ok": False, "error": str(e)}, 403)
            except KeyError:
                return self._json({"ok": False, "error": "作业不存在"}, 404)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": False, "error": "not found"}, 404)
        if path == "/api/register":
            return self._register(body)
        # ---------- 用户中心：参数设置 / 数据导入 ----------
        if path == "/api/account/settings":
            user = self._session_user() or {}
            data_dir = os.path.abspath(str(user.get("dataDir") or OWNER_DATA_DIR))
            if not isinstance(body, dict):
                return self._json({"ok": False, "error": "参数应为对象"}, 400)
            merged = self._account_settings_save(data_dir, body)
            ORG._org_audit(user, "account-settings", str(user.get("phone") or ""),
                       json.dumps({k: merged[k] for k in merged}, ensure_ascii=False)[:160])
            return self._json({"ok": True, "settings": merged})
        if path == "/api/account/import":
            try:
                return self._account_import()
            except Exception as e:
                return self._json({"ok": False, "error": f"导入失败：{type(e).__name__}: {e}"}, 500)
        if path == "/api/account/profile":
            return self._account_profile_save(body)
        if path == "/api/account/avatar":
            return self._account_avatar_upload()
        if path == "/api/hotspot/subscribe":
            return self._hotspot_subscribe(body)
        # ---------- 资产盘点（知识库管理）：手动补跑一次（默认每日凌晨自动执行） ----------
        if path == "/api/asset/inventory/run":
            if not self._owner_only():
                return
            return self._json(asset_audit.trigger(self._kernel()))
        # ---------- 消息中心 · 桌面精灵（小秘书对话，Web / APP 共用） ----------
        if path in ("/api/chat/send", "/api/chat/voice", "/api/chat/upload"):
            if not self._owner_only():
                return
            if not self._kernel().db:
                return self._json({"ok": False, "enabled": False, "error": "过程库未启用"}, 503)
            try:
                if path == "/api/chat/send":
                    text = str(body.get("text") or "").strip()
                    if not text:
                        return self._json({"ok": False, "error": "消息内容不能为空"}, 400)
                    source = self._chat_source(
                        parse_qs(urlparse(self.path).query))
                    if str(body.get("source") or "").strip().lower() in self._CHAT_SOURCE_TITLES:
                        source = str(body["source"]).strip().lower()
                    tid = self._chat_put_inbound(
                        self._kernel().db, modality="text", content=text, source=source)
                    self._chat_reply_async(self._kernel(), tid, text, source=source)
                    return self._json({"ok": True, "threadId": tid})
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/login":
            return self._login(body)
        if path == "/api/logout":
            tok = self._cookie_token()
            with SESS_LOCK:
                SESSIONS.pop(tok, None)
            USERS.session_drop(tok)
            return self._json({"ok": True},
                              cookie=f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
        user = self._session_user()
        if not user:
            return self._json({"error": "unauthorized", "login": "/login"}, 401)
        if path == "/api/mcp-key":
            return self._mcp_key_post(body)
        # ---------- 组织配置写入（仅老板） ----------
        if path.startswith("/api/org/"):
            if user.get("role") != "老板":
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅老板可修改制度、岗位、人员、性格、技能与记忆"}, 403)
            return self._org_save(path, body, user)
        if path == "/api/patrol":
            try:
                return self._json({"ok": True, **self._kernel().patrol()})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
        if path == "/api/hotspots/inject":
            try:
                trace, hotspot = self._kernel().inject_hotspot(body.get("title"), body.get("tags"), body.get("score"))
            except BusyError as e:
                return self._json({"ok": False, "error": str(e), "busy": True,
                                   "traceId": e.traceId}, 409)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            return self._json({"ok": True, "traceId": trace, "hotspot": hotspot})
        if path == "/api/inspiration/produce":
            if user.get("role") != "老板":
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅老板可从创意灵感发起制作"}, 403)
            try:
                trace, hotspot = self._kernel().inject_idea(body.get("idea") or {},
                                                    body.get("requirements") or "")
            except BusyError as e:
                return self._json({"ok": False, "error": str(e), "busy": True,
                                   "traceId": e.traceId}, 409)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            return self._json({"ok": True, "traceId": trace, "hotspot": hotspot,
                               "note": "已进入 hermes 流水线（制作评估起跑），指令已同步 CCO"})
        # 重发：按 trace 重提分镜素材（assets）或从指定阶段重出片（render）
        if path == "/api/render/resend":
            if user.get("role") != "老板":
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅老板可重发制作需求"}, 403)
            try:
                res = self._kernel().resend_render(
                    body.get("traceId"), body.get("action") or "assets",
                    body.get("shots"), body.get("stage") or "render",
                    body.get("prompts"), body.get("project") or "")
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            return self._json(res)
        # ---------- 分镜工作台：手工编辑 / 多渠道并发启动 / 启停重试 / 环节多次启动 ----------
        if path.startswith("/api/factory/"):
            if user.get("role") != "老板":
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅老板可操作分镜工作台与手工启动环节"}, 403)
            k = self._kernel()
            try:
                if path == "/api/factory/shots/save":
                    rec = k.factory_shot_save(
                        body.get("traceId"), body.get("itemId"), body.get("shotNo"),
                        body.get("fields") or body)
                    return self._json({"ok": True, "shot": {
                        "shotNo": rec.get("shot_no"), "prompt": rec.get("prompt") or "",
                        "line": rec.get("line") or "",
                        "channels": json.loads(rec.get("channels") or "[]"),
                        "params": json.loads(rec.get("params") or "{}")}})
                if path == "/api/factory/jobs/start":
                    return self._json(k.factory_run(
                        body.get("traceId"), body.get("itemId") or "",
                        body.get("kind") or "image", body.get("channels") or [],
                        body.get("shots"), body.get("params") or {}))
                if path == "/api/factory/jobs/cancel":
                    return self._json(k.factory_cancel(body.get("jobIds") or []))
                if path == "/api/factory/jobs/retry":
                    return self._json(k.factory_retry(body.get("jobIds") or []))
                if path == "/api/factory/stage/start":
                    return self._json({"ok": True, "launch": k.factory_stage_start(
                        body.get("traceId"), body.get("stage"))})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": False, "error": f"未知工厂操作：{path}"}, 404)
        if path == "/api/meetings":
            try:
                trace, hs = self._kernel().inject_hotspot(body.get("title"), body.get("tags"), body.get("score"))
            except BusyError as e:
                return self._json({"ok": False, "error": str(e), "busy": True,
                                   "traceId": e.traceId}, 409)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            return self._json({"ok": True, "traceId": trace, "meeting": "daily_topic", "hotspot": hs})
        if path.startswith("/api/approvals/"):
            if user.get("role") != "老板":
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅老板可审批（含开工与发布）"}, 403)
            decision = str(body.get("decision") or "")
            if decision not in ("approve", "reject"):
                return self._json({"ok": False, "error": "invalid decision",
                                   "expected": "approve|reject"}, 400)
            appr = self._kernel().decide_approval(path.rsplit("/", 1)[-1], decision, user.get("name", ""))
            if not appr:
                return self._json({"error": "approval not found"}, 404)
            return self._json({"ok": True, "approval": appr})
        # ---------- GEO 配置：保存白名单文件 / 一键部署到静态承载目录 ----------
        if path in ("/api/geo/file", "/api/geo/deploy"):
            if not self._owner_only():
                return
            if not self._owner_tenant():
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "GEO 配置只对存量公司空间开放"}, 403)
            user = self._session_user() or {}
            actor = str(user.get("name") or user.get("phone") or "")[:40]
            try:
                if path == "/api/geo/file":
                    key = str(body.get("key") or "")
                    content = body.get("content")
                    if not isinstance(content, str):
                        raise ValueError("content 必须是文本")
                    return self._json({"ok": True,
                                       **geo_config.write_file(key, content, actor)})
                return self._json({"ok": True, **geo_config.deploy(actor)})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/config/reload":
            if not self._owner_tenant():
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "热加载只对存量公司空间开放"}, 403)
            try:
                return self._json({"ok": True, **self._kernel().reload_config()})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
        # ---------- 大模型开关：CTO 运维控制（仅老板） ----------
        if path == "/api/ops/llm/profile":
            if user.get("role") != "老板" or not self._owner_tenant():
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅存量公司空间可修改员工模型通道（全局注册表）"}, 403)
            st = LREG._llm_store()
            if not st:
                return self._json({"ok": False, "error": "过程库未启用"}, 503)
            who = user.get("name") or user.get("user") or ""
            channel_id = str(body.get("channelId") or "")
            targets = []
            if body.get("all"):
                targets = [p["id"] for p in LREG._llm_view().get("profiles") or []]
            else:
                pid = str(body.get("profile") or "")
                if not pid or not os.path.isfile(os.path.join(ORG_PROFILES, pid, "config.yaml")):
                    return self._json({"ok": False, "error": f"未知 profile：{pid or '空'}"}, 400)
                targets = [pid]
            chan = None
            if channel_id:
                chan = next((r for r in st.llm_models() if r.get("id") == channel_id), None)
                if chan is None:
                    return self._json({"ok": False, "error": f"未知通道：{channel_id}"}, 400)
                if chan.get("status") != "enabled":
                    return self._json({"ok": False, "error": f"通道 {chan.get('name')} 未启用"}, 400)
            done, failed = [], []
            for pid in targets:
                if chan is None:
                    # 清空覆盖：恢复 profile 原生默认（云端主模型）
                    chan = next((r for r in st.llm_models() if r.get("id") == "hermes-default"), None)
                err = LREG._llm_profile_apply(pid, chan) if chan else "注册表无 hermes-default 通道"
                (failed if err else done).append(f"{pid}: {err}" if err else pid)
                ORG._org_audit(user, "llm-profile-channel", pid,
                           f"channel={channel_id or 'hermes-default'} {'OK' if not err else 'FAIL'}")
            if failed:
                return self._json({"ok": False, "error": "部分失败",
                                   "done": done, "failed": failed}, 500)
            return self._json({"ok": True, "applied": done,
                               "channel": channel_id or "hermes-default", "by": who,
                               "at": iso_now()})
        if path == "/api/ops/llm":
            if user.get("role") != "老板" or not self._owner_tenant():
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅存量公司空间可修改大模型开关与额度（全局注册表）"}, 403)
            st = LREG._llm_store()
            if not st:
                return self._json({"ok": False, "error": "过程库未启用，无法修改大模型配置"}, 503)
            mid = str(body.get("id") or "")
            action = str(body.get("action") or "set_status")
            who = user.get("name") or user.get("user") or ""
            if action == "set_status":
                status = str(body.get("status") or "")
                if status not in ("enabled", "disabled"):
                    return self._json({"ok": False, "error": "invalid status",
                                       "expected": "enabled|disabled"}, 400)
                if not st.llm_set_status(mid, status, who):
                    return self._json({"ok": False, "error": "模型不存在或更新失败"}, 404)
            elif action == "update":
                fields = {k: body[k] for k in ("name", "url", "protocol", "note", "totalTokens")
                          if k in body}
                if not st.llm_update(mid, fields, who):
                    return self._json({"ok": False, "error": "模型不存在或无可更新字段"}, 404)
            else:
                return self._json({"ok": False, "error": "invalid action",
                                   "expected": "set_status|update"}, 400)
            return self._json({"ok": True, "action": action, "llm": LREG._llm_view(),
                               "by": who, "at": iso_now()})
        # ---------- 模型管理（老板）：增删改 / 启停 / 设默认 / 时段 / url / key / 上下文 ----------
        if path == "/api/ops/llm-manage":
            if user.get("role") != "老板" or not self._owner_tenant():
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅存量公司空间的老板可管理大模型"}, 403)
            st = LREG._llm_store()
            if not st:
                return self._json({"ok": False, "error": "过程库未启用"}, 503)
            action = str(body.get("action") or "list")
            who = user.get("name") or user.get("user") or ""
            view = lambda: LREG._llm_manage_view()
            if action == "list":
                return self._json({"ok": True, **view()})
            model = body.get("model") if isinstance(body.get("model"), dict) else {}
            mid = str(body.get("id") or model.get("id") or "").strip()
            if action == "create":
                ok, err = st.llm_add(model, who)
                if not ok:
                    return self._json({"ok": False, "error": err}, 400)
                LREG._llm_alias_sync(model)
                ORG._org_audit(user, "llm-model-create", mid, "新增大模型通道")
                return self._json({"ok": True, **view(), "by": who, "at": iso_now()})
            if action == "update":
                if not mid:
                    return self._json({"ok": False, "error": "缺少通道 id"}, 400)
                before = next((r for r in st.llm_models() if r.get("id") == mid), None)
                if before is None:
                    return self._json({"ok": False, "error": "通道不存在"}, 404)
                fields = {k: model[k] for k in (
                    "name", "url", "protocol", "alias", "provider", "apiKey", "note",
                    "totalTokens", "priority", "contextLength", "maxOutputTokens",
                    "maxConcurrency", "queueWaitMs")
                    if k in model}
                status = str(model.get("status") or "")
                if status not in ("", "enabled", "disabled", "exhausted"):
                    return self._json({"ok": False, "error": "invalid status"}, 400)
                if fields:
                    if not st.llm_update(mid, fields, who):
                        return self._json({"ok": False, "error": "更新失败"}, 400)
                if status in ("enabled", "disabled"):
                    st.llm_set_status(mid, status, who)
                if model.get("isDefault"):
                    st.llm_set_default(mid)
                after = next((r for r in st.llm_models() if r.get("id") == mid), None) or {}
                old_alias = str(before.get("alias") or "")
                new_alias = str(after.get("alias") or "")
                old_chat = str(before.get("protocol") or "openai-chat") != "media-api"
                new_chat = str(after.get("protocol") or "openai-chat") != "media-api"
                if old_alias and (old_alias != new_alias or (old_chat and not new_chat)):
                    LREG._llm_alias_sync(after, remove=True, old_alias=old_alias)
                if new_alias and new_chat:
                    LREG._llm_alias_sync({**after, "apiKey": after.get("api_key") or "",
                                         "contextLength": after.get("context_length") or 0,
                                         "maxOutputTokens": after.get("max_output_tokens") or 0})
                ORG._org_audit(user, "llm-model-update", mid, "修改大模型参数")
                return self._json({"ok": True, **view(), "by": who, "at": iso_now()})
            if action == "delete":
                if not mid:
                    return self._json({"ok": False, "error": "缺少通道 id"}, 400)
                row = next((r for r in st.llm_models() if r.get("id") == mid), None)
                ok, err = st.llm_delete(mid)
                if not ok:
                    return self._json({"ok": False, "error": err}, 400)
                if row:
                    LREG._llm_alias_sync(row, remove=True)
                ORG._org_audit(user, "llm-model-delete", mid, "删除大模型通道")
                return self._json({"ok": True, **view(), "by": who, "at": iso_now()})
            if action == "set_status":
                status = str(body.get("status") or "")
                if status not in ("enabled", "disabled"):
                    return self._json({"ok": False, "error": "invalid status"}, 400)
                if not st.llm_set_status(mid, status, who):
                    return self._json({"ok": False, "error": "通道不存在"}, 404)
                return self._json({"ok": True, **view(), "by": who, "at": iso_now()})
            if action == "set_default":
                ok, err = st.llm_set_default(mid)
                if not ok:
                    return self._json({"ok": False, "error": err}, 404)
                ORG._org_audit(user, "llm-model-default", mid, "设为全局默认模型")
                return self._json({"ok": True, **view(), "by": who, "at": iso_now()})
            if action in ("schedule_set", "schedule_delete", "schedule_toggle_all"):
                if action == "schedule_toggle_all":
                    enable = bool(body.get("enabled"))
                    for r in st.llm_schedule_list():
                        st.llm_schedule_set(r["id"], {"enabled": enable}, who)
                elif action == "schedule_set":
                    rid = str(body.get("ruleId") or "").strip()
                    fields = {k: body[k] for k in ("modelId", "startHour", "endHour",
                                                   "label", "enabled", "priority", "note")
                              if k in body}
                    existing = next((r for r in st.llm_schedule_list()
                                     if r["id"] == rid), None) if rid else None
                    smid = str(fields.get("modelId") or mid
                               or (existing or {}).get("modelId") or "")
                    if not smid or not any(r.get("id") == smid for r in st.llm_models()):
                        return self._json({"ok": False, "error": "时段规则指向的通道不存在"}, 400)
                    sh, eh = fields.get("startHour"), fields.get("endHour")
                    if sh is not None and not 0 <= _to_int(sh, -1) <= 23:
                        return self._json({"ok": False, "error": "起始小时需为 0–23"}, 400)
                    if eh is not None and not 0 <= _to_int(eh, -1) <= 23:
                        return self._json({"ok": False, "error": "结束小时需为 0–23"}, 400)
                    if not existing and (sh is None or eh is None):
                        return self._json({"ok": False, "error": "新增规则需提供起止小时"}, 400)
                    if not rid:
                        rid = f"{smid}-{_to_int(sh, 0)}-{_to_int(eh, 0)}"
                    fields["modelId"] = smid
                    ok, err = st.llm_schedule_set(rid, fields, who)
                    if not ok:
                        return self._json({"ok": False, "error": err}, 400)
                else:
                    rid = str(body.get("ruleId") or "").strip()
                    if not rid:
                        return self._json({"ok": False, "error": "缺少规则 id"}, 400)
                    if not st.llm_schedule_delete(rid):
                        return self._json({"ok": False, "error": "删除失败"}, 500)
                return self._json({"ok": True, **view(), "by": who, "at": iso_now()})
            return self._json({"ok": False, "error": "invalid action",
                               "expected": "list|create|update|delete|set_status|set_default|schedule_set|schedule_delete|schedule_toggle_all"}, 400)
        # ---------- 大模型时段调度（按小时自动切换默认通道，如夜间切 qwen3.8-flash 降成本） ----------
        if path == "/api/ops/llm-schedule":
            if user.get("role") != "老板" or not self._owner_tenant():
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅存量公司空间可修改大模型时段调度"}, 403)
            st = LREG._llm_store()
            if not st:
                return self._json({"ok": False, "error": "过程库未启用"}, 503)
            action = str(body.get("action") or "list")
            who = user.get("name") or user.get("user") or ""
            if action == "list":
                return self._json({"ok": True, "schedule": st.llm_schedule_list()})
            elif action in ("set", "upsert"):
                rule_id = str(body.get("id") or "").strip()
                if not rule_id:
                    return self._json({"ok": False, "error": "缺少规则 id"}, 400)
                fields = {k: body[k] for k in ("modelId", "startHour", "endHour",
                                               "label", "enabled", "priority", "note")
                          if k in body}
                ok, err = st.llm_schedule_set(rule_id, fields, who)
                if not ok:
                    return self._json({"ok": False, "error": err or "更新失败"}, 500)
                return self._json({"ok": True, "schedule": st.llm_schedule_list(),
                                   "by": who, "at": iso_now()})
            elif action == "delete":
                rule_id = str(body.get("id") or "").strip()
                if not rule_id:
                    return self._json({"ok": False, "error": "缺少规则 id"}, 400)
                if not st.llm_schedule_delete(rule_id):
                    return self._json({"ok": False, "error": "删除失败"}, 500)
                return self._json({"ok": True, "schedule": st.llm_schedule_list(),
                                   "by": who, "at": iso_now()})
            else:
                return self._json({"ok": False, "error": "invalid action",
                                   "expected": "list|set|delete"}, 400)
        # ---------- CTO 运维处置：把巡检派单 / 热加载 / 审批收敛到一处（仅老板） ----------
        if path == "/api/ops/recover":
            if user.get("role") != "老板":
                return self._json({"ok": False, "error": "forbidden",
                                   "reason": "仅老板可执行运维恢复动作"}, 403)
            action = str(body.get("action") or "patrol")
            who = user.get("name") or user.get("user") or ""
            try:
                if action == "patrol":
                    result = self._kernel().patrol()
                elif action == "reload":
                    result = self._kernel().reload_config()
                elif action in ("approve", "reject"):
                    aid = str(body.get("id") or "")
                    if not aid:
                        return self._json({"ok": False, "error": "缺少审批 id"}, 400)
                    appr = self._kernel().decide_approval(aid, action, who)
                    if not appr:
                        return self._json({"ok": False, "error": "approval not found"}, 404)
                    result = {"approval": appr}
                elif action == "resume":
                    tid = str(body.get("traceId") or body.get("id") or "")
                    if not tid:
                        return self._json({"ok": False, "error": "缺少续跑的 traceId"}, 400)
                    result = self._kernel().resume_pipeline(tid)
                elif action == "ceo-proxy":
                    # 老板超时未批的单据：手动让 CEO 立刻代审一轮（仍受限速与置信度门槛）
                    result = self._kernel().ceo_proxy_sweep()
                else:
                    return self._json({"ok": False, "error": "invalid action",
                                       "expected": "patrol|reload|approve|reject|resume|ceo-proxy"}, 400)
            except (ValueError, RuntimeError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return self._json({"ok": True, "action": action, "result": result,
                               "by": who, "at": iso_now()})
        if path == "/api/delegate":
            try:
                return self._json({"ok": True, **self._kernel().mgmt_delegate(
                    body.get("sender", ""), body.get("recipient", ""), body.get("text", ""))})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
        if path == "/api/commands":
            text = (body.get("text") or "").strip()
            if not text:
                return self._json({"ok": False, "error": "空指令"}, 400)
            self._kernel()._web_chat("inbound", text, "command", "owner", "老板", uid("web"))
            m = re.match(r"@(\S+)\s*([\s\S]*)", text)
            if m:
                key, rest = m.group(1), m.group(2).strip()
                cand = [a for a in self._kernel().agents.values() if a["id"] == key or a["name"] == key]
                if not cand:
                    cand = [a for a in self._kernel().agents.values() if key in a["name"] or key in a["id"]]
                if not cand:
                    return self._json({"ok": False, "error": f"没有找到员工 {key}"}, 404)
                try:
                    return self._json({"ok": True, **self._kernel().ask_agent(cand[0]["id"],
                                       rest or "请汇报当前进展与卡点。")})
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
            if "串味" in text or "persona" in text.lower():
                return self._json({"ok": True, "personaTest": self._kernel().persona_injection()})
            if "注入" in text or "热点" in text:
                try:
                    trace, hs = self._kernel().inject_hotspot()
                except BusyError as e:
                    return self._json({"ok": False, "error": str(e), "busy": True,
                                       "traceId": e.traceId}, 409)
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                return self._json({"ok": True, "traceId": trace, "hotspot": hs})
            with self._kernel().lock:
                blockers = [c for c in self._kernel().contents if c["stage"] in ("review", "approved")]
                pending = [a for a in self._kernel().approvals if a["status"] == "pending"]
            data, meta = self._kernel().call_agent("ceo", "回答老板：今天哪个项目卡住了，卡在哪。",
                                          f"待审/待发布 {len(blockers)} 条；待审批 {len(pending)} 个",
                                          "", "summary, evidence, confidence, tools")
            answer = data or {"summary": f"当前 {len(blockers)} 条待审、{len(pending)} 个审批待拍板",
                              "evidence": [], "confidence": 0.4, "tools": []}
            self._kernel().send("result", "ceo", "owner", "", {"result": answer, "engine": meta["engine"]}, priority=1)
            return self._json({"ok": True, "answer": answer, "engine": meta["engine"]})
        return self._json({"error": "not found"}, 404)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("OPC_PORT", 8848)))
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    if args.host not in LOOPBACK and args.host != "localhost" and not AUTH_USER:
        print("警告：绑定到非回环地址且未设置 OPC_BASIC_USER / OPC_BASIC_PASS，局域网内任何人可访问与审批")
    USERS.session_load_all()   # 会话已落库，重启后老 cookie 依然有效
    try:                       # 素材内容化常驻 worker（Web/MCP/飞书 入队后 20s 内处理）
        import material_content as MC
        MC.kick()
    except Exception as e:     # noqa: BLE001
        print(f"[content] worker 启动失败：{type(e).__name__}: {e}", flush=True)
    try:                       # 公开下单 worker：/api/quote → 自动出图/出片
        quote_worker.start(KERNEL)
    except Exception as e:     # noqa: BLE001
        print(f"[quote] worker 启动失败：{type(e).__name__}: {e}", flush=True)
    srv = OpcHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    auth = f"auth=Basic({AUTH_USER})" if AUTH_USER else "auth=off"
    print(f"同心元 (Hermes kernel) on http://{args.host}:{args.port}  mode={MODE} model={MODEL}  {auth}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
