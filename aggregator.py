"""业务数据 → Clash 段聚合 + 校验。

聚合语义：
- proxy-groups: Σ 业务 groups，按业务顺序（目录名数字前缀）升序；组名重复 → 报错
- rule-providers: Σ 业务 rule-providers，key 重复 → 报错
- rules: Σ 业务 rules 按业务顺序拼接（Clash 首匹配，顺序即优先级）

${key} 引用与 RULE-SET 自动补全已在 loader 阶段完成，这里只做跨业务合并。
"""

import unicodedata

from loader import LoadError

# Mihomo 规则 POLICY 允许的内置特殊目标（协议常量，非配置；policy 由规则自行书写）
SPECIAL_RULE_TARGETS = {
    "DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE",
    "GLOBAL", "DNS", "RESOLVE", "REJECT-IMG", "REJECT-VIDEO",
}


def strip_emoji(value: str) -> str:
    """去掉 emoji/变体选择符并压缩空白（旧 Go --no-emoji 的等价实现）。"""
    chars = [c for c in value if not (unicodedata.category(c) in ("So", "Sk") or c == "\ufe0f")]
    return " ".join("".join(chars).replace(", ", ",").split())


def strip_emoji_deep(obj):
    if isinstance(obj, str):
        return strip_emoji(obj)
    if isinstance(obj, list):
        return [strip_emoji_deep(v) for v in obj]
    if isinstance(obj, dict):
        return {k: strip_emoji_deep(v) for k, v in obj.items()}
    return obj


def aggregate(businesses: list[dict], settings: dict) -> dict:
    """聚合全部业务 → {proxy_groups, rule_providers, rules}。"""
    groups: list[dict] = []
    group_names: set[str] = set()
    rule_providers: dict = {}
    rules: list[str] = []

    strip = bool((settings.get("platform") or {}).get("strip_emoji"))

    for biz in businesses:
        where = f"业务 {biz['id']}"
        biz_groups = biz["groups"]
        if strip:
            biz_groups = strip_emoji_deep(biz_groups)
        for g in biz_groups:
            name = g["name"]
            if name in group_names:
                raise LoadError(f"代理组名重复: {name}")
            group_names.add(name)
            groups.append(g)

        for key, value in (biz.get("rule-providers") or {}).items():
            if key in rule_providers:
                raise LoadError(f"rule-providers key 重复: {key}（{where} 与已有业务冲突）")
            rule_providers[key] = value

        for rule in biz.get("rules") or []:
            if strip:
                rule = strip_emoji(rule)
            rules.append(rule)

    return {"proxy_groups": groups, "rule_providers": rule_providers, "rules": rules}


def validate_output(doc: dict, where: str) -> list[str]:
    """对已渲染输出的结构校验，返回错误列表（空 = 通过）。"""
    errors: list[str] = []

    groups = doc.get("proxy-groups") or []
    names = [g.get("name") for g in groups if isinstance(g, dict)]
    if len(names) != len(set(names)):
        errors.append(f"{where}: proxy-groups 存在重复组名")

    providers = doc.get("rule-providers") or {}
    sub_rules = doc.get("sub-rules") or {}
    group_name_set = set(names)
    proxy_name_set = {
        proxy.get("name") for proxy in (doc.get("proxies") or [])
        if isinstance(proxy, dict) and proxy.get("name")
    }
    rules_to_validate = [("rules", rule) for rule in (doc.get("rules") or [])]
    for sub_rule_name, sub_rule_items in sub_rules.items():
        rules_to_validate.extend(
            (f"sub-rules.{sub_rule_name}", rule) for rule in (sub_rule_items or [])
        )

    for rule_section, rule in rules_to_validate:
        if not isinstance(rule, str):
            errors.append(f"{where}: {rule_section} 规则项不是字符串: {rule!r}")
            continue
        parts = [p.strip() for p in rule.split(",")]
        rule_type = parts[0]
        if rule_type == "SUB-RULE":
            sub_rule_name = parts[-1]
            if sub_rule_name not in sub_rules:
                errors.append(f"{where}: 规则引用了不存在的 sub-rule: {sub_rule_name}")
            continue
        if rule_type == "RULE-SET":
            if len(parts) < 3:
                errors.append(f"{where}: RULE-SET 规则参数不足: {rule}")
                continue
            if parts[1] not in providers:
                errors.append(f"{where}: 规则引用了不存在的 rule-provider: {parts[1]}")
            target = parts[2]
        else:
            # IP-CIDR/IP-CIDR6 等规则允许在策略目标后追加 no-resolve。
            target = parts[-2] if parts[-1].lower() == "no-resolve" else parts[-1]
        if target not in group_name_set and target not in SPECIAL_RULE_TARGETS:
            errors.append(f"{where}: 规则目标不存在（无此组名/特殊目标）: {target} <- {rule}")

    # proxy-groups 内的 proxies 引用检查
    for g in groups:
        if not isinstance(g, dict):
            continue
        has_sources = bool(g.get("proxies") or g.get("use")) or any(
            g.get(key, False)
            for key in ("include-all", "include-all-providers", "include-all-proxies")
        )
        if not has_sources:
            errors.append(
                f"{where}: 组 {g.get('name')!r} 缺少可用的 proxies/use/include-all 来源"
            )
        for ref in g.get("proxies") or []:
            if (
                ref not in group_name_set
                and ref not in proxy_name_set
                and ref not in SPECIAL_RULE_TARGETS
            ):
                errors.append(f"{where}: 组 {g.get('name')!r} 引用了不存在的组/节点: {ref}")

    return errors
