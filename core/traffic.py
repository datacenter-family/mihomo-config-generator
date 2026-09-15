"""探测与聚合层：generator 与 worker 共用。

- probe_sync / probe_async：逐 UA 探测订阅源（fetch 注入解决同步/异步差异）
- collect_from_probes：实时优先 + 快照兜底 → aggregate_traffic
- build_traffic_snapshot / parse_traffic_snapshot：traffic.json 快照（action 注入 worker 的兜底数据）
"""

import asyncio
import json
import time
import urllib.request
from dataclasses import dataclass, field

from .subscription import aggregate_traffic, parse_userinfo


@dataclass
class ProbeAttempt:
    ua: str
    result: str  # ok / no-userinfo / timeout / error
    status: int | None = None


@dataclass
class ProbeResult:
    url: str
    ok: bool
    info: dict | None = None
    attempts: list = field(default_factory=list)
    fallback: bool = False
    body: str | None = None  # 最后一次成功响应体（generator 数节点用）
    status: int | None = None  # 最后一次成功响应状态码


def probe_sync(url: str, user_agents: list[str], timeout_s: int) -> ProbeResult:
    """同步探测（urllib，generator 用）。

    逐 UA 尝试：拿到流量头即停；无头时保留最后一次成功响应（body/status 供数节点用）。
    """
    attempts: list[ProbeAttempt] = []
    last_body = None
    last_status = None
    for ua in user_agents:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                info = parse_userinfo(resp.headers)
                last_body, last_status = body, resp.status
                attempts.append(
                    ProbeAttempt(ua=ua, result="ok" if info else "no-userinfo", status=resp.status)
                )
                if info:
                    return ProbeResult(
                        url=url, ok=True, info=info, attempts=attempts, body=body, status=resp.status
                    )
        except Exception as e:
            attempts.append(ProbeAttempt(ua=ua, result=f"error: {e}"))
    return ProbeResult(
        url=url, ok=False, attempts=attempts, body=last_body, status=last_status
    )


async def probe_async(fetch_fn, url: str, user_agents: list[str], timeout_s: int) -> ProbeResult:
    """异步探测（worker 用；fetch_fn(url, ua) -> (status, headers)，超时抛 TimeoutError）。"""
    attempts: list[ProbeAttempt] = []
    for ua in user_agents:
        try:
            status, headers = await asyncio.wait_for(fetch_fn(url, ua), timeout_s)
            info = parse_userinfo(headers)
            attempts.append(
                ProbeAttempt(ua=ua, result="ok" if info else "no-userinfo", status=status)
            )
            if info:
                return ProbeResult(url=url, ok=True, info=info, attempts=attempts, status=status)
        except TimeoutError:
            attempts.append(ProbeAttempt(ua=ua, result="timeout"))
        except Exception as e:
            attempts.append(ProbeAttempt(ua=ua, result=f"error: {e}"))
    return ProbeResult(url=url, ok=False, attempts=attempts)


def collect_from_probes(results: list[ProbeResult], fallback_map: dict | None = None) -> dict:
    """实时优先 + 快照兜底 → 跨订阅聚合 {upload, download, total[, expire]}。

    实时探测失败的订阅用 fallback_map[url]（生成时写入的快照）兜底，
    并把 ProbeResult 标记 ok/fallback 供调用方展示来源。
    """
    fallback_map = fallback_map or {}
    infos: list[dict] = []
    for r in results:
        if r.ok and r.info:
            infos.append(r.info)
        elif r.url in fallback_map:
            fb = dict(fallback_map[r.url])
            if fb.get("expire") == 0:
                fb.pop("expire", None)
            r.fallback = True
            r.ok = True
            r.info = fb
            infos.append(fb)
    return aggregate_traffic(infos) if infos else {}


def build_traffic_snapshot(traffic_by_url: dict[str, dict], summary: dict | None = None) -> str:
    """流量数据 → traffic.json 内容（generator 生成时写入，随静态资源部署）。

    traffic_by_url: 各订阅流量；summary: 合并后的汇总（upload/download/total/expire/used/remaining）。
    """
    doc: dict = {"generated_at": int(time.time()), "traffic": traffic_by_url}
    if summary:
        doc["summary"] = summary
    return json.dumps(doc, ensure_ascii=False, indent=2)


def parse_traffic_snapshot(text: str) -> dict:
    """traffic.json → {"traffic": {url: {...}}, "summary": {...}}；解析失败返回空。"""
    try:
        doc = json.loads(text)
        if not isinstance(doc, dict):
            return {}
        traffic = doc.get("traffic")
        summary = doc.get("summary")
        out: dict = {"traffic": {}, "summary": {}}
        if isinstance(traffic, dict):
            out["traffic"] = {str(k): v for k, v in traffic.items() if isinstance(v, dict)}
        if isinstance(summary, dict):
            out["summary"] = summary
        return out
    except Exception:
        return {"traffic": {}, "summary": {}}
