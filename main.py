"""mihomo-gen CLI：python main.py <command> [args]。

数据驱动生成：settings.data 声明数据位置；platform.yaml 声明平台列表与覆盖；
唯一模板 clash_config.yaml.j2 渲染最终输出。
"""

import argparse
import os
import sys
import tempfile
from pathlib import Path

import yaml

from aggregator import validate_output
from context import build_context, prepare_runtime, probe_provider_results
from loader import LoadError, load_data, load_settings, project_root, set_settings_path, template_env
from yaml_anchors import compact_group_regexes

__version__ = "0.2.0"


def _generate_one(
    output_dir: Path,
    platform: str,
    settings: dict,
    check_provider_urls: bool = True,
    provider_results: dict | None = None,
    prepared_runtime: dict | None = None,
) -> Path:
    context = build_context(
        platform, check_provider_urls, provider_results, prepared_runtime
    )
    env = template_env()
    template = env.get_template(settings["template"])
    rendered = template.render(settings=context["settings"])

    # 默认文件保留原文；锚点版仅改变 YAML 表示法。
    original = context["traffic_comment"] + "\n" + rendered
    compacted = compact_group_regexes(original)
    try:
        original_doc = yaml.safe_load(original)
        compacted_doc = yaml.safe_load(compacted)
        if original_doc != compacted_doc:
            raise LoadError(f"{platform}: 正则锚点优化改变了 YAML 内容")
    except yaml.YAMLError as exc:
        raise LoadError(f"{platform}: 输出 YAML 解析失败: {exc}") from exc
    errors = validate_output(original_doc, f"{platform}.yaml") if original_doc is not None else ["输出为空"]
    if errors:
        raise LoadError(f"{platform}: 输出校验失败: {'; '.join(errors)}")

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{platform}.yaml"
    anchor_path = output_dir / f"{platform}.anchor.yaml"
    for path, content in ((out_path, original), (anchor_path, compacted)):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output_dir, prefix=f".{path.stem}.", suffix=".tmp", delete=False) as temp:
            temp.write(content)
            temp_path = Path(temp.name)
        try:
            os.replace(temp_path, path)
        finally:
            temp_path.unlink(missing_ok=True)
    # 流量快照写入 traffic.json（随静态资源部署，worker 兜底数据）
    if context.get("traffic_snapshot"):
        (output_dir / "traffic.json").write_text(context["traffic_snapshot"])

    print(f"  {platform}: OK -> {out_path} + {anchor_path}")
    return out_path


def _validate_file(path: Path) -> list[str]:
    try:
        doc = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        return [f"输出 YAML 解析失败: {e}"]
    if doc is None:
        return ["输出为空"]
    return validate_output(doc, path.name)


def cmd_generate(args) -> int:
    settings = load_settings()
    platforms, dynamic = load_data(settings)
    output_dir = Path(args.output) if args.output else project_root() / settings.get("output", "output")
    print(f"生成 -> {output_dir}/")

    if args.platforms:
        names = [p.strip() for p in args.platforms.split(",") if p.strip()]
        missing = [p for p in names if p not in platforms]
        if missing:
            print(f"error: 平台不存在: {missing}（platform.yaml 声明: {sorted(platforms)}）", file=sys.stderr)
            return 1
    else:
        names = list(platforms.keys())

    check_provider_urls = not args.skip_provider_check
    provider_results = None
    if check_provider_urls:
        provider_results = probe_provider_results(
            settings, dynamic.get("proxy-providers", {})
        )
    runtime = prepare_runtime(
        settings, dynamic, check_provider_urls, provider_results
    )

    for p in names:
        _generate_one(
            output_dir,
            p,
            settings,
            check_provider_urls=check_provider_urls,
            provider_results=provider_results,
            prepared_runtime=runtime,
        )
    return 0


def cmd_validate(args) -> int:
    settings = load_settings()
    output_dir = project_root() / settings.get("output", "output")
    paths = sorted(output_dir.glob("*.yaml"))
    if not paths:
        print("没有找到输出文件", file=sys.stderr)
        return 1
    failed = False
    for path in paths:
        if not path.is_file():
            print(f"{path}: 不存在", file=sys.stderr)
            failed = True
            continue
        errors = _validate_file(path)
        if errors:
            failed = True
            print(f"{path.name}: {len(errors)} 个问题", file=sys.stderr)
            for e in errors:
                print(f"  - {e}", file=sys.stderr)
        else:
            print(f"{path.name}: OK")
    return 1 if failed else 0


def cmd_list(args) -> int:
    settings = load_settings()
    platforms, dynamic = load_data(settings)
    print("平台:", ", ".join(sorted(platforms)))
    groups = dynamic.get("proxy-groups", [])
    print(f"业务组: {len(groups)} 个")
    print(f"rule-providers: {len(dynamic.get('rule-providers', {}))} 个 | rules: {len(dynamic.get('rules', []))} 条")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="mihomo-gen", description=f"Mihomo Config Generator v{__version__}")
    parser.add_argument("--config", default="config/settings.yaml", help="配置文件（默认 config/settings.yaml）")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成最终配置（默认全部平台，无平台文件则单一输出）")
    gen.add_argument("--platforms", "-p", default=None, help="指定平台集合，逗号分隔（如 windows,macos）")
    gen.add_argument("--output", "-o", default=None, help="输出目录（默认 settings.output）")
    gen.add_argument("--skip-provider-check", action="store_true", help="跳过 provider 可用性检查（离线生成用）")
    gen.set_defaults(func=cmd_generate)

    val = sub.add_parser("validate", help="校验已生成的输出文件")
    val.set_defaults(func=cmd_validate)

    lst = sub.add_parser("list", help="列出平台与业务概况")
    lst.set_defaults(func=cmd_list)

    args = parser.parse_args()
    set_settings_path(Path(args.config))
    try:
        return args.func(args)
    except LoadError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
