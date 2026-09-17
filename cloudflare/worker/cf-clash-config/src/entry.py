"""Clash Config Worker（Python 版）— 平台配置分发（全静态）

架构：GitHub Actions 生成各平台配置 → 复制进 assets/ → 随 worker 一起部署；
本 Worker 按路径从静态资源读取并返回，附加订阅流量信息头。

路由：
  GET  /<platform>           返回原始 Clash 配置（YAML），附加 Subscription-Userinfo 头
  GET  /<platform>?anchors=1 返回 YAML 锚点版配置
  GET  /                     DEFAULT_PLATFORM 的配置；未设置时返回使用说明
  GET  /<platform>?debug=1   调试信息（订阅流量详情、剩余流量总和等）

配置来源：ASSETS 静态资源绑定（assets/ 目录随 worker 部署），
原始配置为 /<platform>.yaml，锚点版为 /<platform>.anchor.yaml。

订阅流量头：优先 SUBSCRIPTION_SOURCES（可选）；未设置时从所取配置的
proxy-providers 段自动提取订阅 URL，聚合 subscription-userinfo
（upload/download/total 求和、expire 取最早 = 剩余流量总和由客户端计算）。

UA 列表来自 env.USER_AGENTS（逗号分隔，clash-verge 优先，见 wrangler vars）：
部分面板只对认识的客户端 UA 返回流量头。
"""

import asyncio
import json
import re
import time

from workers import Response, WorkerEntrypoint, fetch

from core.subscription import PLATFORM_RE, format_bytes
from core.traffic import collect_from_probes, parse_traffic_snapshot, probe_async

# 运行时参数全部来自 wrangler vars（数据与代码分离），代码零硬编码


def _env_int(env, name: str) -> int:
    value = getattr(env, name, None)
    if value is None or value == "":
        raise RuntimeError(f"{name} is not set in wrangler vars")
    return int(value)


def _env_user_agents(env) -> list[str]:
    """env.USER_AGENTS（逗号分隔）→ 列表；未设置时用 clash-verge 兜底。

    注意：workers 运行时对未声明的 var 抛 AttributeError（非 JS 的 undefined），
    可选变量一律用 getattr 防御式读取。
    """
    raw = getattr(env, "USER_AGENTS", None) or "clash-verge/v2.0.0"
    return [s.strip() for s in raw.split(",") if s.strip()]


def _json_response(data: dict, status: int = 200) -> Response:
    """JSON 响应（workers.Response 负责 Python dict → JS 的转换）。"""
    return Response(
        json.dumps(data, ensure_ascii=False, indent=2),
        status=status,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Access-Control-Allow-Origin": "*",
        },
    )


def _parse_subscription_sources(env, config_yaml: str) -> list[str]:
    """环境变量优先；未设置时从配置的 proxy-providers 段自动提取订阅 URL。"""
    raw = getattr(env, "SUBSCRIPTION_SOURCES", None)
    if raw and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return list(dict.fromkeys(str(s) for s in parsed if s))
        except Exception:
            pass
        return list(dict.fromkeys(s.strip() for s in raw.split(",") if s.strip()))

    # 从配置提取（只切取 proxy-providers 段；只匹配机场定义层（缩进 4）的 url，
    # 排除 health-check（缩进更深）与 DNS 等其它段里的 url）
    start = config_yaml.find("proxy-providers:")
    if start == -1:
        return []
    rest = config_yaml[start + len("proxy-providers:"):]
    end = re.search(r"\n[a-z][a-z0-9-]*:", rest)
    section = rest[: end.start()] if end else rest
    return list(dict.fromkeys(re.findall(r"^    url:\s*[\"']?(https?://[^\"'\s]+)", section, re.M)))


async def _fetch_with_timeout(url: str, timeout_s: int, headers: dict):
    """带超时的订阅拉取。

    注意：不能用 js setTimeout + Python 回调（Pyodide 下会致命崩溃），
    用 asyncio.wait_for 放弃等待；底层请求可能继续完成，但不再阻塞。
    """
    try:
        return await asyncio.wait_for(fetch(url, headers=headers), timeout_s)
    except TimeoutError:
        return None


async def _fetch_headers(url: str, ua: str):
    """workers.fetch 适配器：probe_async 需要的 (status, headers)。"""
    resp = await fetch(url, headers={"User-Agent": ua})
    return resp.status, resp.headers


async def _fetch_traffic_snapshot(env, request_url: str) -> dict:
    """从 ASSETS 读取 traffic.json（生成时注入的快照：各订阅流量 + 合并汇总）。"""
    from urllib.parse import urlparse

    u = urlparse(request_url)
    asset_url = f"{u.scheme}://{u.netloc}/traffic.json"
    resp = await env.ASSETS.fetch(asset_url)
    if not resp.ok:
        return {"traffic": {}, "summary": {}}
    return parse_traffic_snapshot(await resp.text())


# ---- 进程内缓存（时长来自 env 配置） ----

_config_cache: dict[tuple[str, bool], tuple[float, str]] = {}
_traffic_cache: dict[tuple, tuple[float, dict]] = {}


async def _fetch_config(env, request_url: str, platform: str, anchors: bool = False) -> str | None:
    """按平台和版本从 ASSETS 读取配置，缓存按版本隔离。"""
    cache_ttl = _env_int(env, "CONFIG_CACHE_TTL_S")
    now = time.time()
    cache_key = (platform, anchors)
    cached = _config_cache.get(cache_key)
    if cached and now < cached[0]:
        return cached[1]
    from urllib.parse import urlparse

    u = urlparse(request_url)
    suffix = ".anchor.yaml" if anchors else ".yaml"
    asset_url = f"{u.scheme}://{u.netloc}/{platform}{suffix}"
    resp = await env.ASSETS.fetch(asset_url)
    if not resp.ok:
        return None
    body = await resp.text()
    _config_cache[cache_key] = (now + cache_ttl, body)
    return body


async def _probe_source(env, url: str, user_agents: list[str]) -> dict:
    """逐 UA 探测订阅源，返回 {ok, info, attempts}——attempts 记录每个 UA 的结果
    （timeout / ok / no-userinfo / error），供 debug 定位。"""
    timeout_s = _env_int(env, "TRAFFIC_TIMEOUT_S")
    attempts = []
    for ua in user_agents:
        try:
            resp = await _fetch_with_timeout(url, timeout_s, {"User-Agent": ua})
            if resp is None:
                attempts.append({"ua": ua, "result": "timeout"})
                continue
            info = parse_userinfo(resp.headers)
            attempts.append({"ua": ua, "result": "ok" if info else "no-userinfo", "status": resp.status})
            if info:
                return {"ok": True, "info": info, "attempts": attempts}
        except Exception as e:
            attempts.append({"ua": ua, "result": f"error: {e}"})
    return {"ok": False, "info": None, "attempts": attempts}


async def _fetch_traffic(env, url: str, user_agents: list[str]) -> dict | None:
    """依次尝试 UA 列表，拿到流量头即返回。"""
    result = await _probe_source(env, url, user_agents)
    return result["info"]


def _subscription_userinfo_header(traffic: dict) -> str | None:
    if not traffic:
        return None
    parts = []
    for key in ("upload", "download", "total", "expire"):
        if key in traffic:
            parts.append(f"{key}={traffic[key]}")
    return "; ".join(parts) or None


async def _handle(request, env):
    from urllib.parse import urlparse

    url = urlparse(request.url)
    segments = [s for s in url.path.split("/") if s]
    query = dict(p.split("=", 1) for p in url.query.split("&") if "=" in p)
    debug = query.get("debug") == "1"
    anchors = query.get("anchors") == "1"

    if request.method != "GET":
        return Response("Method Not Allowed", status=405)

    platform = (segments[0] if segments else (env.DEFAULT_PLATFORM or "")).lower()
    if not PLATFORM_RE.match(platform):
        return _json_response(
            {
                "error": "InvalidPlatform" if segments else "NoDefaultPlatform",
                "hint": "GET /<platform> 获取平台配置（如 /ios）；或设置 DEFAULT_PLATFORM",
            },
            400,
        )

    asset_name = f"{platform}{'.anchor' if anchors else ''}.yaml"
    body = await _fetch_config(env, request.url, platform, anchors)
    if body is None:
        return _json_response(
            {
                "error": "PlatformNotFound",
                "platform": platform,
                "message": f"静态资源 /{asset_name} 不存在（尚未生成或部署）",
            },
            404,
        )

    user_agents = _env_user_agents(env)
    sources = _parse_subscription_sources(env, body)
    snapshot = await _fetch_traffic_snapshot(env, request.url)

    if debug:
        timeout_s = _env_int(env, "TRAFFIC_TIMEOUT_S")
        probes = await asyncio.gather(
            *[probe_async(_fetch_headers, u, user_agents, timeout_s) for u in sources]
        ) if sources else []
        summary = collect_from_probes(probes, snapshot.get("traffic"))
        details = []
        for probe in probes:
            info = probe.info
            entry = {"url": probe.url, "ok": probe.ok}
            if probe.attempts and not probe.ok and not probe.fallback:
                # 失败：输出每个 UA 的探测结果，便于定位（超时/无头/报错）
                entry["attempts"] = [
                    {"ua": a.ua, "result": a.result, "status": a.status} for a in probe.attempts
                ]
            if probe.fallback:
                entry["source"] = "snapshot"
            if info:
                used = (info.get("upload") or 0) + (info.get("download") or 0)
                quota = info.get("total") or 0
                entry.update({
                    "used": format_bytes(used),
                    "total": format_bytes(quota),
                    "remaining": format_bytes(quota - used if quota else None),
                    "expire": info.get("expire"),
                })
            details.append(entry)
        used = (summary.get("upload") or 0) + (summary.get("download") or 0)
        quota = summary.get("total") or 0
        remaining = quota - used if quota else None
        remaining_str = format_bytes(remaining)
        if remaining is not None and remaining < 0:
            remaining_str = f"0 B（已超用 {format_bytes(-remaining)}）"
        return _json_response({
            "platform": platform,
            "assetPath": f"/{asset_name}",
            "subscriptionSources": sources,
            "trafficInfo": {
                "used": format_bytes(used),
                "total": format_bytes(quota),
                "remaining": remaining_str,
                "expire": summary.get("expire"),
            },
            "subscriptionDetails": details,
        })

    # 聚合订阅流量信息（失败不影响配置返回）
    timeout_s = _env_int(env, "TRAFFIC_TIMEOUT_S")
    probes = await asyncio.gather(
        *[probe_async(_fetch_headers, u, user_agents, timeout_s) for u in sources]
    ) if sources else []
    traffic = collect_from_probes(probes, snapshot.get("traffic"))
    if not traffic and snapshot.get("summary"):
        # 全部实时探测失败：直接用快照的合并汇总兜底
        traffic = dict(snapshot["summary"])

    headers = {
        "Content-Type": "text/yaml; charset=utf-8",
        "Access-Control-Allow-Origin": "*",
        "Content-Disposition": f"attachment; filename=clash-{asset_name}",
        "Profile-Update-Interval": str(_env_int(env, "PROFILE_UPDATE_INTERVAL_HOURS")),
    }
    info_header = _subscription_userinfo_header(traffic)
    if info_header:
        headers["Subscription-Userinfo"] = info_header

    return Response(body, status=200, headers=headers)


def _is_debug(request) -> bool:
    from urllib.parse import urlparse

    query = urlparse(request.url).query
    return "debug=1" in query


class Default(WorkerEntrypoint):
    """新版入口类（2025-08-14 起默认风格）：fetch handler + self.env。

    异常处理：?debug=1 时返回完整 traceback 便于排障；
    否则返回通用 500，不暴露任何异常/调试信息。
    """

    async def fetch(self, request):
        try:
            return await _handle(request, self.env)
        except Exception:
            import traceback

            if _is_debug(request):
                return Response(
                    "Worker Error:\n" + traceback.format_exc(),
                    status=500,
                    headers={"Content-Type": "text/plain; charset=utf-8"},
                )
            return Response(
                "Internal Server Error",
                status=500,
                headers={"Content-Type": "text/plain; charset=utf-8"},
            )
