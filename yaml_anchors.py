"""单遍扫描最终 YAML，为代理组长正则自动设置和复用锚点。"""

import re


_GROUP_FIELD = re.compile(r"^(    (?:filter|exclude-filter): )(.+)$")
_TOP_LEVEL_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9-]*:")
_ANCHOR_NAME = re.compile(r"&mihomo_regex_(\d+)\b")
_MIN_SCALAR_LENGTH = 80


def compact_group_regexes(content: str) -> str:
    """首次遇到长标量即设锚点，再次遇到相同文本则引用。"""
    used_ids = {int(match.group(1)) for match in _ANCHOR_NAME.finditer(content)}
    names: dict[str, str] = {}
    next_id = 1
    result: list[str] = []
    in_groups = False
    for line in content.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        if body == "proxy-groups:":
            in_groups = True
            result.append(line)
            continue
        if in_groups and _TOP_LEVEL_KEY.match(body):
            in_groups = False
        if not in_groups:
            result.append(line)
            continue
        matched = _GROUP_FIELD.fullmatch(body)
        if not matched:
            result.append(line)
            continue
        prefix, value = matched.groups()
        if len(value) < _MIN_SCALAR_LENGTH or value.lstrip().startswith(("&", "*")):
            result.append(line)
            continue
        ending = line[len(body):]
        name = names.get(value)
        if name is None:
            while next_id in used_ids:
                next_id += 1
            name = f"mihomo_regex_{next_id}"
            names[value] = name
            used_ids.add(next_id)
            next_id += 1
            result.append(f"{prefix}&{name} {value}{ending}")
        else:
            result.append(f"{prefix}*{name}{ending}")
    return "".join(result)
