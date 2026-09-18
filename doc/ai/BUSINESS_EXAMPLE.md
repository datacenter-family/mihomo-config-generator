# 业务数据文件规范（动态 matcher 组树）

> 2026-09-16 更新。以 `config/data/proxy_group/01-ai.yaml` 为模板；业务数据是纯 YAML，生成器在模板渲染前展开动态代理组。

## 目录与职责

```text
config/
├── settings.yaml
├── matcher/
│   ├── qualities.yaml       # high / standard / low，允许多重命中
│   └── regions.yaml         # 地区 regexp，按 order 排序
└── data/
    ├── platform.yaml
    ├── proxy_provider.yaml
    └── proxy_group/
        ├── 00-base.yaml     # 基础设施组，不使用业务模板
        ├── 01-ai.yaml       # 业务模板
        ├── 10-stream.yaml
        └── ...
```

`settings.yaml` 注册 matcher 文件：

```yaml
matchers:
  qualities: config/matcher/qualities.yaml
  regions: config/matcher/regions.yaml
```

matcher 文件的根键必须与 settings 中的名称一致。业务文件只引用 matcher 名称，不复制全局正则。

## 标准业务组结构

```yaml
proxy-groups:
  - name: "🤖 AI · 人工智能"
    type: select
    proxies:
      - "· AI · AUTO · 自动 🔄"
      - "· AI · MANUAL · 手动 ✋"
    include-all: false
    include-all-providers: false
    include-all-proxies: false

  - name: "· AI · AUTO · 自动 🔄"
    type: fallback
    hidden: true
    interval: 5
    proxies: []
    include-all: false
    include-all-providers: false
    include-all-proxies: false
    x-dynamic-proxies:
      flatten: true  # 显式开启；默认开启。设为 false 保留质量 fallback 中间层
      dimensions:
        - matcher: qualities
          as: quality
          include: [high, standard, low]
          name-template: "· AI · {quality_abbr} · {quality_name}线路"
          generated-group:
            type: fallback
            hidden: true
            include-all: false
            include-all-providers: false
            include-all-proxies: false

        - matcher: regions
          as: region
          name-template: "· AI · {quality_abbr} · {region_abbr} · {region_name}"
          generated-group:
            type: url-test
            hidden: true

  - name: "· AI · MANUAL · 手动 ✋"
    type: select
```

默认编译后层级：

```text
业务主组 select
├── AUTO fallback
│   ├── HI · 地区 url-test
│   ├── STD · 地区 url-test
│   └── LOW · 地区 url-test
└── MANUAL select（模板默认包含全部节点）
```

设置 `flatten: false` 时，AUTO 引用 HI/STD/LOW fallback，各质量组再引用对应地区 url-test。默认扁平模式只输出叶组，质量维度的 `generated-group` 不参与最终配置。

固定行为：

- 质量先于地区分类；同一节点可命中多个质量桶，`order` 决定组输出顺序。
- 同一节点也可命中多个地区；无法识别地区时不进入 AUTO 地区组，仍可在 MANUAL 中选择。
- LOW 是质量兜底桶，只接收未命中其他质量分类的节点；默认桶上的 `regexp` 不参与分类。
- 地区 matcher 无需默认桶；业务可用 `include` 限制 AUTO 允许的分类，例如 VOICE 仅选 US/CA。
- 只生成实际存在节点的质量和地区组合，空组合不输出。
- `generated-group` 只写需要覆盖的字段，其余字段由唯一 Jinja2 模板提供默认值。
- `x-dynamic-proxies` 和内部辅助字段只在生成期使用，不进入最终 Mihomo 配置。
- 最终叶组使用 matcher 编译出的 `filter` / `exclude-filter`，并保留 Mihomo/RE2 兼容性。
- 非默认叶组不排除同维度的其他命中；默认叶组排除全部非默认分类，保持兜底语义。

## 业务级 filter-append

STREAM 和 TIKTOK 可以把业务标签追加到某个质量桶：

```yaml
- matcher: qualities
  as: quality
  include: [high, standard, low]
  overrides:
    high:
      filter-append: '(?i)(Netflix|Disney|YouTube|解锁)'
```

`filter-append` 与目标分类原有 `regexp` 使用 **OR** 合并：

```text
有效 HI = qualities.high.regexp OR filter-append
```

因此：

| 业务标签 | 全局高质量标签 | 分类 |
|---|---|---|
| 命中 | 命中 | HI |
| 命中 | 未命中 | HI |
| 未命中 | 命中 | HI |
| 未命中 | 未命中 | 继续匹配 STD，最终可能进入 LOW |

有效 HI 同时用于生成期分类、HI 叶组的 `filter`，以及默认 LOW 桶的排除条件。STD 是非默认桶，与 HI 可以重叠。`filter-append` 只影响当前业务的临时 matcher 副本，不修改全局 `qualities.yaml`，也不影响其他业务。

## rule-provider 与 rules

动态代理组只改变 `proxy-groups` 的生成方式。每个业务仍在同一文件内维护 `rule-providers` 和 `rules`：

```yaml
rule-providers:
  ai_domain:
    type: http
    behavior: domain
    url: https://example/rules/ai_domain.yaml
    path: ./rules/ai_domain.yaml
    interval: 86400
    proxy: GLOBAL

rules:
  - 'RULE-SET,ai_domain,🤖 AI · 人工智能'
```

规则目标直接写业务主组名称。修改主组名称时必须同步修改该业务的规则目标。

## 当前业务范围

AI、STREAM、DRIVE、DEV、SEARCH、VOICE、FINANCE、TIKTOK、TOR、GENERAL 已统一使用动态模板。`00-base.yaml` 是基础设施组，不参与动态业务组展开。STREAM 与 TIKTOK 在 HI 桶配置了各自的 `filter-append`。

## 验证要求

修改 matcher、动态编译器或业务组后至少执行：

```bash
.venv/bin/python main.py generate --skip-provider-check -o /tmp/mihomo-check
git diff --check
```

还应使用合成节点检查 OR 真值表：仅业务标签、仅高质量标签、两者都有均进入 HI；BGP 等标准标签进入 STD；均未命中进入 LOW。需要验证实际地区发现时，再运行真实 provider 检查生成。
