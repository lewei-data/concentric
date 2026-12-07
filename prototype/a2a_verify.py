#!/usr/bin/env python3
"""A2A 1.0 隔离回归：Agent Card、参数校验、分页、取消与公开状态。"""

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from xml.etree import ElementTree as ET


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


def rpc(base, payload, version="1.0", content_type="application/json"):
    headers = {"Content-Type": content_type}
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


def static_checks():
    """检查公开页面、JSON-LD、本体与 sitemap 的命名和协议一致性。"""
    def read(rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def jsonld(text):
        blocks = re.findall(
            r'<script type="application/ld\+json">\s*(.*?)\s*</script>',
            text, re.S,
        )
        return [json.loads(block) for block in blocks]

    landing = read("landing.html")
    landing_graph = (jsonld(landing) or [{}])[0].get("@graph", [])
    landing_ids = {item.get("@id") for item in landing_graph if isinstance(item, dict)}
    record(
        "落地页将 A2A 提升为结构化核心服务",
        'id="a2a"' in landing
        and "https://ai.boraydata.com/#service-a2a" in landing_ids
        and "https://ai.boraydata.com/#a2a-api" in landing_ids
        and "service-b2a" not in landing,
    )

    guide = read("evidence/a2a.html")
    record(
        "A2A 文档使用 A2A 实体与规范参数",
        "service-a2a" in guide
        and "service-b2a" not in guide
        and '"configuration":{"returnImmediately":true}' in guide
        and '"result":{"id":"Q..."' in guide
        and "statusTimestampAfter" in guide
        and "totalSize" in guide,
    )

    ontology = read("ontology.ttl")
    record(
        "本体唯一服务实体为 Service_a2a",
        "ex:Service_a2a" in ontology
        and "Service_b2a" not in ontology
        and "schema:name \"A2A 服务体系\"@zh" in ontology,
    )

    html_files = ["landing.html", "cases.html"] + [
        "evidence/" + name for name in sorted(os.listdir(os.path.join(ROOT, "evidence")))
        if name.endswith(".html")
    ]
    parsed = {}
    for rel in html_files:
        try:
            blocks = jsonld(read(rel))
            parsed[rel] = bool(blocks)
        except (OSError, ValueError, json.JSONDecodeError):
            parsed[rel] = False

    sitemap_root = ET.fromstring(read("sitemap.xml"))
    namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    sitemap_urls = [node.text or "" for node in sitemap_root.iter(namespace + "loc")]
    record(
        "公开 HTML JSON-LD 与 sitemap 完整",
        all(parsed.values())
        and len(parsed) == 10
        and len(sitemap_urls) == 11
        and "https://ai.boraydata.com/a2a-guide" in sitemap_urls,
        {"html": len(parsed), "sitemap": len(sitemap_urls)},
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


def request_product(workspace, rid):
    try:
        with open(os.path.join(workspace, "quote-requests.jsonl"), encoding="utf-8") as f:
            for line in f:
                item = json.loads(line)
                if isinstance(item, dict) and item.get("requestId") == rid:
                    return str(item.get("product") or "")
    except (FileNotFoundError, ValueError):
        pass
    return ""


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
    static_checks()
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
                    "a2a-audit-request"}
                and all(card.get("capabilities", {}).get(key) is False
                        for key in ("streaming", "pushNotifications", "extendedAgentCard")),
            )

            no_version = rpc(base, {
                "jsonrpc": "2.0", "id": "v", "method": "GetTask",
                "params": {"id": "Q00000000000000-000000000000"},
            }, version=None)
            record("缺少 A2A-Version 返回 -32009", error_ok(no_version, -32009), no_version)

            bad_content_type = rpc(base, {
                "jsonrpc": "2.0", "id": "ct", "method": "GetTask",
                "params": {"id": "Q00000000000000-000000000000"},
            }, content_type="text/plain")
            record(
                "非法 Content-Type 返回规范 InvalidRequest",
                error_ok(bad_content_type, -32600),
                bad_content_type,
            )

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
            scalar_data = rpc(base, {
                "jsonrpc": "2.0", "id": "scalar-data", "method": "SendMessage",
                "params": {"message": message(
                    "m-scalar-data",
                    parts=[{"text": "你们提供哪些商品？"}, {"data": ["a", 1, True]}],
                )},
            })
            record(
                "Part 恰好一种内容且 DataPart 接受任意 JSON",
                error_ok(invalid_part, -32602)
                and bool((scalar_data.get("result") or {}).get("message")),
                {"invalid": invalid_part, "scalar": scalar_data},
            )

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

            started = time.time()
            blocking = rpc(base, {
                "jsonrpc": "2.0", "id": "blocking", "method": "SendMessage",
                "params": {"message": message("m-blocking", parts=[{"data": {
                    "skill": "image-generation", "prompt": "默认阻塞模式测试",
                }}])},
            })
            blocking_task = (blocking.get("result") or {}).get("task") or {}
            blocking_elapsed = time.time() - started
            record(
                "SendMessage 默认阻塞并受服务端等待上限保护",
                bool(blocking_task.get("id"))
                and blocking_task.get("status", {}).get("state") == "TASK_STATE_SUBMITTED"
                and blocking_elapsed >= 0.8,
                {"elapsed": round(blocking_elapsed, 2), "id": blocking_task.get("id", "")},
            )

            if not task1.get("id") or not context_id:
                raise RuntimeError("未创建可继续测试的任务")

            get_no_history = rpc(base, {
                "jsonrpc": "2.0", "id": 5, "method": "GetTask",
                "params": {"id": task1["id"], "historyLength": 0},
            })
            got1 = get_no_history.get("result") or {}
            record(
                "GetTask 直接返回 Task、UTC 时间戳且 historyLength=0 省略 history",
                got1.get("id") == task1["id"]
                and "task" not in got1
                and bool(re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z",
                    str(got1.get("status", {}).get("timestamp") or ""),
                ))
                and "history" not in got1,
                got1,
            )

            expected_products = {
                "image-generation": "image",
                "video-generation": "video",
            }
            example_results = {}
            example_count = 0
            examples_ok = True
            for skill in card.get("skills", []):
                if not isinstance(skill, dict):
                    continue
                skill_id = str(skill.get("id") or "")
                for index, example_text in enumerate(skill.get("examples") or []):
                    example_count += 1
                    example_context = "ctx-" + secrets.token_hex(16)
                    response = rpc(base, {
                        "jsonrpc": "2.0",
                        "id": f"card-{skill_id}-{index}",
                        "method": "SendMessage",
                        "params": {
                            "contextId": example_context,
                            "configuration": {"returnImmediately": True},
                            "message": message(
                                f"m-card-{skill_id}-{index}",
                                context_id=example_context,
                                parts=[{"text": str(example_text)}],
                            ),
                        },
                    })
                    result = response.get("result") or {}
                    label = f"{skill_id}[{index}]"
                    if skill_id in expected_products:
                        task = result.get("task") or {}
                        product = request_product(workspace, task.get("id", ""))
                        item_ok = (
                            bool(task.get("id"))
                            and task.get("contextId") == example_context
                            and product == expected_products[skill_id]
                        )
                        example_results[label] = product or "unrouted"
                        if task.get("id"):
                            rpc(base, {
                                "jsonrpc": "2.0",
                                "id": "cancel-" + task["id"],
                                "method": "CancelTask",
                                "params": {"id": task["id"]},
                            })
                    else:
                        reply_message = result.get("message") or {}
                        reply_text = " ".join(
                            str(part.get("text") or "")
                            for part in reply_message.get("parts", [])
                            if isinstance(part, dict)
                        )
                        if skill_id == "a2a-audit-request":
                            missing = set()
                            for part in reply_message.get("parts", []):
                                payload = part.get("data") if isinstance(part, dict) else None
                                if isinstance(payload, dict):
                                    missing.update(
                                        str(item) for item in payload.get("missing") or []
                                    )
                            item_ok = (
                                bool(reply_message)
                                and {"org_name", "website", "store_info"}.issubset(missing)
                                and "未识别的 skill" not in reply_text
                            )
                            example_results[label] = sorted(missing) or "unrouted"
                        else:
                            item_ok = (
                                bool(reply_message)
                                and any("data" in part for part in reply_message.get("parts", [])
                                        if isinstance(part, dict))
                                and "未识别的 skill" not in reply_text
                            )
                            example_results[label] = "facts" if item_ok else "unrouted"
                    examples_ok = examples_ok and item_ok
            record(
                "Agent Card 全部文本示例可路由到对应技能",
                examples_ok
                and example_count > 0
                and len(example_results) == example_count,
                example_results,
            )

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
                and listed1.get("totalSize") == 3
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
                and listed2.get("totalSize") == 3
                and len(listed2.get("tasks") or []) == 1
                and listed2["tasks"][0].get("id") != listed1["tasks"][0].get("id"),
                listed2,
            )

            oversized = rpc(base, {
                "jsonrpc": "2.0", "id": 10, "method": "ListTasks",
                "params": {"contextId": context_id, "pageSize": 101},
            })
            record("ListTasks pageSize 上限 100", error_ok(oversized, -32602), oversized)

            filtered = rpc(base, {
                "jsonrpc": "2.0", "id": 10.1, "method": "ListTasks",
                "params": {
                    "contextId": context_id,
                    "status": "TASK_STATE_SUBMITTED",
                    "pageSize": 100,
                },
            })
            filtered_tasks = (filtered.get("result") or {}).get("tasks") or []
            record(
                "ListTasks status 过滤",
                bool(filtered_tasks)
                and all(item.get("status", {}).get("state") == "TASK_STATE_SUBMITTED"
                        for item in filtered_tasks),
                [item.get("id") for item in filtered_tasks],
            )

            alternate_state_filters = {}
            for status in (
                    "TASK_STATE_UNSPECIFIED", "TASK_STATE_WORKING",
                    "TASK_STATE_COMPLETED", "TASK_STATE_FAILED",
                    "TASK_STATE_CANCELED", "TASK_STATE_INPUT_REQUIRED",
                    "TASK_STATE_REJECTED", "TASK_STATE_AUTH_REQUIRED"):
                alternate_state_filters[status] = rpc(base, {
                    "jsonrpc": "2.0", "id": "state-" + status.lower(),
                    "method": "ListTasks",
                    "params": {"contextId": context_id, "status": status},
                })
            record(
                "ListTasks 接受完整 A2A TaskState 过滤枚举",
                all(
                    "error" not in response
                    and (response.get("result") or {}).get("totalSize") == 0
                    for response in alternate_state_filters.values()
                ),
                alternate_state_filters,
            )

            after_old = rpc(base, {
                "jsonrpc": "2.0", "id": 10.2, "method": "ListTasks",
                "params": {
                    "contextId": context_id,
                    "statusTimestampAfter": "2000-01-01T00:00:00Z",
                },
            })
            after_future = rpc(base, {
                "jsonrpc": "2.0", "id": 10.3, "method": "ListTasks",
                "params": {
                    "contextId": context_id,
                    "statusTimestampAfter": "2099-01-01T00:00:00Z",
                },
            })
            record(
                "ListTasks statusTimestampAfter 过滤",
                (after_old.get("result") or {}).get("totalSize") == 3
                and (after_future.get("result") or {}).get("totalSize") == 0,
                {
                    "old": after_old.get("result"),
                    "future": after_future.get("result"),
                },
            )

            isolated = rpc(base, {
                "jsonrpc": "2.0", "id": 11, "method": "ListTasks",
                "params": {"contextId": "ctx-" + secrets.token_hex(16)},
            })
            isolated_tasks = (isolated.get("result") or {}).get("tasks") or []
            record("ListTasks context 访问隔离", isolated_tasks == [], isolated)

            weak_context = rpc(base, {
                "jsonrpc": "2.0", "id": 11.1, "method": "ListTasks",
                "params": {"contextId": "ctx-0123456789ab"},
            })
            record(
                "低熵 contextId 被拒绝",
                error_ok(weak_context, -32602),
                weak_context,
            )

            cancelled = rpc(base, {
                "jsonrpc": "2.0", "id": 12, "method": "CancelTask",
                "params": {"id": task1["id"]},
            })
            cancelled2 = rpc(base, {
                "jsonrpc": "2.0", "id": 13, "method": "CancelTask",
                "params": {"id": task1["id"]},
            })
            cancel_task1 = cancelled.get("result") or {}
            cancel_task2 = cancelled2.get("result") or {}
            state1 = cancel_task1.get("status", {}).get("state")
            state2 = cancel_task2.get("status", {}).get("state")
            record(
                "CancelTask 直接返回 Task 且幂等",
                state1 == state2 == "TASK_STATE_CANCELED"
                and "task" not in cancel_task1
                and cancel_task1.get("id") == task1["id"],
                {"first": state1, "second": state2},
            )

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
                failed_task = failed.get("result") or {}
                status_message = failed_task.get("status", {}).get("message") or {}
                text = " ".join(
                    str(part.get("text") or "")
                    for part in status_message.get("parts", [])
                    if isinstance(part, dict)
                )
                record(
                    "公开失败状态不泄露内部异常",
                    failed_task.get("status", {}).get("state") == "TASK_STATE_FAILED"
                    and status_message.get("taskId") == task2["id"]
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
                    "Artifact 声明 mediaType 与 filename，空产物为数组",
                    all(isinstance(item.get("artifacts"), list) for item in items)
                    and part.get("mediaType") == "image/png"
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
            push = rpc(base, {
                "jsonrpc": "2.0", "id": 18,
                "method": "ListTaskPushNotificationConfigs",
                "params": {"taskId": "Q00000000000000-000000000000"},
            })
            record(
                "未声明 streaming / pushNotifications 返回规范错误",
                error_ok(streaming, -32004) and error_ok(push, -32003),
                {"streaming": streaming, "push": push},
            )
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
