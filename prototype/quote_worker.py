"""公开下单队列 worker：/api/quote → 自动出图/出片 → 公开交付 URL。

设计边界：
- 只消费 quote-requests.jsonl 中 product=image/video 的请求；A2A 报告标记 manual。
- 单并发：一次只跑一个生成作业，避免免费公开流量把工作台拖死。
- 内容安全：可用 OPC_QUOTE_BLOCKLIST 配置逗号分隔的拦截词；命中即 rejected。
- 参考图 URL 先做私网/回环校验，防 SSRF；单图 ≤20MB。
- 产物复制到 workspace/quote-assets/<requestId>/，由应用公开只读路由提供。
"""
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import socket
import threading
import time
import urllib.parse
import urllib.request

import factory
import media_jobs
from opc_paths import BASE_DIR

WORKSPACE = os.environ.get("OPC_QUOTE_WORKSPACE", os.path.join(BASE_DIR, "workspace"))
QUEUE = os.path.join(WORKSPACE, "quote-requests.jsonl")
STATUS = os.path.join(WORKSPACE, "quote-status.json")
ASSETS = os.path.join(WORKSPACE, "quote-assets")
PUBLIC_BASE = os.environ.get("OPC_GEO_PUBLIC_BASE",
                             "https://ai.boraydata.com").rstrip("/")
ENABLED = os.environ.get("OPC_QUOTE_WORKER", "1").lower() not in ("0", "false", "no")
MAX_REF_BYTES = 20 * 1024 * 1024
IMAGE_TIMEOUT = 30 * 60
VIDEO_TIMEOUT = 60 * 60
STATUS_LOCK = threading.Lock()
QUEUE_LOCK = threading.Lock()
STOP = threading.Event()
THREAD = None
KERNEL = None


def _blocklist():
    raw = os.environ.get("OPC_QUOTE_BLOCKLIST", "")
    return [x.strip() for x in raw.split(",") if x.strip()]


def _requests():
    """按 requestId 去重读取队列；坏行跳过，不影响后续请求。"""
    out, seen = [], set()
    try:
        with open(QUEUE, encoding="utf-8") as f:
            for line in f:
                try:
                    req = json.loads(line)
                except ValueError:
                    continue
                rid = str(req.get("requestId") or "").strip()
                if not rid or rid in seen:
                    continue
                seen.add(rid)
                out.append(req)
    except FileNotFoundError:
        pass
    return out


def _read_status():
    try:
        with open(STATUS, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _write_status(data):
    os.makedirs(os.path.dirname(STATUS), exist_ok=True)
    tmp = STATUS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATUS)


def _update(rid, **kw):
    with STATUS_LOCK:
        data = _read_status()
        cur = data.get(rid) if isinstance(data.get(rid), dict) else {}
        cur.update(kw)
        cur["requestId"] = rid
        cur["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        data[rid] = cur
        _write_status(data)
    return cur


def append_request(record):
    """原子追加一条下单记录，避免并发 POST 把 JSONL 行写花。"""
    os.makedirs(WORKSPACE, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with QUEUE_LOCK:
        with open(QUEUE, "a", encoding="utf-8") as f:
            f.write(line)


def _public_note(status, current):
    """公开状态只回固定文案，不把异常类型、作业号或内部路径带出去。"""
    fixed = {
        "queued": "已受理，等待处理",
        "rejected": "内容不符合公开生成规则，未进入生成队列",
        "failed": "处理失败，请稍后重试或联系管理员并提供 requestId",
        "canceled": "调用方已取消",
        "manual": "A2A 审计报告需人工跟进，1 个工作日内按提交联系方式交付",
        "done": "生成完成，可下载",
    }
    if status in fixed:
        return fixed[status]
    if status == "running":
        current = str(current or "").strip()
        if current in ("已受理，等待生成", "已进入生成队列"):
            return current
        return "生成中"
    return "处理中"


def status_for(rid):
    """公开状态视图：不返回作业 ID、绝对路径或内部错误。"""
    rid = str(rid or "").strip()
    req = next((r for r in _requests() if r.get("requestId") == rid), None)
    if not req:
        return None
    st = _read_status().get(rid) or {}
    status = st.get("status") or "queued"
    product = req.get("product") or ""
    if product == "axo":  # 兼容旧队列记录
        product = "a2a"
    meta = {
        "image": ("在线文生图 / 图生图", "异步队列，通常 1 个工作日内"),
        "video": ("在线视频生成", "异步队列，通常 1–2 个工作日"),
        "a2a": ("A2A 审计报告", "1 个工作日"),
    }.get(product, (product, ""))
    note = _public_note(status, st.get("note"))
    out = {
        "ok": True,
        "requestId": rid,
        "product": product,
        "productName": meta[0],
        "status": status,
        "progress": int(st.get("progress") or 0),
        "deliveryLeadTime": meta[1],
        "outputUrl": st.get("outputUrl") or "",
        "note": note,
        "updatedAt": st.get("updatedAt") or "",
    }
    if status == "failed":
        out["error"] = note
    elif status == "rejected":
        out["error"] = note
    return out


def cancel(rid):
    """调用方取消：仅在作业尚未提交到生成端时可取消，已提交的生成无法中断。

    返回 (ok, status)：ok=False 时 status 为当前终态或 "running"。
    """
    rid = str(rid or "").strip()
    if not next((r for r in _requests() if r.get("requestId") == rid), None):
        return False, ""
    with STATUS_LOCK:
        data = _read_status()
        cur = data.get(rid) if isinstance(data.get(rid), dict) else {}
        status = str(cur.get("status") or "queued")
        if status in ("done", "failed", "rejected", "manual"):
            return False, status
        if status == "canceled":
            return True, "canceled"
        if cur.get("jobId") or cur.get("submitting"):
            return False, "running"
        cur.update(status="canceled", progress=0, note="调用方已取消",
                   updatedAt=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        cur["requestId"] = rid
        data[rid] = cur
        _write_status(data)
        return True, "canceled"


def _claim_for_submit(rid, channel):
    """在调用生成端前原子占位；取消与提交只能有一个赢得状态转换。"""
    with STATUS_LOCK:
        data = _read_status()
        cur = data.get(rid) if isinstance(data.get(rid), dict) else {}
        status = str(cur.get("status") or "queued")
        if status == "canceled":
            return False
        if cur.get("jobId"):
            return True
        if cur.get("submitting"):
            return False
        cur.update(status="running", progress=0, channel=channel, submitting=True,
                   note="已受理，等待生成",
                   updatedAt=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        cur["requestId"] = rid
        data[rid] = cur
        _write_status(data)
        return True


def asset_file(rel):
    """把 /quote-assets/<rid>/<name> 解析为绝对路径；只允许固定两层与安全文件名。"""
    rel = urllib.parse.unquote(str(rel or "")).lstrip("/")
    if rel.startswith("quote-assets/"):
        rel = rel[len("quote-assets/"):]
    parts = [p for p in rel.split("/") if p]
    if len(parts) != 2:
        return None
    rid, name = parts
    if not re.fullmatch(r"Q\d{14}-[0-9a-f]{12,32}", rid):
        return None
    if os.path.basename(name) != name or name.startswith("."):
        return None
    root = os.path.abspath(ASSETS)
    full = os.path.abspath(os.path.join(root, rid, name))
    if not full.startswith(root + os.sep) or not os.path.isfile(full):
        return None
    return full


def _safe_reference(url):
    """只允许公网 http(s)；拒绝回环、私网、链路本地与保留地址，防 SSRF。"""
    u = urllib.parse.urlparse(str(url or "").strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("参考图必须是 http(s) URL")
    if u.username or u.password:
        raise ValueError("参考图 URL 不允许携带账号信息")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except OSError as e:
        raise ValueError(f"参考图域名无法解析：{e}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            raise ValueError("参考图地址不允许指向内网或本机")
    return u.geturl()


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _safe_reference(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_reference(url, rid):
    safe = _safe_reference(url)
    req = urllib.request.Request(safe, headers={"User-Agent": "Mozilla/5.0 (compatible; OPC-Quote/1.0)"})
    opener = urllib.request.build_opener(_SafeRedirect())
    with opener.open(req, timeout=30) as r:
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if not ctype.startswith("image/"):
            raise ValueError("参考图返回的不是图片")
        data = r.read(MAX_REF_BYTES + 1)
    if len(data) > MAX_REF_BYTES:
        raise ValueError("参考图超过 20MB")
    ext = mimetypes.guess_extension(ctype) or ".png"
    name = f"quote_{rid}{ext}"
    path = os.path.join(media_jobs.frame_dir(), name)
    with open(path, "wb") as f:
        f.write(data)
    return name


def _pick_channel(kind, has_frame):
    chans = getattr(media_jobs, "CHANNELS", {}) or {}
    prefer = (["comfyui_157", "bailian_image"] if kind == "image"
              else (["comfyui_video"] if has_frame else ["comfyui_video", "wan21"]))
    for name in prefer:
        ch = chans.get(name) or {}
        if ch.get("kind") == kind:
            modes = ch.get("modes") or []
            if has_frame and not ({"i2i", "i2v"} & set(modes)):
                continue
            if not has_frame and not ({"t2i", "t2v"} & set(modes)):
                continue
            return name
    return ""


def _process(req):
    rid = str(req.get("requestId") or "")
    product = str(req.get("product") or "")
    if product == "axo":  # 兼容旧队列记录
        product = "a2a"
    payload = req.get("payload") if isinstance(req.get("payload"), dict) else {}
    prompt = str(payload.get("prompt") or "").strip()
    if (_read_status().get(rid) or {}).get("status") == "canceled":
        return
    if any(word.lower() in prompt.lower() for word in _blocklist()):
        _update(rid, status="rejected", progress=0)
        return
    kind = "image" if product == "image" else "video"
    frame = ""
    try:
        if kind == "image" and payload.get("mode") == "img2img":
            frame = _download_reference(payload.get("reference"), rid)
        elif kind == "video" and payload.get("reference"):
            frame = _download_reference(payload.get("reference"), rid)
    except Exception as e:  # noqa: BLE001
        _update(rid, status="failed", progress=0, note=f"参考图处理失败：{type(e).__name__}")
        return
    channel = _pick_channel(kind, bool(frame))
    if not channel:
        _update(rid, status="failed", progress=0, note="当前没有可用的生成渠道")
        return
    cur = _read_status().get(rid) or {}
    job_id = str(cur.get("jobId") or "")
    if not job_id:
        if not _claim_for_submit(rid, channel):
            return
        params = {}
        sec = 0.0
        if kind == "video":
            try:
                sec = max(1.0, min(5.0, float(payload.get("sec") or 3)))
            except (TypeError, ValueError):
                sec = 3.0
            params = {channel: {"width": 832, "height": 480, "fps": 16}}
        try:
            res = factory.toolbox_run(KERNEL, kind, [channel], prompt=prompt,
                                      sec=sec, frame=frame, params=params)
        except Exception as e:  # noqa: BLE001
            _update(rid, status="failed", progress=0, submitting=False,
                    note=f"提交失败：{type(e).__name__}")
            return
        jobs = res.get("jobs") or []
        job_id = str((jobs[0] or {}).get("id") or "") if jobs else ""
        if not job_id:
            _update(rid, status="failed", progress=0, submitting=False,
                    note="生成端未返回作业号")
            return
        _update(rid, status="running", progress=0, channel=channel, submitting=False,
                jobId=job_id, note="已进入生成队列")
    mgr = factory._media(KERNEL)
    deadline = time.time() + (VIDEO_TIMEOUT if kind == "video" else IMAGE_TIMEOUT)
    while not STOP.is_set() and time.time() < deadline:
        row = mgr.get(job_id)
        if not row:
            _update(rid, status="failed", progress=0, note="生成作业丢失")
            return
        state = str(row.get("status") or "queued")
        progress = int(row.get("progress") or 0)
        if state == "done":
            src = str(row.get("output_path") or "")
            if not src or not os.path.isfile(src):
                _update(rid, status="failed", progress=progress, note="成品文件缺失")
                return
            ext = os.path.splitext(src)[1] or (".png" if kind == "image" else ".mp4")
            out_dir = os.path.join(ASSETS, rid)
            os.makedirs(out_dir, exist_ok=True)
            name = ("image" if kind == "image" else "video") + ext
            dest = os.path.join(out_dir, name)
            shutil.copy2(src, dest)
            url = f"{PUBLIC_BASE}/quote-assets/{rid}/{name}"
            _update(rid, status="done", progress=100, outputUrl=url,
                    note="生成完成，可下载")
            return
        if state in ("failed", "canceled"):
            _update(rid, status="failed", progress=progress, note=f"生成作业{state}")
            return
        if progress:
            _update(rid, status="running", progress=progress, channel=channel,
                    jobId=job_id)
        time.sleep(5)
    _update(rid, status="failed", progress=0, note="生成超时")


def _run():
    global KERNEL
    print("[quote] worker started", flush=True)
    while not STOP.is_set():
        try:
            requests = _requests()
            status = _read_status()
            for req in requests:
                rid = str(req.get("requestId") or "")
                cur = status.get(rid) or {}
                if cur.get("status") in ("done", "failed", "rejected", "manual", "canceled"):
                    continue
                if req.get("product") in ("axo", "a2a"):
                    _update(rid, status="manual", progress=0,
                            note="A2A 审计报告需人工跟进")
                    continue
                if req.get("product") in ("image", "video"):
                    _process(req)
                    status = _read_status()
        except Exception as e:  # noqa: BLE001
            print(f"[quote] worker error: {type(e).__name__}: {e}", flush=True)
        STOP.wait(5)


def start(kernel):
    """由 server.main() 调用；重复调用幂等。"""
    global THREAD, KERNEL
    if not ENABLED or THREAD is not None:
        return
    if kernel is None:
        print("[quote] worker skipped: kernel is None", flush=True)
        return
    KERNEL = kernel
    os.makedirs(ASSETS, exist_ok=True)
    try:
        # 先建 manager 并等孤儿对账跑完，避免新作业刚提交就被当成“重启前遗留”
        factory._media(kernel)
        time.sleep(float(os.environ.get("OPC_QUOTE_MEDIA_WARMUP_SEC", "3")))
    except Exception as e:  # noqa: BLE001
        print(f"[quote] media warmup skipped: {type(e).__name__}: {e}", flush=True)
    THREAD = threading.Thread(target=_run, daemon=True, name="quote-worker")
    THREAD.start()
