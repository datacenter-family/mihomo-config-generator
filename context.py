"""构建渲染上下文：一次 provider/matcher 准备 → 各平台覆盖 → 模板上下文。

覆盖链：模板默认值 < 平台数据（platform.yaml 段逐键深合并进 clash-config）。
"""

import copy
import sys

from aggregator import strip_emoji_deep
from dynamic_groups import compile_dynamic_groups
from loader import LoadError, deep_merge, load_data, load_settings, load_yaml, project_root
from provider_check import (
    ProviderCheckResult,
    build_snapshot,
    build_traffic_comment,
    check_providers,
)


def probe_provider_results(settings: dict, providers: dict) -> dict[str, ProviderCheckResult]:
    """整次 generate 共用的一次 provider 探测，并统一输出状态。"""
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
    return results


def prepare_runtime(
    settings: dict,
    dynamic: dict,
    check_provider_urls: bool,
    provider_results: dict[str, ProviderCheckResult] | None = None,
) -> dict:
    """整次 generate 只执行一次：过滤 provider、提取节点、编译动态组树。"""
    prepared = copy.deepcopy(dynamic)
    providers = prepared.get("proxy-providers", {})
    node_names: list[str] = []
    discovery_complete = False
    if check_provider_urls:
        results = provider_results
        if results is None:
            results = probe_provider_results(settings, providers)
        for name, res in results.items():
            if not res.ok and not res.reason.startswith("网络异常"):
                providers.pop(name, None)
            if res.ok:
                node_names.extend(res.node_names)
        # 任一保留 provider 发生网络异常时，当前节点清单只是部分结果，不能据此
        # 删除分类。此时 AUTO 显式 use 全部保留 provider，等待下次成功探测。
        discovery_complete = all(
            name in results and results[name].ok for name in providers
        )
        traffic_comment = build_traffic_comment(results)
        traffic_snapshot = build_snapshot(results)
    else:
        traffic_comment = "# 未执行 provider 检查（--skip-provider-check）"
        traffic_snapshot = ""

    matchers = {}
    for matcher_name, matcher_path in (settings.get("matchers") or {}).items():
        matcher_doc = load_yaml(project_root() / matcher_path)
        catalog = matcher_doc.get(matcher_name)
        if not isinstance(catalog, dict):
            raise LoadError(f"matcher 文件 {matcher_path} 缺少根节点 {matcher_name!r}")
        matchers[matcher_name] = catalog
    prepared["proxy-groups"] = compile_dynamic_groups(
        prepared.get("proxy-groups", []),
        matchers,
        node_names,
        discovery_complete=discovery_complete,
        fallback_providers=list(providers),
    )
    return {
        "dynamic": prepared,
        "traffic_comment": traffic_comment,
        "traffic_snapshot": traffic_snapshot,
    }


def build_context(
    platform: str,
    check_provider_urls: bool = True,
    provider_results: dict[str, ProviderCheckResult] | None = None,
    prepared_runtime: dict | None = None,
) -> dict:
    """加载数据并按平台组装渲染上下文。"""
    settings = load_settings()
    platforms, loaded_dynamic = load_data(settings)

    if platform not in platforms:
        raise LoadError(f"未知平台: {platform}（platform.yaml 声明: {sorted(platforms)}）")

    # 平台覆盖：列表形式逐项深合并（一个平台 = 一组覆盖段）
    clash_config: dict = {}
    override = platforms[platform]
    items = override if isinstance(override, list) else [override]
    for item in items:
        if isinstance(item, dict):
            clash_config = deep_merge(clash_config, item)

    # local 是平台专属的输出增量：本机代理节点、策略组和前置规则。
    # 典型用途是只存在于某个平台的本地 SOCKS/VPN，不能泄漏到其他平台配置。
    local = clash_config.pop("local", {}) or {}
    if not isinstance(local, dict):
        raise LoadError(f"平台 {platform} 的 local 必须为映射")
    for section in ("proxies", "proxy-groups", "rules"):
        value = local.get(section, [])
        if not isinstance(value, list):
            raise LoadError(f"平台 {platform} 的 local.{section} 必须为列表")

    runtime = prepared_runtime
    if runtime is None:
        runtime = prepare_runtime(
            settings, loaded_dynamic, check_provider_urls, provider_results
        )
    dynamic = copy.deepcopy(runtime["dynamic"])
    providers = dynamic.get("proxy-providers", {})

    clash_config["proxies"] = [
        *(clash_config.get("proxies") or []),
        *(copy.deepcopy(local.get("proxies") or [])),
    ]
    dynamic["proxy-groups"] = [
        *(dynamic.get("proxy-groups") or []),
        *(copy.deepcopy(local.get("proxy-groups") or [])),
    ]
    dynamic["rules"] = [
        *(copy.deepcopy(local.get("rules") or [])),
        *(dynamic.get("rules") or []),
    ]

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
        "traffic_comment": runtime["traffic_comment"],
        "traffic_snapshot": runtime["traffic_snapshot"],
    }
