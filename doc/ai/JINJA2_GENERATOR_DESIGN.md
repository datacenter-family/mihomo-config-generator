> ⚠️ 本文档为 2026-09-14 初版设计（历史记录）。最终定稿见 [ARCHITECTURE.md](ARCHITECTURE.md)，
> 部署排坑见 [WORKER_PITFALLS.md](WORKER_PITFALLS.md)，业务配置规范见 [BUSINESS_EXAMPLE.md](BUSINESS_EXAMPLE.md)。

# Jinja2 直生成重构设计

> 2026-09-14 提出并实施（见文末决策记录）。
> 目标：把 YAML 节点级合并重构为 Jinja2 模板直接生成最终 Clash 文件，配置按业务拆分、输出按平台拆分。

## 核心思路

现在的问题：合并逻辑极其复杂（yamlmerge.go 的 anchor 展开、`${}` 占位符、concat/merge-map 路径匹配、注释保留），因为它在「YAML 解析 → 节点级合并 → 重新序列化」路径上对抗 YAML 格式。

Jinja2 方案的本质转变：**模板是文本，输出是渲染结果**。

- 旧：100+ 个 YAML 片段 → 节点级合并 → 一个 YAML（注释/Anchor 是最大的坑）
- 新：业务数据（纯 YAML）→ Python 聚合成 dict → Jinja2 模板渲染成最终 Clash 文件

注释保留问题直接消失——**注释写在模板里**，是模板的普通文本；不再需要解析后保注释。数据文件只管数据。

## 技术选型（决策点 1）

| 方案 | 优点 | 缺点 |
|---|---|---|
| **Python 3 + Jinja2 + PyYAML（推荐）** | 真 Jinja2 全特性（继承/blocks/macros/filters）；模板即注释载体；聚合逻辑就是普通 dict 操作 | 仓库里出现第二种语言（旧的 Go API 以后可子进程调用或另写） |
| Go + pongo2 | 保持单语言，沿用现有 Go CLI | pongo2 只是「语法接近」Jinja2，filter 有差异、维护弱；渲染体验打折 |

推荐 **Python**：明确要 Jinja2，且 web 开发已暂停、CLI 优先，正好把生成器独立成 Python CLI（`mihomo-gen`）。旧 Go CLI 过渡期保留并行。

## 目录结构

```
mihomo-config-generator/
├── generator/                      # 新 Python CLI（核心）
│   ├── __main__.py                 # mihomo-gen 入口
│   ├── loader.py                   # 加载 settings/providers/platforms/businesses
│   ├── aggregator.py               # 业务 → Clash 各段的聚合（排序/查重/引用校验）
│   ├── context.py                  # 构建 Jinja2 渲染上下文
│   └── publish.py                  # gist / cloudflare 发布（从旧 CLI 迁移）
├── config/
│   ├── config.default.yaml         # ★ 输出模板本体：Jinja2 在它之上输出最终结果（改动自动生效）
│   ├── settings.yaml               # 全局设置 + 组装规格：template 路径、group_common_config 路径、
│   │                               #   sections 各动态段 ← 来源位置（file / businesses）
│   ├── providers.yaml              # 机场
│   ├── base_groups.yaml            # 基础代理组（所有平台共用）
│   ├── platforms/
│   │   ├── desktop.yaml            # 平台参数：端口、TUN、strip_emoji、exclude_businesses
│   │   ├── mobile.yaml
│   │   └── router.yaml
│   └── proxy/
│       ├── proxy_groups_common.yaml    # ★ proxy group 全局公共配置（含字段文档；字段顺序 = 输出顺序）
│       ├── 00-ai/
│       │   ├── proxy_group.ai.yaml.j2  # 业务代理组模板：引入全局宏展开，{% set %} 定义 filter
│       │   └── rule/*.yaml             # 业务规则文件（纯 YAML，${id} 引用组 id → 解析为组名）
│       ├── 10-stream/
│       └── ...
├── templates/
│   └── macros/groups.j2            # group/leaf 公共宏（业务模板 {% from %} 引入）
│                                   # 平台模板已取消：单模板 + 平台 settings 差异
└── output/                         # 生成产物（不入库）
    ├── desktop.mihomo.yaml
    ├── mobile.mihomo.yaml
    └── router.mihomo.yaml
```

## 业务目录结构（核心变更）

一个业务 = 一个目录 `config/proxy/<NN>-<id>/`。数字前缀 NN 决定全局业务顺序（rules 优先级 + groups 顺序）；目录名后缀 `.disabled` 表示停用；平台过滤由 platforms/*.yaml 的 `exclude_businesses` 控制。以 search 为例：

```jinja2
{# config/proxy/40-search/proxy_group.search.yaml.j2 —— 组模板 #}
{% from "macros/groups.j2" import group, leaf %}

{# 本业务 filter 定义（等价旧 anchor 区） #}
{% set search_high = '(?i)(Google|Bing|...)' %}

{# group/leaf 宏：全局公共配置 + 调用参数局部覆盖，等价旧 <<: *proxy_groups_common #}
{{ group(dict(id="group", name="🔎 [SEARCH]搜索服务", type="select", proxies=["$hi"])) }}
{{ leaf(dict(id="hi", name="[SEARCH][HI]高质量线路", filter=search_high)) }}
```

```yaml
# config/proxy/40-search/rule/googlesearch.yaml（原 config/rule/ 格式不变，纯 YAML 数据）
rule-providers:
  googlesearch_domain:
    type: http
    behavior: domain
    url: "https://raw.githubusercontent.com/.../googlesearch_domain.yaml"
    path: ./rules/googlesearch_domain.yaml
    interval: 86400
rules:
  - RULE-SET,googlesearch_domain,${group}
```

机制说明：

- **全局公共配置**：`config/proxy_groups_common.yaml`（同 providers.yaml 模式）——`proxy_groups_common` 为 `group()` 宏默认值，`proxy_groups_leaf_common` 为其上的增量（url-test 组自动叠加，并注入 `type: url-test`）。业务调用参数局部覆盖全局默认。
- **锚点单文件化**：跨文件锚点彻底移除；业务模板内 `{% set %}` 即旧 anchor 区。
- **组引用**：组可带生成期字段 `id`；规则里的 `${id}` 与组 `proxies` 里的 `$id` 解析为对应组 `name`（loader/aggregator 完成，规则文件本身是纯数据、非模板）；`id` 从最终输出剥离。

### 聚合语义（aggregator.py，按 Clash 段分类合并）

| 段 | 规则 |
|---|---|
| `proxy-groups` | 基础组（模板内）+ Σ 业务 groups，按目录名数字前缀升序追加；组名重复 → 报错 |
| `rule-providers` | Σ 业务 rule/*.yaml 的 rule-providers，key 重复 → 报错 |
| `rules` | Σ 业务 rules 按业务顺序拼接（Clash 首匹配，顺序即优先级），基础兜底规则（GEOIP CN DIRECT、`MATCH` 等）由模板放在最后 |

`${group}` 由 Jinja2 渲染时注入 context 解决——是旧 `${search_group_name}` 占位符机制的自然升级，但不再是 yaml.Node 里的 hack。

## 平台拆分

单模板多平台：模板只有一份（config/config.default.yaml），平台差异全部由 settings 驱动：

1. **平台配置**（config/platforms/*.yaml）：端口、secret、`tun_enable`、`strip_emoji`（旧 `--no-emoji` 变成平台字段）、`exclude_businesses`（业务过滤，替代业务的 platforms 字段）。
2. **模板内引用**：`{{ settings.port }}`、`{{ settings.tun_enable }}` 等——平台值在渲染时注入。
3. **输出处理**：strip_emoji 作用于业务组与规则数据。

一条命令生成全平台：`mihomo-gen generate --all` → output/ 下三个文件。

## 生成流水线

```
读取:   settings（template 路径、group_common_config 路径、sections 组装规格）
        → 平台配置合并 → 业务目录（渲染组模板、读规则文件、${id} 解析）
组装:   按 settings.sections 把各来源组装为段数据（file 加载 / businesses 聚合）
渲染:   Jinja2 在 config/config.default.yaml 模板上输出最终结果
        （{{ settings.* }} 注入平台值，{{ sections['...'] }} 注入组装段）
校验:   输出 YAML 解析 + 结构校验（重复组名、规则目标存在性）
```

代码职责边界：**只读取、组装、渲染**，不硬编码任何字段名/字段值——字段定义与位置全部
来自配置文件（config.default.yaml / proxy_groups_common.yaml / settings.yaml），
配置文件随时可改，无需动代码。

CLI 形态：`scripts/mihomo-gen`（等价 `.venv/bin/python -m generator`）子命令 `generate/validate/list`。

## 与 Layer DSL v1 的关系

业务文件 schema 预留三个可选字段：`match` / `pipeline` / `provider_order`（即 Downloads 里 DSL 的业务段）。本次重构先用**静态 groups** 版；字段留好，以后接入动态 Region/Line/IP Trait 编译时，只改 aggregator.py，业务文件和模板不动。

## 迁移路径

1. 生成器对拍完成：静态段、基础组、业务组、规则集、规则与旧 Go 输出逐项一致（参考快照 /tmp/reference_old_generator.yaml）。
2. `config.default.yaml` → 就地模板化（anchor 内联、`{{ settings.* }}` 平台引用、尾部动态段注入点），变量进 `config/settings.yaml` 与 platforms/*.yaml。
3. `proxy_groups.default.yaml` → 基础组进模板，业务组拆进各业务文件。
4. 115 个规则文件 → 先写一次性脚本 1:1 包成业务文件（每个规则文件一个最小业务），再按业务合并：search = googlesearch+bing+duckduckgo+google+scholar…，约 15–30 个业务文件。
5. 旧 flags（`--concat`/`--merge-map`/`--keep-comments`）语义由聚合规则和模板天然覆盖，删除。

## 决策记录（2026-09-14 已定稿并实施）

1. **语言**：Python 3 + Jinja2（真 Jinja2 全特性），venv 位于 .venv/。
2. **业务粒度**：先迁移 ai（00-ai）、stream（10-stream）作测试；其余 105 个规则文件后续按 migrate_rules.py 的 BUSINESSES 表迁移。
3. **旧 CLI**：已删除（干净切换），新 CLI 为 `scripts/mihomo-gen`（`python -m generator`）。
4. **注释策略**：输出注释由模板承载（config.default.yaml 模板本体含全部静态注释）；业务数据/模板文件的注释只服务编辑体验。
5. **业务文件形态（三轮迭代定稿）**：目录 `config/proxy/<NN>-<id>/`，无 business.yaml——元数据全部由目录名（顺序/停用）、平台配置（exclude_businesses）、组文件本身（名称/引用）承担。
6. **组公共配置**：`config/proxy/proxy_groups_common.yaml`（用户按域归置，含字段文档与单文件锚点；字段顺序 = 输出顺序），位置由 settings.yaml 的 group_common_config 声明；经 `templates/macros/groups.j2` 的 group/leaf 宏在业务模板渲染时展开；调用参数局部覆盖全局默认。
7. **锚点**：仅限单文件内（YAML 原生）；跨文件共享走全局公共配置 + 宏展开，不再有跨文件锚点拼接。
8. **动态组（Layer DSL）**：`match/pipeline/provider_order` 字段仍预留未接。
