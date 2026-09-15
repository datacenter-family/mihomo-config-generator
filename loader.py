"""配置加载：settings + 数据文件（纯 YAML）+ Jinja2 环境（唯一模板渲染）。

数据与代码分离：settings.data 声明数据位置与合并语义（list 拼接 / map 合并 / 其余覆盖）；
唯一模板 clash_config.yaml.j2 渲染输出；覆盖链：模板默认值 < 平台数据（逐键深合并）。
"""

from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined


def project_root() -> Path:
    """loader.py 位于项目根。"""
    return Path(__file__).resolve().parent


# settings.yaml 入口（CLI --config 可覆盖）
SETTINGS_PATH: Path = project_root() / "config" / "settings.yaml"


class LoadError(Exception):
    """配置加载/结构错误。"""


def set_settings_path(path: Path) -> None:
    global SETTINGS_PATH
    SETTINGS_PATH = path


def load_yaml(path: Path) -> dict:
    if not path.is_file():
        raise LoadError(f"配置文件不存在: {path}")
    try:
        doc = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise LoadError(f"YAML 解析失败 {path}: {e}") from e
    if doc is None:
        return {}
    if not isinstance(doc, dict):
        raise LoadError(f"配置根必须是 mapping: {path}")
    return doc


def load_settings() -> dict:
    return load_yaml(SETTINGS_PATH)


def deep_merge(base: dict, override: dict) -> dict:
    """逐键深合并：标量替换、嵌套 dict 递归合并、列表整体替换。

    覆盖链：模板默认值 < 全局数据 < 平台数据（platform.yaml 段）。
    """
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_data(settings: dict) -> tuple[dict, dict]:
    """加载 settings.data 声明的全部数据文件 → (平台数据, 动态段数据)。

    - 平台数据：除合并键外的顶层键（platform.yaml 的平台段）
    - 动态段数据：按 settings.data_merge 的语义合并（proxy-groups/rules 拼接、
      rule-providers/proxy-providers 合并），供模板循环渲染
    """
    merge_spec = settings.get("data_merge") or {}
    list_keys = set(merge_spec.get("list") or [])
    map_keys = set(merge_spec.get("map") or [])

    merged: dict = {}
    for entry in settings.get("data") or []:
        path = project_root() / entry
        docs = []
        if path.is_dir():
            docs = [load_yaml(f) for f in sorted(path.glob("*.yaml"))]
        else:
            docs = [load_yaml(path)]
        for doc in docs:
            for key, value in doc.items():
                if key in list_keys:
                    merged.setdefault(key, [])
                    merged[key].extend(value if isinstance(value, list) else [value])
                elif key in map_keys:
                    merged.setdefault(key, {})
                    merged[key].update(value if isinstance(value, dict) else {})
                else:
                    merged[key] = value

    dynamic_keys = list_keys | map_keys
    platforms = {k: v for k, v in merged.items() if k not in dynamic_keys}
    dynamic = {k: merged.get(k, [] if k in list_keys else {}) for k in dynamic_keys}
    return platforms, dynamic


# ---- Jinja2 环境与过滤器 ----

def _yaml_inline(v) -> str:
    """值 → YAML 单行标量（字符串一律单引号，安全第一）。"""
    if v is None:
        return '""'
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        if v == "":
            return '""'
        return "'" + v.replace("'", "''") + "'"
    return yaml.safe_dump(v, allow_unicode=True, default_flow_style=True, width=10**9).strip()


def _yaml_block(v) -> str:
    """dict/list → 多行 YAML 文本（配合模板里的 indent 注入）。"""
    if v in (None, "", {}, []):
        return ""
    return yaml.safe_dump(v, allow_unicode=True, sort_keys=False, default_flow_style=False, width=1000)


def template_env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(project_root())),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["yaml_inline"] = _yaml_inline
    env.filters["yaml_block"] = _yaml_block
    return env
