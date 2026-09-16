"""provider 可用性检查：生成前拉取订阅 URL，判定是否可用。

排除条件（确认不可用）：
- HTTP 非 2xx
- subscription-userinfo 的 expire 已过期
- 订阅响应为空 / 无法识别格式 / 无节点

网络异常/超时无法确认 → 保留并告警（保守，避免瞬时网络问题误删 provider）。

探测与流量解析复用 core.traffic（与 worker 共用同一套 API）。
"""

import concurrent.futures
import time
from dataclasses import dataclass, field

from core.subscription import aggregate_traffic, count_nodes, extract_node_names, format_bytes
from core.traffic import build_traffic_snapshot, probe_sync

CHECK_TIMEOUT_S = 10
CHECK_CONCURRENCY = 3


@dataclass
class ProviderCheckResult:
    name: str
    url: str
    ok: bool
    reason: str = ""
    status: int | None = None
    expire: int | None = None
    node_count: int | None = None
    upload: int | None = None
    download: int | None = None
    total: int | None = None
    node_names: list[str] = field(default_factory=list)


def check_provider(name: str, url: str, user_agents: list[str]) -> ProviderCheckResult:
    """检查单个 provider 的订阅 URL。"""
    probe = probe_sync(url, user_agents, CHECK_TIMEOUT_S)

    # 全部尝试都是网络失败 → 无法确认，保留
    if probe.body is None:
        last = probe.attempts[-1] if probe.attempts else None
        return ProviderCheckResult(
            name=name, url=url, ok=False, reason=f"网络异常: {last.result if last else 'unknown'}"
        )

    status = probe.status
    if not 200 <= (status or 0) < 300:
        return ProviderCheckResult(name=name, url=url, ok=False, reason=f"HTTP {status}", status=status)

    info = probe.info or {}
    expire = info.get("expire")
    if expire is not None and expire < int(time.time()):
        return ProviderCheckResult(
            name=name, url=url, ok=False, reason=f"订阅已过期（expire={expire}）",
            status=status, expire=expire,
            upload=info.get("upload"), download=info.get("download"), total=info.get("total"),
        )

    if not probe.body.strip():
        return ProviderCheckResult(name=name, url=url, ok=False, reason="订阅响应为空", status=status)

    node_count, fmt = count_nodes(probe.body)
    node_names = extract_node_names(probe.body)
    if node_count == 0:
        return ProviderCheckResult(
            name=name, url=url, ok=False, reason="订阅无节点（无法识别的格式）", status=status, node_count=0
        )

    return ProviderCheckResult(
        name=name, url=url, ok=True, status=status, expire=expire, node_count=node_count,
        upload=info.get("upload"), download=info.get("download"), total=info.get("total"),
        node_names=node_names,
    )


# 进程内缓存：一次 generate 生成多平台，订阅只拉一次（120s 内复用）
_cache: dict = {"key": None, "expires_at": 0.0, "results": {}}


def check_providers(providers: dict, user_agents: list[str]) -> dict[str, ProviderCheckResult]:
    """并发检查全部 provider，返回 {name: result}。"""
    if not providers:
        return {}
    key = tuple(sorted((name, p.get("url") or "") for name, p in providers.items())) + tuple(user_agents)
    now = time.time()
    if _cache["key"] == key and now < _cache["expires_at"]:
        return _cache["results"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=CHECK_CONCURRENCY) as pool:
        futures = {pool.submit(check_provider, name, url, user_agents): name for name, url in key[: -len(user_agents)] if url}
        results = {}
        for fut in concurrent.futures.as_completed(futures):
            res = fut.result()
            results[res.name] = res
    _cache.update(key=key, expires_at=now + 120.0, results=results)
    return results


def _fmt_date(ts: int | None) -> str:
    if ts is None:
        return ""
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def build_traffic_comment(results: dict[str, ProviderCheckResult]) -> str:
    """生成配置头部的流量信息注释块（人类可读：每个订阅 + 合计的已用/总/剩余）。

    机器兜底数据走 build_snapshot（traffic.json），不再嵌进注释。
    """
    lines = [
        "# ============================================",
        f"# 订阅流量信息（生成时间: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}）",
        "# ============================================",
    ]
    total_used = 0
    total_quota = 0
    for name in sorted(results):
        r = results[name]
        if not r.ok:
            lines.append(f"# {name}: 不可用（{r.reason}）")
            continue
        if r.upload is None and r.download is None and r.total is None:
            lines.append(f"# {name}: 无流量信息（{r.node_count} 个节点）")
            continue
        used = (r.upload or 0) + (r.download or 0)
        quota = r.total or 0
        remaining = quota - used if quota else None
        remaining_part = format_bytes(remaining)
        if remaining is not None and remaining < 0:
            # 面板数据偶有已用略超总流量的情况，剩余按 0 显示
            remaining_part = f"0 B（已超用 {format_bytes(-remaining)}）"
        total_used += used
        total_quota += quota
        expire_part = f"，过期 {_fmt_date(r.expire)}" if r.expire else ""
        lines.append(
            f"# {name}: 已用 {format_bytes(used)} / 总 {format_bytes(quota)} / 剩余 {remaining_part}{expire_part}"
        )
    remaining_total = total_quota - total_used if total_quota else None
    remaining_total_part = format_bytes(remaining_total)
    if remaining_total is not None and remaining_total < 0:
        remaining_total_part = f"0 B（已超用 {format_bytes(-remaining_total)}）"
    lines.append(
        f"# 合计: 已用 {format_bytes(total_used)} / 总 {format_bytes(total_quota)} / 剩余 {remaining_total_part}"
    )
    lines.append("# ============================================")
    return "\n".join(lines)


def build_snapshot(results: dict[str, ProviderCheckResult]) -> str:
    """检查结果 → traffic.json 内容（各订阅流量 + 合并汇总；worker 兜底数据）。"""
    traffic: dict[str, dict] = {}
    for r in results.values():
        if r.ok and (r.upload is not None or r.download is not None or r.total is not None):
            traffic[r.url] = {
                "upload": r.upload or 0,
                "download": r.download or 0,
                "total": r.total or 0,
                "expire": r.expire or 0,
            }
    # 合并后的汇总（expire=0 视为无，求和取最早）
    summary = aggregate_traffic(
        [{k: v for k, v in t.items() if not (k == "expire" and v == 0)} for t in traffic.values()]
    )
    used = (summary.get("upload") or 0) + (summary.get("download") or 0)
    quota = summary.get("total") or 0
    summary["used"] = used
    if quota:
        summary["remaining"] = quota - used
    return build_traffic_snapshot(traffic, summary)
