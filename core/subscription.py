"""订阅/流量公共逻辑：generator 与 worker 共享（worker Python 化后直接 import core）。

包含：
- subscription-userinfo 响应头解析
- 跨订阅流量聚合（upload/download/total 求和、expire 取最早）
- 字节数人类可读格式化
- 订阅格式识别与节点计数（Clash YAML / base64 URI 列表 / 明文 URI 列表）
"""

import base64
import json
import re
from urllib.parse import unquote

# 常见代理协议前缀（识别 URI 列表格式的订阅）
PROXY_PROTOCOLS = (
    "ss://", "ssr://", "vmess://", "vless://", "trojan://",
    "hysteria://", "hysteria2://", "hy2://", "tuic://", "wireguard://",
)

# 平台名约束：小写字母/数字/连字符，1-32 位（generator 与 worker 一致）
PLATFORM_RE = re.compile(r"^[a-z0-9-]{1,32}$")


def parse_userinfo(headers) -> dict:
    """subscription-userinfo 响应头 → {upload, download, total, expire}（缺失键不出现）。"""
    raw = headers.get("subscription-userinfo") or headers.get("Subscription-Userinfo")
    if not raw:
        return {}
    info = {}
    for part in raw.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        try:
            info[key.strip().lower()] = int(value.strip())
        except ValueError:
            pass
    return {k: v for k, v in info.items() if k in ("upload", "download", "total", "expire")}


def aggregate_traffic(items: list[dict]) -> dict:
    """多个订阅的流量信息 → 汇总 {upload, download, total, expire}。

    upload/download/total 求和；expire 取最早（无 expire 时不出现在结果中）。
    """
    upload = download = total = 0
    expire = None
    for item in items:
        if not item:
            continue
        upload += item.get("upload") or 0
        download += item.get("download") or 0
        total += item.get("total") or 0
        if item.get("expire") is not None:
            expire = item["expire"] if expire is None else min(expire, item["expire"])
    result = {"upload": upload, "download": download, "total": total}
    if expire is not None:
        result["expire"] = expire
    return result


def format_bytes(value) -> str:
    """字节数 → 人类可读（None → '-'）。"""
    if value is None:
        return "-"
    if value == 0:
        return "0 B"
    k = 1024.0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < k or unit == "TB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= k
    return f"{value:.2f} TB"


def count_nodes(body: str) -> tuple[int, str]:
    """识别订阅格式并统计节点数，返回 (节点数, 格式)。

    支持三种格式：
    - Clash YAML（proxies: 列表）
    - base64 编码的 URI 列表（每行一个 vless:// 等）
    - 明文 URI 列表
    """
    import yaml

    # 1. Clash YAML
    try:
        doc = yaml.safe_load(body)
        if isinstance(doc, dict):
            nodes = doc.get("proxies")
            if isinstance(nodes, list):
                return len(nodes), "yaml"
    except yaml.YAMLError:
        pass

    # 2. base64 URI 列表（整个 body 只有 base64 字符时尝试解码）
    stripped = "".join(body.split())
    if stripped and re.fullmatch(r"[A-Za-z0-9+/=]+", stripped):
        try:
            decoded = base64.b64decode(stripped + "=" * (-len(stripped) % 4))
            text = decoded.decode("utf-8", errors="replace")
            uris = [l for l in (l.strip() for l in text.splitlines()) if l.startswith(PROXY_PROTOCOLS)]
            if uris:
                return len(uris), "base64"
        except Exception:
            pass

    # 3. 明文 URI 列表
    uris = [l for l in (l.strip() for l in body.splitlines()) if l.startswith(PROXY_PROTOCOLS)]
    if uris:
        return len(uris), "text"

    return 0, "unknown"


def extract_node_names(body: str) -> list[str]:
    """从 Clash YAML 或 URI 订阅中提取节点名称，供动态分组发现使用。"""
    import yaml

    try:
        doc = yaml.safe_load(body)
        if isinstance(doc, dict) and isinstance(doc.get("proxies"), list):
            return [
                str(node["name"])
                for node in doc["proxies"]
                if isinstance(node, dict) and node.get("name")
            ]
    except yaml.YAMLError:
        pass

    text = body
    stripped = "".join(body.split())
    if stripped and re.fullmatch(r"[A-Za-z0-9+/=]+", stripped):
        try:
            text = base64.b64decode(stripped + "=" * (-len(stripped) % 4)).decode(
                "utf-8", errors="replace"
            )
        except Exception:
            text = body

    names: list[str] = []
    for uri in (line.strip() for line in text.splitlines()):
        if not uri.startswith(PROXY_PROTOCOLS):
            continue
        if uri.startswith("vmess://"):
            try:
                encoded = uri.removeprefix("vmess://").split("#", 1)[0]
                raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4))
                vmess = json.loads(raw.decode("utf-8", errors="replace"))
                if vmess.get("ps"):
                    names.append(str(vmess["ps"]))
                    continue
            except Exception:
                pass
        if "#" in uri:
            name = unquote(uri.rsplit("#", 1)[1]).strip()
            if name:
                names.append(name)
    return names
