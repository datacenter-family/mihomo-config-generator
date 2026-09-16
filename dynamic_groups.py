"""生成期动态代理组：匹配全部分类，按业务声明的维度生成组树。"""

import copy
import itertools
import re

from loader import LoadError


def _regex_body(pattern: str) -> str:
    return pattern[4:] if pattern.startswith("(?i)") else pattern


def _matches(pattern: str, name: str) -> bool:
    if not pattern:
        return True
    try:
        return re.search(pattern, name) is not None
    except re.error as exc:
        raise LoadError(f"matcher 正则无效 {pattern!r}: {exc}") from exc


def _ordered_values(catalog: dict) -> list[tuple[str, dict]]:
    return sorted(
        ((key, value or {}) for key, value in catalog.items()),
        key=lambda item: (item[1].get("order", 10**9), item[0]),
    )


def _classify(catalog: dict, name: str) -> list[str]:
    """返回所有命中的非默认桶；只有一个都未命中时才使用默认桶。"""
    defaults = []
    matched = []
    for key, value in _ordered_values(catalog):
        if value.get("default"):
            defaults.append(key)
        elif value.get("regexp") and _matches(value["regexp"], name):
            matched.append(key)
    return matched or defaults


def _combine_filters(patterns: list[str]) -> str:
    """将多个正则编译为无先后顺序的 AND；RE2 无 lookahead，使用全排列。"""
    bodies = [_regex_body(pattern) for pattern in patterns if pattern]
    if not bodies:
        return ""
    if len(bodies) == 1:
        return f"(?i)(?:{bodies[0]})"
    if len(bodies) > 4:
        raise LoadError("动态组 AND 条件最多支持四个正则表达式")
    alternatives = []
    seen = set()
    for order in itertools.permutations(bodies):
        expression = ".*".join(f"(?:{body})" for body in order)
        if expression not in seen:
            seen.add(expression)
            alternatives.append(expression)
    return "(?i)(" + "|".join(alternatives) + ")"


def _exclude_for_default(catalog: dict, key: str) -> str:
    """默认桶排除所有非默认桶；显式桶之间允许重叠。"""
    if not catalog[key].get("default"):
        return ""
    patterns = [
        value["regexp"] for value in catalog.values()
        if not value.get("default") and value.get("regexp")
    ]
    if not patterns:
        return ""
    return "(?i)(?:" + "|".join(_regex_body(pattern) for pattern in patterns) + ")"


def _format_context(alias: str, key: str, value: dict) -> dict:
    context = {f"{alias}_key": key}
    for field, field_value in value.items():
        if isinstance(field_value, (str, int, float, bool)):
            context[f"{alias}_{field}"] = field_value
    return context


def _effective_catalog(dimension: dict, matchers: dict[str, dict]) -> dict:
    """复制 matcher，并将业务 filter-append 作为 OR 条件合入。"""
    matcher_name = dimension.get("matcher")
    source = matchers.get(matcher_name)
    if not isinstance(source, dict):
        raise LoadError(f"动态维度引用了不存在的 matcher: {matcher_name}")
    catalog = copy.deepcopy(source)
    for key, override in (dimension.get("overrides") or {}).items():
        if key not in catalog:
            raise LoadError(f"matcher {matcher_name} 不存在可覆盖的分类: {key}")
        override = override or {}
        append = override.get("filter-append") or ""
        if append:
            original = catalog[key].get("regexp") or ""
            parts = [pattern for pattern in (original, append) if pattern]
            catalog[key]["regexp"] = "(?i)(?:" + "|".join(
                _regex_body(pattern) for pattern in parts
            ) + ")"
    return catalog


def compile_dynamic_groups(
    groups: list[dict], matchers: dict[str, dict], node_names: list[str]
) -> list[dict]:
    """编译 x-dynamic-proxies；源数据不变，最终配置不保留扩展字段。"""
    compiled: list[dict] = []
    all_names = {group.get("name") for group in groups}

    for source_group in groups:
        parent = copy.deepcopy(source_group)
        spec = parent.pop("x-dynamic-proxies", None)
        compiled.append(parent)
        if not spec:
            continue

        dimensions = spec.get("dimensions") or []
        if not dimensions:
            raise LoadError(f"代理组 {parent.get('name')!r} 缺少动态 dimensions")
        dimension_catalogs = [
            _effective_catalog(dimension, matchers) for dimension in dimensions
        ]
        for dimension, catalog in zip(dimensions, dimension_catalogs):
            included = dimension.get("include")
            if isinstance(included, list):
                unknown = set(included) - set(catalog)
                if unknown:
                    raise LoadError(
                        f"代理组 {parent.get('name')!r} 的 matcher {dimension['matcher']} "
                        f"包含不存在的分类 {sorted(unknown)}"
                    )

        def build(level: int, candidates: list[str], context: dict, predicates: list[str]) -> list[dict]:
            dimension = dimensions[level]
            matcher_name = dimension.get("matcher")
            alias = dimension.get("as") or matcher_name.rstrip("s")
            catalog = dimension_catalogs[level]
            include = dimension.get("include")
            allowed = set(include) if isinstance(include, list) else None
            generated: list[dict] = []

            # 每个节点只扫描一次 matcher，然后放入所有命中的显式桶。
            buckets: dict[str, list[str]] = {}
            for name in candidates:
                for classified in _classify(catalog, name):
                    buckets.setdefault(classified, []).append(name)

            for key, value in _ordered_values(catalog):
                if allowed is not None and key not in allowed:
                    continue
                matched = buckets.get(key) or []
                if not matched:
                    continue
                local_context = {**context, **_format_context(alias, key, value)}
                try:
                    group_name = dimension["name-template"].format(**local_context)
                except (KeyError, ValueError) as exc:
                    raise LoadError(f"动态组 name-template 无法展开: {exc}") from exc
                if group_name in all_names:
                    raise LoadError(f"动态代理组名称重复: {group_name}")
                all_names.add(group_name)

                prototype = copy.deepcopy(dimension.get("generated-group") or {})
                group = {**prototype, "name": group_name}
                group["x-level"] = level
                own_patterns = [] if value.get("default") else [value.get("regexp") or ""]
                next_predicates = [*predicates, *own_patterns]
                is_leaf = level == len(dimensions) - 1
                if is_leaf:
                    group["filter"] = _combine_filters(next_predicates)
                    exclusions = []
                    for dim_index, dim in enumerate(dimensions[: level + 1]):
                        dim_catalog = dimension_catalogs[dim_index]
                        dim_alias = dim.get("as") or dim["matcher"].rstrip("s")
                        selected_key = local_context.get(f"{dim_alias}_key")
                        exclusion = _exclude_for_default(dim_catalog, selected_key)
                        if exclusion:
                            exclusions.append(_regex_body(exclusion))
                    if exclusions:
                        group["exclude-filter"] = "(?i)(?:" + "|".join(exclusions) + ")"
                    generated.append(group)
                else:
                    children = build(level + 1, matched, local_context, next_predicates)
                    if not children:
                        continue
                    group["proxies"] = [child["name"] for child in children if child.get("x-level") == level + 1]
                    generated.extend([group, *children])
            return generated

        generated = build(0, list(node_names), {}, [])
        flatten = spec.get("flatten", True)
        if not isinstance(flatten, bool):
            raise LoadError(f"代理组 {parent.get('name')!r} 的 flatten 必须为布尔值")
        if flatten:
            emitted = [group for group in generated if group["x-level"] == len(dimensions) - 1]
            references = [group["name"] for group in emitted]
        else:
            emitted = generated
            references = [group["name"] for group in generated if group["x-level"] == 0]
        parent["proxies"] = [*(parent.get("proxies") or []), *references]
        for group in emitted:
            group.pop("x-level", None)
        compiled.extend(emitted)

    return compiled
