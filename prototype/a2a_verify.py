#!/usr/bin/env python3
"""A2A 1.0 隔离回归：Agent Card、参数校验、分页、取消与公开状态。"""

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


ROOT = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(ROOT, "server.py")
RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    return bool(ok)


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_server(base, proc, log_path):
    deadline = time.time() + 45
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(base + "/api/health", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(0.25)
    try:
        with open(log_path, encoding="utf-8") as f:
            tail = f.read()[-4000:]
    except OSError:
        tail = ""
    raise RuntimeError("本地 A2A 测试服务未启动\n" + tail)


def get_json(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return json.loads(resp.read().decode())


def rpc(base, payload, version="1.0"):
    headers = {"Content-Type": "application/json"}
    if version is not None:
        headers["A2A-Version"] = version
    request = urllib.request.Request(
        base + "/a2a/v1",
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as resp:
        return json.loads(resp.read().decode())


def message(message_id, *, context_id=None, parts=None):
    item = {
        "messageId": message_id,
        "role": "ROLE_USER",
        "parts": parts or [{"text": "你们提供哪些商品？"}],
    }
    if context_id:
        item["contextId"] = context_id
    return item


def error_ok(result, code):
    error = result.get("error") or {}
    details = error.get("data")
    return (
        error.get("code") == code
        and isinstance(details, list)
        and bool(details)
        and all(isinstance(item, dict) and item.get("@type") for item in details)
    )


def merge_status(workspace, rid, values):
    path = os.path.join(workspace, "quote-status.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError):
        data = {}
    item = data.get(rid) if isinstance(data.get(rid), dict) else {}
    item.update(values)
    item["requestId"] = rid
    item.setdefault("updatedAt", time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    data[rid] = item
    tmp = path + ".verify"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def print_report():
    ok = all(item[1] for item in RESULTS)
    print("\n" + "=" * 60)
    for name, passed, detail in RESULTS:
        print(f"{'PASS' if passed else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    print("=" * 60)
    print(f"共 {len(RESULTS)} 项，通过 {sum(1 for item in RESULTS if item[1])} 项")
    print("A2A RESULT: ALL PASS" if ok else "A2A RESULT: FAIL")
    return 0 if ok else 1


def main():
    with tempfile.TemporaryDirectory(prefix="opc-a2a-verify-") as tmp:
        workspace = os.path.join(tmp, "workspace")
        os.makedirs(workspace)
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        log_path = os.path.join(tmp, "server.log")
        env = {
            **os.environ,
            "OPC_DB": "0",
            "OPC_HOTSPOT_FEED": "0",
            "OPC_COLLECT": "0",
            "OPC_INVENTORY": "0",
            "OPC_QUOTE_WORKER": "0",
            "OPC_QUOTE_WORKSPACE": workspace,
            "OPC_QUOTE_LIMIT": "100",
            "OPC_A2A_WAIT_SEC": "1",
            "OPC_HERMES_MODE": "rule",
            "OPC_USERS_DIR": os.path.join(tmp, "users"),
            "OPC_USERS_DB": os.path.join(tmp, "users.db"),
            "OPC_VAULT": os.path.join(tmp, "vault"),
            "OPC_QUIET": "1",
        }
        with open(log_path, "w", encoding="utf-8") as log:
            proc = subprocess.Popen(
                [sys.executable, SERVER, "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        try:
            wait_server(base, proc, log_path)

            card = get_json(base, "/.well-known/agent-card.json")
            interfaces = card.get("supportedInterfaces") or []
            record(
                "Agent Card 结构与 JSONRPC 1.0 接口",
                card.get("version") == "1.0.0"
                and len(interfaces) == 1
                and interfaces[0].get("protocolBinding") == "JSONRPC"
                and interfaces[0].get("protocolVersion") == "1.0"
                and interfaces[0].get("url") == "https://ai.boraydata.com/a2a/v1",
                interfaces,
            )
            record(
                "Agent Card 四项技能与能力开关",
                {item.get("id") for item in card.get("skills", [])}
                == {"geo-fact-lookup", "image-generation", "video-generation",
                    "axo-audit-request"}
                and all(card.get("capabilities", {}).get(key) is False
                        for key in ("streaming", "pushNotifications", "extendedAgentCard")),
            )

            no_version = rpc(base, {
                "jsonrpc": "2.0", "id": "v", "method": "GetTask",
                "params": {"id": "Q00000000000000-000000000000"},
            }, version=None)
            record("缺少 A2A-Version 返回 -32009", error_ok(no_version, -32009), no_version)

            facts = rpc(base, {
                "jsonrpc": "2.0", "id": 1, "method": "SendMessage",
                "params": {"message": message("m-facts")},
            })
            fact_message = (facts.get("result") or {}).get("message") or {}
            record(
                "公开事实查询同步返回 message",
                bool(fact_message.get("parts"))
                and any("data" in part for part in fact_message.get("parts", [])),
            )

            invalid = rpc(base, {
                "jsonrpc": "2.0", "id": 2, "method": "SendMessage",
                "params": {"message": {
                    "role": "ROLE_USER",
                    "parts": [{"text": "missing messageId"}],
                }},
            })
            record("Message 必填字段校验", error_ok(invalid, -32602), invalid)

            invalid_part = rpc(base, {
                "jsonrpc": "2.0", "id": 3, "method": "SendMessage",
                "params": {"message": {
                    "messageId": "m-bad-part",
                    "role": "ROLE_USER",
                    "parts": [{"text": "x", "data": {"skill": "geo-fact-lookup"}}],
                }},
            })
            record("Part 必须恰好一种内容", error_ok(invalid_part, -32602), invalid_part)

            first = rpc(base, {
                "jsonrpc": "2.0", "id": 4, "method": "SendMessage",
                "params": {
                    "configuration": {"returnImmediately": True},
                    "message": message("m-image-1", parts=[{"data": {
                        "skill": "image-generation", "prompt": "深蓝色抽象背景",
                    }}]),
                },
            })
            task1 = (first.get("result") or {}).get("task") or {}
            context_id = task1.get("contextId") or ""
            record(
                "configuration.returnImmediately 创建 task",
                bool(task1.get("id"))
                and task1.get("status", {}).get("state") in
                ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING")
                and len(context_id) >= 24,
                {"id": task1.get("id"), "contextId": context_id},
            )

            if not task1.get("id") or not context_id:
                raise RuntimeError("未创建可继续测试的任务")

            get_no_history = rpc(base, {
                "jsonrpc": "2.0", "id": 5, "method": "GetTask",
                "params": {"id": task1["id"], "historyLength": 0},
            })
            got1 = (get_no_history.get("result") or {}).get("task") or {}
            record("GetTask historyLength=0 省略 history", "history" not in got1, got1)

            second = rpc(base, {
                "jsonrpc": "2.0", "id": 6, "method": "SendMessage",
                "params": {
                    "contextId": context_id,
                    "configuration": {"returnImmediately": True, "historyLength": 0},
                    "message": message("m-image-2", context_id=context_id, parts=[{"data": {
                        "skill": "image-generation", "prompt": "水彩风格测试图",
                    }}]),
                },
            })
            task2 = (second.get("result") or {}).get("task") or {}
            record("同一 contextId 可归组任务", bool(task2.get("id")), task2)

            third = rpc(base, {
                "jsonrpc": "2.0", "id": 7, "method": "SendMessage",
                "params": {
                    "contextId": context_id,
                    "configuration": {"returnImmediately": True},
                    "message": message("m-image-3", context_id=context_id, parts=[{"data": {
                        "skill": "image-generation", "prompt": "产物元数据测试",
                    }}]),
                },
            })
            task3 = (third.get("result") or {}).get("task") or {}
            record("第三项任务创建", bool(task3.get("id")), task3.get("id", ""))

            page1 = rpc(base, {
                "jsonrpc": "2.0", "id": 8, "method": "ListTasks",
                "params": {"contextId": context_id, "pageSize": 1},
            })
            listed1 = (page1.get("result") or {})
            token = listed1.get("nextPageToken") or ""
            record(
                "ListTasks 默认排除 artifacts 且回传 pageSize",
                listed1.get("pageSize") == 1
                and len(listed1.get("tasks") or []) == 1
                and "artifacts" not in listed1["tasks"][0]
                and bool(token),
                listed1,
            )
            page2 = rpc(base, {
                "jsonrpc": "2.0", "id": 9, "method": "ListTasks",
                "params": {
                    "contextId": context_id, "pageSize": 1, "pageToken": token,
                },
            })
            listed2 = page2.get("result") or {}
            record(
                "ListTasks pageToken 游标翻页",
                listed2.get("pageSize") == 1
                and len(listed2.get("tasks") or []) == 1
                and listed2["tasks"][0].get("id") != listed1["tasks"][0].get("id"),
                listed2,
            )

            oversized = rpc(base, {
                "jsonrpc": "2.0", "id": 10, "method": "ListTasks",
                "params": {"contextId": context_id, "pageSize": 101},
            })
            record("ListTasks pageSize 上限 100", error_ok(oversized, -32602), oversized)

            isolated = rpc(base, {
                "jsonrpc": "2.0", "id": 11, "method": "ListTasks",
                "params": {"contextId": "ctx-" + secrets.token_hex(16)},
            })
            isolated_tasks = (isolated.get("result") or {}).get("tasks") or []
            record("ListTasks context 访问隔离", isolated_tasks == [], isolated)

            cancelled = rpc(base, {
                "jsonrpc": "2.0", "id": 12, "method": "CancelTask",
                "params": {"id": task1["id"]},
            })
            cancelled2 = rpc(base, {
                "jsonrpc": "2.0", "id": 13, "method": "CancelTask",
                "params": {"id": task1["id"]},
            })
            state1 = ((cancelled.get("result") or {}).get("task") or {}).get("status", {}).get("state")
            state2 = ((cancelled2.get("result") or {}).get("task") or {}).get("status", {}).get("state")
            record("CancelTask 幂等", state1 == state2 == "TASK_STATE_CANCELED",
                   {"first": state1, "second": state2})

            if task2.get("id"):
                merge_status(workspace, task2["id"], {
                    "status": "failed",
                    "progress": 0,
                    "note": "RuntimeError secret-internal-path",
                })
                failed = rpc(base, {
                    "jsonrpc": "2.0", "id": 14, "method": "GetTask",
                    "params": {"id": task2["id"]},
                })
                failed_task = (failed.get("result") or {}).get("task") or {}
                status_message = failed_task.get("status", {}).get("message") or {}
                text = " ".join(
                    str(part.get("text") or "")
                    for part in status_message.get("parts", [])
                    if isinstance(part, dict)
                )
                record(
                    "公开失败状态不泄露内部异常",
                    failed_task.get("status", {}).get("state") == "TASK_STATE_FAILED"
                    and "RuntimeError" not in text
                    and "secret-internal-path" not in text,
                    text,
                )

            if task3.get("id"):
                merge_status(workspace, task3["id"], {
                    "status": "done",
                    "progress": 100,
                    "outputUrl": f"https://ai.boraydata.com/quote-assets/{task3['id']}/image.png",
                    "productName": "在线文生图 / 图生图",
                })
                with_artifacts = rpc(base, {
                    "jsonrpc": "2.0", "id": 15, "method": "ListTasks",
                    "params": {
                        "contextId": context_id,
                        "includeArtifacts": True,
                        "pageSize": 100,
                    },
                })
                items = (with_artifacts.get("result") or {}).get("tasks") or []
                item3 = next((item for item in items if item.get("id") == task3["id"]), {})
                part = ((item3.get("artifacts") or [{}])[0].get("parts") or [{}])[0]
                record(
                    "Artifact 声明 mediaType 与 filename",
                    part.get("mediaType") == "image/png"
                    and part.get("filename") == "image.png",
                    part,
                )

            unknown = rpc(base, {
                "jsonrpc": "2.0", "id": 16, "method": "GetTask",
                "params": {"id": "Q00000000000000-000000000000"},
            })
            record("TaskNotFoundError 结构规范", error_ok(unknown, -32001), unknown)

            streaming = rpc(base, {
                "jsonrpc": "2.0", "id": 17, "method": "SendStreamingMessage",
                "params": {},
            })
            record("未声明 streaming 返回 -32004", error_ok(streaming, -32004), streaming)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    return print_report()


if __name__ == "__main__":
    sys.exit(main())
