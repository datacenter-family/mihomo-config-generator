"""构建渲染上下文：数据加载 → 平台深合并 → provider 检查 → 模板上下文。

覆盖链：模板默认值 < 平台数据（platform.yaml 段逐键深合并进 clash-config）。
"""

import sys

from aggregator import strip_emoji_deep
from loader import LoadError, deep_merge, load_data, load_settings
from provider_check import build_snapshot, build_traffic_comment, check_providers


def build_context(platform: str, check_provider_urls: bool = True) -> dict:
    """加载数据并按平台组装渲染上下文。"""
    settings = load_settings()
    platforms, dynamic = load_data(settings)

    if platform not in platforms:
        raise LoadError(f"未知平台: {platform}（platform.yaml 声明: {sorted(platforms)}）")

    # 平台覆盖：列表形式逐项深合并（一个平台 = 一组覆盖段）
    clash_config: dict = {}
    override = platforms[platform]
    items = override if isinstance(override, list) else [override]
    for item in items:
        if isinstance(item, dict):
            clash_config = deep_merge(clash_config, item)

    # provider 可用性检查（保留：过期/不可用排除 + 流量注释 + 快照）
    providers = dynamic.get("proxy-providers", {})
    traffic_comment = ""
    traffic_snapshot = ""
    if check_provider_urls:
        user_agents = settings.get("user_agents")
        if not user_agents:
            raise LoadError("settings.yaml 缺少 user_agents（订阅检查 UA 列表）")
        results = check_providers(providers, user_agents)
        for name, res in results.items():
            if res.ok:
                print(f"  ✓ provider {name}: {res.node_count} 个节点", file=sys.stderr)
            elif res.reason.startswith("网络异常"):
                print(f"  ! provider {name}: {res.reason}（保留并继续）", file=sys.stderr)
            else:
                print(f"  ✗ provider {name}: {res.reason}（已从最终配置排除）", file=sys.stderr)
                providers.pop(name, None)
        traffic_comment = build_traffic_comment(results)
        traffic_snapshot = build_snapshot(results)
    else:
        traffic_comment = "# 未执行 provider 检查（--skip-provider-check）"

    # strip_emoji：平台段可写 strip_emoji: true（代码通用机制）
    if clash_config.get("strip_emoji"):
        for key in ("proxy-groups", "rules"):
            if key in dynamic:
                dynamic[key] = strip_emoji_deep(dynamic[key])

    render_settings = {
        "clash-config": clash_config,
        "proxy-providers": providers,
        "proxy-groups": dynamic.get("proxy-groups", []),
        "rule-providers": dynamic.get("rule-providers", {}),
        "sub-rules": dynamic.get("sub-rules", {}),
        "rules": dynamic.get("rules", []),
    }

    return {
        "settings": render_settings,
        "traffic_comment": traffic_comment,
        "traffic_snapshot": traffic_snapshot,
    }
