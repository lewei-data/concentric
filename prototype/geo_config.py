#!/usr/bin/env python3
"""GEO 配置后台：读取 / 编辑 / 部署公开 GEO 文件。

只被 prototype/server.py 的老板专属 API 调用；不做公开路由。
部署目标固定为 208 上的 /var/www/tongxinyuan，文件白名单以外的路径不可写、不可传。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

BASE_DIR = Path(__file__).resolve().parent
WORKSPACE = BASE_DIR / "workspace"
BACKUP_DIR = WORKSPACE / "geo-backups"
STATE_PATH = WORKSPACE / "geo-deploy-state.json"

# key -> (相对 prototype 的路径, 页面显示名, 是否部署到 208 静态目录)
FILES = {
    "landing.html": ("landing.html", "公开落地页（本地应用侧）", False),
    "cases.html": ("cases.html", "行业案例独立页", True),
    "robots.txt": ("robots.txt", "robots 爬虫策略", True),
    "llms.txt": ("llms.txt", "llms.txt agent 可读目录", True),
    "sitemap.xml": ("sitemap.xml", "sitemap 公开页索引", True),
    "ontology.ttl": ("ontology.ttl", "站点本体 Turtle", True),
    "ontology-shacl.ttl": ("ontology-shacl.ttl", "SHACL 校验图形", True),
    "audit-log.txt": ("audit-log.txt", "追加式复检记录", True),
    "offer.json": ("offer.json", "AUDIT-8 L7 可交易 Offer", True),
    "agent-card.json": ("agent-card.json", "A2A Agent Card（v1.0）", True),
    "evidence/evidence.html": ("evidence/evidence.html", "证据索引页", True),
    "evidence/method.html": ("evidence/method.html", "审计方法页", True),
    "evidence/faq.html": ("evidence/faq.html", "常见问题页", True),
    "evidence/audit-sample.html": ("evidence/audit-sample.html", "审计样本页", True),
    "evidence/delivery-sample.html": ("evidence/delivery-sample.html", "交付样本页", True),
    "evidence/service.html": ("evidence/service.html", "服务范围页", True),
    "evidence/pricing.html": ("evidence/pricing.html", "计价口径页", True),
    "evidence/a2a.html": ("evidence/a2a.html", "A2A 接入说明页", True),
}

PUBLIC_BASE_URL = os.environ.get("OPC_GEO_PUBLIC_BASE", "https://ai.boraydata.com")
DEPLOY_HOST = os.environ.get("OPC_GEO_DEPLOY_HOST", "boray@192.168.21.208")
DEPLOY_DIR = os.environ.get("OPC_GEO_DEPLOY_DIR", "/var/www/tongxinyuan")
SSH_KEY = os.environ.get(
    "OPC_GEO_SSH_KEY",
    str(BASE_DIR.parent / ".cache" / "id_ed25519_boray_208"),
)

PUBLIC_GET_PATHS = [
    "/cases",
    "/robots.txt",
    "/llms.txt",
    "/sitemap.xml",
    "/ontology.ttl",
    "/ontology-shacl.ttl",
    "/audit-log.txt",
    "/offer.json",
    "/.well-known/agent-card.json",
    "/evidence",
    "/method",
    "/faq",
    "/audit-sample",
    "/delivery-sample",
    "/service",
    "/pricing",
    "/a2a-guide",
]

# 公开正文中绝不允许出现的内部基础设施信息
FORBIDDEN_PUBLIC = (
    "/opt/sefs", "/home/boray", "server.py", "sudo systemctl",
    "opc-workbench.service", "192.168.", "CodeBuddy",
)


class GeoConfigError(ValueError):
    pass


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _audit(action: str, detail: dict, actor: str = "") -> None:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    rec = {"at": _now(), "actor": actor or "内部审计流程（自动）",
           "action": action, **detail}
    with (WORKSPACE / "geo-config-audit.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _path_for(key: str) -> Path:
    if key not in FILES:
        raise GeoConfigError(f"未知配置文件：{key}")
    path = (BASE_DIR / FILES[key][0]).resolve()
    if BASE_DIR not in path.parents or not path.is_file():
        raise GeoConfigError(f"配置文件不存在或越界：{key}")
    return path


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read(key: str) -> str:
    return _path_for(key).read_text(encoding="utf-8")


def _jsonld_blocks(text: str) -> list[str]:
    return re.findall(
        r'<script type="application/ld\+json">\s*(.*?)\s*</script>',
        text, re.S,
    )


def _walk_json(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _safe_xml(text: str) -> ET.Element:
    """拒绝 DTD/实体后再解析，避免 XXE 与实体膨胀。"""
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise GeoConfigError("XML 不允许 DOCTYPE / ENTITY 声明")
    return ET.fromstring(text)


def _turtle_triples(text: str) -> int:
    """无需 rdflib 的粗计数：统计以 . 结束的非注释、非 @prefix 语句。"""
    count = 0
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("@prefix"):
            continue
        if s.endswith(" ."):
            count += 1
    return count


def _meta(key: str) -> dict:
    path = _path_for(key)
    text = path.read_text(encoding="utf-8")
    st = path.stat()
    return {
        "key": key,
        "label": FILES[key][1],
        "deploy": FILES[key][2],
        "bytes": st.st_size,
        "sha256": _sha256(text)[:12],
        "updated": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
    }


def _deploy_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"at": None, "ok": None, "files": {}, "http": {}}


def overview() -> dict:
    """页面概览：身份字段、文件清单、sitemap/robots 摘要、最近部署状态。"""
    files = []
    for key in FILES:
        try:
            files.append(_meta(key))
        except GeoConfigError:
            continue

    identity = {}
    try:
        blocks = _jsonld_blocks(_read("landing.html"))
        if blocks:
            data = json.loads(blocks[0])
            identity = {
                "name": data.get("name") or "",
                "alternateName": data.get("alternateName") or "",
                "url": data.get("url") or "",
                "description": data.get("description") or "",
                "sameAs": data.get("sameAs") or [],
            }
    except Exception:
        identity = {}

    sitemap_urls: list[str] = []
    try:
        root = _safe_xml(_read("sitemap.xml"))
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        sitemap_urls = [e.text or "" for e in root.iter(ns + "loc")]
    except Exception:
        pass

    robots = _read("robots.txt")
    agents = sorted(set(re.findall(r"^User-agent:\s*(.+?)\s*$", robots, re.M)))
    llms = _read("llms.txt")
    llms_links = re.findall(r"\]\((https://ai\.boraydata\.com[^)]*)\)", llms)

    try:
        ontology_triples = _turtle_triples(_read("ontology.ttl"))
    except Exception:
        ontology_triples = 0

    return {
        "ok": True,
        "identity": identity,
        "files": files,
        "summary": {
            "sitemapUrls": sitemap_urls,
            "sitemapCount": len(sitemap_urls),
            "robotsAgents": agents,
            "llmsLinks": len(llms_links),
            "ontologyTriples": ontology_triples,
        },
        "deploy": _deploy_state(),
        "target": {
            "host": DEPLOY_HOST,
            "dir": DEPLOY_DIR,
            "publicBase": PUBLIC_BASE_URL,
        },
    }


def file_content(key: str) -> dict:
    path = _path_for(key)
    meta = _meta(key)
    return {**meta, "content": path.read_text(encoding="utf-8")}


def _nonempty_strings(value) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, str) and item.strip() for item in value)
        and len(set(value)) == len(value)
    )


def _validate_agent_card(card: dict) -> None:
    missing = [
        key for key in (
            "name", "description", "version", "supportedInterfaces", "capabilities",
            "defaultInputModes", "defaultOutputModes", "skills",
        )
        if key not in card
    ]
    if missing:
        raise GeoConfigError(f"Agent Card 缺少必填字段：{', '.join(missing)}")
    for key in ("name", "description", "version"):
        if not isinstance(card.get(key), str) or not card[key].strip():
            raise GeoConfigError(f"Agent Card.{key} 必须是非空字符串")
    if not re.fullmatch(r"\d+\.\d+\.\d+", card["version"]):
        raise GeoConfigError("Agent Card.version 必须是语义化版本，例如 1.0.0")

    interfaces = card.get("supportedInterfaces")
    if not isinstance(interfaces, list) or not interfaces:
        raise GeoConfigError("Agent Card.supportedInterfaces 必须是非空数组")
    seen_urls = set()
    for index, interface in enumerate(interfaces):
        prefix = f"Agent Card.supportedInterfaces[{index}]"
        if not isinstance(interface, dict):
            raise GeoConfigError(f"{prefix} 必须是对象")
        url = interface.get("url")
        parsed = urlparse(str(url or ""))
        if parsed.scheme != "https" or not parsed.netloc:
            raise GeoConfigError(f"{prefix}.url 必须是生产 HTTPS URL")
        if interface.get("protocolBinding") != "JSONRPC":
            raise GeoConfigError(f"{prefix}.protocolBinding 必须是 JSONRPC")
        if interface.get("protocolVersion") != "1.0":
            raise GeoConfigError(f"{prefix}.protocolVersion 必须是 1.0")
        if parsed.path.rstrip("/") != "/a2a/v1":
            raise GeoConfigError(f"{prefix}.url 路径必须是 /a2a/v1")
        expected = urlparse(PUBLIC_BASE_URL)
        if (parsed.scheme, parsed.netloc) != (expected.scheme, expected.netloc):
            raise GeoConfigError(f"{prefix}.url 必须使用 OPC_GEO_PUBLIC_BASE 的公网域名")
        if url in seen_urls:
            raise GeoConfigError("Agent Card.supportedInterfaces.url 不得重复")
        seen_urls.add(url)

    capabilities = card.get("capabilities")
    if not isinstance(capabilities, dict):
        raise GeoConfigError("Agent Card.capabilities 必须是对象")
    for key in ("streaming", "pushNotifications", "extendedAgentCard"):
        if capabilities.get(key) is not False:
            raise GeoConfigError(f"Agent Card.capabilities.{key} 必须显式为 false")
    if not isinstance(capabilities.get("extensions", []), list):
        raise GeoConfigError("Agent Card.capabilities.extensions 必须是数组")
    if not isinstance(card.get("securityRequirements", []), list):
        raise GeoConfigError("Agent Card.securityRequirements 必须是数组")

    for key in ("defaultInputModes", "defaultOutputModes"):
        if not _nonempty_strings(card.get(key)):
            raise GeoConfigError(f"Agent Card.{key} 必须是非空且不重复的媒体类型数组")

    provider = card.get("provider")
    if provider is not None:
        if not isinstance(provider, dict):
            raise GeoConfigError("Agent Card.provider 必须是对象")
        if not isinstance(provider.get("organization"), str) or not provider["organization"].strip():
            raise GeoConfigError("Agent Card.provider.organization 必须是非空字符串")
        parsed = urlparse(str(provider.get("url") or ""))
        if parsed.scheme != "https" or not parsed.netloc:
            raise GeoConfigError("Agent Card.provider.url 必须是 HTTPS URL")
    doc_url = urlparse(str(card.get("documentationUrl") or ""))
    if doc_url.scheme != "https" or not doc_url.netloc or doc_url.path.rstrip("/") != "/a2a-guide":
        raise GeoConfigError("Agent Card.documentationUrl 必须指向 /a2a-guide")

    skills = card.get("skills")
    if not isinstance(skills, list) or not skills:
        raise GeoConfigError("Agent Card.skills 必须是非空数组")
    seen_ids = set()
    for index, skill in enumerate(skills):
        prefix = f"Agent Card.skills[{index}]"
        if not isinstance(skill, dict):
            raise GeoConfigError(f"{prefix} 必须是对象")
        for key in ("id", "name", "description"):
            if not isinstance(skill.get(key), str) or not skill[key].strip():
                raise GeoConfigError(f"{prefix}.{key} 必须是非空字符串")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", skill["id"]):
            raise GeoConfigError(f"{prefix}.id 必须是小写 kebab-case")
        if skill["id"] in seen_ids:
            raise GeoConfigError(f"Agent Card.skills.id 重复：{skill['id']}")
        seen_ids.add(skill["id"])
        if not _nonempty_strings(skill.get("tags")):
            raise GeoConfigError(f"{prefix}.tags 必须是非空且不重复的字符串数组")
        for key in ("examples", "inputModes", "outputModes"):
            if key in skill and not (
                isinstance(skill[key], list)
                and all(isinstance(item, str) and item.strip() for item in skill[key])
            ):
                raise GeoConfigError(f"{prefix}.{key} 必须是字符串数组")

    required_skills = {
        "geo-fact-lookup", "image-generation", "video-generation", "a2a-audit-request",
    }
    if seen_ids != required_skills:
        raise GeoConfigError(
            "Agent Card.skills 必须且只能声明 "
            + "、".join(sorted(required_skills))
        )
    image = next(item for item in skills if item["id"] == "image-generation")
    video = next(item for item in skills if item["id"] == "video-generation")
    if not any(str(mode).startswith("image/") for mode in image.get("inputModes", [])):
        raise GeoConfigError("image-generation.inputModes 必须声明图像媒体类型")
    if not any(str(mode).startswith("image/") for mode in image.get("outputModes", [])):
        raise GeoConfigError("image-generation.outputModes 必须声明图像媒体类型")
    if "video/mp4" not in video.get("outputModes", []):
        raise GeoConfigError("video-generation.outputModes 必须声明 video/mp4")


def validate(key: str, content: str) -> None:
    if len(content.encode("utf-8")) > 500_000:
        raise GeoConfigError("文件超过 500KB，拒绝保存")
    if "\x00" in content:
        raise GeoConfigError("包含空字节，拒绝保存")
    for token in FORBIDDEN_PUBLIC:
        if token in content:
            raise GeoConfigError(f"公开配置不得包含内部基础设施信息：{token}")

    rel = FILES[key][0]
    if rel == "sitemap.xml":
        try:
            _safe_xml(content)
        except ET.ParseError as e:
            raise GeoConfigError(f"sitemap XML 解析失败：{e}") from e
    if rel.endswith(".html"):
        blocks = _jsonld_blocks(content)
        if not blocks:
            raise GeoConfigError("HTML 缺少 application/ld+json 结构化数据")
        try:
            data = json.loads(blocks[0])
        except json.JSONDecodeError as e:
            raise GeoConfigError(f"JSON-LD 解析失败：{e}") from e
        if "service-b2a" in content:
            raise GeoConfigError("公开页面仍引用旧实体 #service-b2a，应改为 #service-a2a")
        service_nodes = [
            node for node in _walk_json(data)
            if node.get("@type") == "Service"
            or (isinstance(node.get("@type"), list) and "Service" in node["@type"])
        ]
        canonical_service_id = PUBLIC_BASE_URL.rstrip("/") + "/#service-a2a"
        for node in service_nodes:
            if node.get("@id") != canonical_service_id:
                raise GeoConfigError("Service JSON-LD 的 @id 必须是 /#service-a2a")
            if node.get("name") != "A2A 服务体系":
                raise GeoConfigError("Service JSON-LD 的 name 必须是「A2A 服务体系」")
    if rel == "ontology.ttl":
        if "Service_b2a" in content or "B2A 业务服务" in content:
            raise GeoConfigError("站点本体仍包含旧 B2A 服务实体")
        if "ex:Service_a2a" not in content or 'schema:name "A2A 服务体系"@zh' not in content:
            raise GeoConfigError("站点本体必须声明唯一的 ex:Service_a2a")
    if rel == "llms.txt" and "https://ai.boraydata.com/" not in content:
        raise GeoConfigError("llms.txt 必须包含站点根 URL")
    if rel == "agent-card.json":
        try:
            card = json.loads(content)
        except json.JSONDecodeError as e:
            raise GeoConfigError(f"Agent Card JSON 解析失败：{e}") from e
        if not isinstance(card, dict):
            raise GeoConfigError("Agent Card 根节点必须是对象")
        _validate_agent_card(card)


def write_file(key: str, content: str, actor: str = "") -> dict:
    path = _path_for(key)
    validate(key, content)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = BACKUP_DIR / f"{key.replace('/', '__')}.{stamp}.bak"
    shutil.copyfile(path, backup)
    tmp = path.with_name(path.name + ".geo-tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)
    _audit("write_file", {"key": key, "sha256": _sha256(content)[:12],
                          "backup": backup.name}, actor)
    return {**_meta(key), "backup": backup.name}


def _ssh_base() -> list[str]:
    if not os.path.isfile(SSH_KEY):
        raise GeoConfigError("部署私钥不可用，请检查 OPC_GEO_SSH_KEY")
    return [
        "ssh", "-T", "-i", SSH_KEY,
        "-o", "IdentitiesOnly=yes",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        DEPLOY_HOST,
    ]


def _http_check(paths: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for path in paths:
        code = 0
        for attempt in range(3):
            try:
                proc = subprocess.run(
                    ["curl", "--noproxy", "*", "--max-time", "15", "-sS",
                     "-o", os.devnull, "-w", "%{http_code}", PUBLIC_BASE_URL + path],
                    capture_output=True, text=True, timeout=20,
                )
                code = int(proc.stdout.strip() or 0)
            except Exception:
                code = 0
            if code == 200:
                break
        out[path] = code
    return out


def _a2a_probe() -> dict:
    """用公开 JSON-RPC 错误路径验证路由、版本头与协议响应，不创建任务。"""
    payload = {
        "jsonrpc": "2.0",
        "id": "geo-deploy-a2a-check",
        "method": "GetTask",
        "params": {"id": "Q00000000000000-000000000000"},
    }
    result = {"ok": False, "http": 0, "code": None, "reason": "", "error": ""}
    for _ in range(3):
        try:
            proc = subprocess.run(
                [
                    "curl", "--noproxy", "*", "--max-time", "20", "-sS",
                    "-w", "\n%{http_code}", "-X", "POST",
                    "-H", "Content-Type: application/json",
                    "-H", "A2A-Version: 1.0",
                    "--data-binary", json.dumps(payload, ensure_ascii=False),
                    PUBLIC_BASE_URL + "/a2a/v1",
                ],
                capture_output=True, text=True, timeout=25,
            )
            body, _, status = proc.stdout.rpartition("\n")
            result["http"] = int(status.strip() or 0)
            data = json.loads(body)
            error = data.get("error") if isinstance(data, dict) else {}
            if isinstance(error, dict):
                result["code"] = error.get("code")
                details = error.get("data")
                if isinstance(details, list) and details:
                    info = next(
                        (item for item in details
                         if isinstance(item, dict)
                         and item.get("@type") == "type.googleapis.com/google.rpc.ErrorInfo"),
                        {},
                    )
                    result["reason"] = str(info.get("reason") or "")
            result["ok"] = (
                result["http"] == 200
                and result["code"] == -32001
                and result["reason"] == "TASK_NOT_FOUND"
            )
            if result["ok"]:
                return result
        except Exception as e:  # noqa: BLE001
            result["error"] = f"{type(e).__name__}: {e}"
    return result


def deploy(actor: str = "") -> dict:
    """把白名单公开文件上传到 208 静态目录，并做 nginx / GET 校验。"""
    payload: dict[str, str] = {}
    for key, (rel, _label, remote) in FILES.items():
        if not remote:
            continue
        text = _read(key)
        validate(key, text)
        payload[rel] = text

    with tempfile.TemporaryDirectory(prefix="geo-deploy-") as tmp:
        root = Path(tmp)
        for rel, text in payload.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        tar = subprocess.Popen(
            ["tar", "czf", "-", "-C", str(root), "."],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        ssh = subprocess.Popen(
            _ssh_base() + [
                "sudo", "-n", "mkdir", "-p", DEPLOY_DIR, "&&",
                "sudo", "-n", "tar", "xzf", "-", "-C", DEPLOY_DIR, "&&",
                "sudo", "-n", "find", DEPLOY_DIR, "-type", "d", "-exec", "chmod", "755", "{}", "+", "&&",
                "sudo", "-n", "find", DEPLOY_DIR, "-type", "f", "-exec", "chmod", "644", "{}", "+",
            ],
            stdin=tar.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        assert tar.stdout is not None
        tar.stdout.close()
        ssh_out, ssh_err = ssh.communicate(timeout=120)
        tar_err = tar.stderr.read().decode("utf-8", "replace") if tar.stderr else ""
        tar.wait(timeout=10)
        if ssh.returncode != 0:
            raise GeoConfigError(f"上传失败：{ssh_err.decode('utf-8', 'replace').strip() or tar_err.strip()}")

    nt = subprocess.run(
        _ssh_base() + ["sudo", "-n", "nginx", "-t"],
        capture_output=True, text=True, timeout=60,
    )
    nginx_ok = nt.returncode == 0
    http = _http_check(PUBLIC_GET_PATHS)
    a2a = _a2a_probe()
    state = {
        "at": _now(),
        "actor": actor or "内部审计流程（自动）",
        "host": DEPLOY_HOST,
        "dir": DEPLOY_DIR,
        "ok": nginx_ok and all(v == 200 for v in http.values()) and a2a["ok"],
        "nginxTest": "ok" if nginx_ok else (nt.stderr or nt.stdout).strip(),
        "files": {key: _sha256(text)[:12] for key, text in payload.items()},
        "http": http,
        "a2a": a2a,
    }
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    _audit("deploy", {"ok": state["ok"], "files": len(state["files"]),
                      "http": state["http"], "a2a": state["a2a"]}, state["actor"])
    return state
