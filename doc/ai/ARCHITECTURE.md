# 架构设计与决策记录

> 2026-09-16 定稿（单模板重构实施完毕）。记录项目从 YAML 合并器演进到 Jinja2 全静态生成体系的最终架构与关键决策。

## 演进历程

| 阶段 | 形态 | 问题 |
|---|---|---|
| 1. Go YAML 合并器 | yaml.Node 节点级合并（anchor 展开、`${}` 占位符、concat/merge-map） | 655 行合并逻辑、注释保留对抗 YAML 格式 |
| 2. Jinja2 多模板 | 组/规则/机场逐文件渲染 + sections 预渲染 + 锚点 | 文件多、管线长、`${}` 替换与锚点互相纠缠 |
| 3. 单模板 + 纯数据（当前） | 一个模板循环渲染数据文件；输入锚点/替换/sections 退役，输出锚点由生成器自动创建 | — |

## 最终架构

```
config/
  settings.yaml             唯一入口：template + matchers + data/data_merge + output + user_agents
  matcher/
    qualities.yaml          质量有序分类（HI / STD / LOW）
    regions.yaml            全球地区分类（regexp + order）
  template/clash_config.yaml.j2   唯一 Jinja2 模板（静态骨架 + 五个循环 + 全部默认值）
  data/
    platform.yaml           平台列表 + 覆盖段（android/ios: proxy-groups.type: select）
    proxy_provider.yaml     全部机场（liangxinyun/riolu，UA 头 + override 骨架）
    proxy_group/            00-base 基础组 + 01-ai ~ 100-general 业务（NN 前缀 = 规则优先级）

core/                       generator 与 worker 共享
  subscription.py           纯函数：解析/聚合/格式化/格式识别
  traffic.py                探测聚合 API：probe_sync/probe_async/collect_from_probes/快照

根目录模块 = generator       main/loader/aggregator/context/provider_check
dynamic_groups.py            matcher 分类 + 质量→地区动态组树编译
cloudflare/worker/           Python Worker（入口类 + 静态资源）
output/                     <platform>.yaml + <platform>.anchor.yaml + traffic.json（不提交）
```

## 设计原则

1. **代码与数据分离**：数据位置由 settings.data 声明，合并语义由 settings.data_merge 声明；Mihomo 输出字段默认值在模板内 `| default(...)`，动态组拓扑由生成期编译器处理，Worker 运行时参数在 wrangler vars。
2. **唯一模板**：clash_config.yaml.j2 是唯一 Jinja2 模板；数据文件是纯 YAML。五个循环：proxy-providers / proxy-groups / rule-providers / sub-rules / rules。
3. **优先级链：平台 > group = provider > 模板**。平台覆盖 = platform.yaml 平台段深合并进 clash-config（列表形式逐项合并）；组字段经模板 `group_overrides` 钩子支持两种平台覆盖：静态值（`type: select` 全组生效）与条件开关（`auto-select: true`：url-test 且非 hidden 的组 → select，android/ios 在用，DNS_PROXY_GROUP 保持 url-test）。
   平台段可用 `local.proxies`、`local.proxy-groups`、`local.rules` 注入只属于该平台的本机出口；局部代理组追加在公共组末尾，局部规则置于公共业务规则之前。macOS 的 EasyConnect SOCKS5 即使用此机制，避免把 `127.0.0.1` 节点传播到移动端等其他平台。
4. **键名即段名**：数据顶层键 `proxy-groups`/`rule-providers`/`proxy-providers`/`rules` 与 mihomo 输出段名完全一致（复数），无翻译层。
5. **业务即文件**：`config/data/proxy_group/<NN>-<id>.yaml`——NN 决定规则优先级与组顺序；改名离开 `*.yaml`（如 `.yaml.disabled`）即停用。主组排第一，规则逗号字符串组名内联。
6. **provider 可用性检查**：生成时并发探测（三种订阅格式 + UA 依次回退，clash-verge 优先）；确认不可用（非 2xx/过期/空/无节点）排除，网络异常保守保留。`--skip-provider-check` 离线生成。
7. **流量双链路**：配置头部人类可读注释 + traffic.json 机器快照（含 summary 合并汇总），worker 实时优先、快照兜底。
8. **生成期动态组树**：订阅探测同时提取节点名；matcher 先按质量有序分类，再按地区分类；业务文件只声明维度顺序、命名和生成组原型。空组合不输出，扩展字段不进入最终配置。
9. **一次准备、多平台复用**：一次 `generate` 只探测一次全部 provider、只编译一次动态组树；五个平台复用同一份 runtime，各自只应用平台覆盖并渲染。
10. **双版本锚点输出**：渲染后保留原始 `<platform>.yaml`；`compact_group_regexes` 单遍扫描组正则并创建 `<platform>.anchor.yaml`（首次遇到 ≥80 字符的值就定义 `&mihomo_regex_N`，后续相同值用别名）；解析前后对拍不一致即中止生成。Worker 默认返回原版，`?anchors=1` 返回锚点版。

锚点算法只在最终渲染文本的 `proxy-groups:` 段扫描四空格缩进的 `filter` 和 `exclude-filter`。首次遇到长度至少 80 字符的标量，保留原值并加 `&mihomo_regex_N`；再次遇到完全相同的文本时替换为 `*mihomo_regex_N`。没有后续引用的锚点也保留。处理组字段时只遍历一遍；开始前仅扫描已有锚点编号以避免命名冲突。订阅、规则、短值和原有锚点字段保持原样。生成器解析并比较两版完整 YAML，再验证组和规则引用；不一致或无效时，不写入该平台的任一版本。

## 动态 matcher 与业务组树

`settings.matchers` 将名称映射到 matcher 文件。当前为：

```yaml
matchers:
  qualities: config/matcher/qualities.yaml
  regions: config/matcher/regions.yaml
```

业务 AUTO 组通过 `x-dynamic-proxies.dimensions` 声明 `qualities → regions`。生成器对每个业务创建 matcher 副本，按节点真实名称发现存在的组合。`x-dynamic-proxies.flatten` 默认 `true`，AUTO 按质量、地区顺序直接引用叶组：

```text
业务主组 select
├── AUTO fallback
│   └── HI/STD/LOW × 地区 url-test
└── MANUAL select
```

设置 `flatten: false` 时恢复质量 fallback → 地区 url-test 的嵌套结构。扁平模式不会输出中间质量组，因此质量维度的 `generated-group` 仅在嵌套模式生效。VOICE 在地区维度设置 `include: [us, ca]`，只限制 AUTO；MANUAL 仍可选择全部节点。

节点清单完整时，如果某个 AUTO 没有任何匹配叶组，并且它明确关闭了全部 `include-all*` 来源，生成器会删除该空 AUTO，同时清理业务主组对它的引用；MANUAL 仍然保留。任一保留 provider 探测失败或使用 `--skip-provider-check` 时，节点发现不完整，AUTO 临时通过显式 `use` 直接引用全部保留的 provider，不能因未知而删除；下次探测成功后自动恢复质量和地区叶组。此降级方式也避免展开全部匹配矩阵导致配置暴涨。最终输出校验会拒绝缺少 `proxies`、`use` 和 `include-all*` 来源的策略组。

质量与地区 matcher 均允许多重命中：节点进入所有命中的非默认分类。例如 `香港 IEPL BGP` 同时进入 HI/HK 与 STD/HK。`order` 只决定组的输出顺序。质量 matcher 的 LOW 使用 `default: true` 接收未命中质量标签的节点；地区 matcher 没有默认桶，未识别地区的节点不进入 AUTO 的地区组，但仍可从 MANUAL 选择。父级 fallback 只引用子组，叶级 url-test 通过所有 provider 的节点过滤结果测速。

非默认叶组不为同维度的其他分类去重；只有存在默认桶时，其 `exclude-filter` 才排除全部非默认正则。默认桶自身的 `regexp` 不参与分类，作为未命中时的兜底。生成期和最终 Mihomo 过滤器都允许重叠；没有默认桶的维度允许节点不归属任何分类。

业务可以用 `overrides.<bucket>.filter-append` 给质量桶追加正则。追加规则与原 matcher 正则为 OR：`有效 regexp = 原 regexp OR filter-append`。该有效表达式同时参与节点发现、叶组 filter，以及默认桶的 exclude-filter；非默认桶彼此不排除。STREAM 和 TIKTOK 当前扩展 high；全局 matcher 和其他业务不受影响。

不同 matcher 维度之间仍为 AND。由于 Mihomo 使用 Go/RE2 且不支持正向 lookahead，生成器用表达式顺序排列编译交集，允许质量和地区标签以任意顺序出现在节点名称中；最多支持四个 AND 正则条件，防止排列数量失控。

分类时，每个节点在一个维度只调用一次 `_classify()`，随后按结果分桶。禁止为每个候选桶重新扫描完整 matcher，也禁止在平台循环内重复编译相同节点的动态组树。

## 关键决策记录

| 决策 | 选择 | 理由 |
|---|---|---|
| 语言 | Python + Jinja2（真 Jinja2） | 用户明确要求；模板即文本天然保注释 |
| 旧 Go 代码 | 干净删除 | 迁移对拍验证等价后切换 |
| 模板数量 | 唯一一个（clash_config.yaml.j2） | 全部动态段用循环渲染数据；默认值集中一处 |
| 数据键名 | `proxy-groups` 等复数，与输出段名一致 | 数据 = 最终 YAML 段，无翻译、无歧义 |
| 同键多文件合并 | settings.data + data_merge（list 拼接/map 合并/其余覆盖） | 10 个业务文件和基础组各有 proxy-groups 段，靠声明语义合体 |
| 平台覆盖 | platform.yaml 段深合并进 clash-config；组字段经 group_overrides | 平台 > 数据 > 模板默认，兄弟键保留 |
| 规则引组名 | 逗号字符串第三条直接写组名（内联） | `${}` 替换机制退役，数据文件自包含 |
| 节点分类 | settings 注册独立 matcher 文件 | 地区、质量规则与业务拓扑分离，可统一维护 |
| 业务组结构 | MANUAL + AUTO，AUTO 按质量→地区展开 | 订阅变化后自动发现实际存在的质量/地区组合 |
| 业务质量扩展 | `filter-append` 与原桶 regexp 做 OR | 流媒体/TikTok 专用节点或通用高质量节点都进入 HI |
| provider 无 proxy-name 数据 | 模板 `{% if %}/{% else %}` 输出默认三条空白清理正则 | 数据缺失自动补默认；整块默认（带注释）用 if/else，单值默认用 `\| default` |
| provider 分发 | 全静态（assets 随部署） | 无第三方依赖；gist/KV 方案评估后放弃 |
| worker 语言 | Python（入口类风格） | 与 generator 共享 core；`workers` SDK 避 FFI 坑 |
| 流量兜底 | traffic.json 快照 | 面板封 CF IP 时保持流量数据可用 |
| 输出体积优化 | YAML 锚点自动去重（渲染后文本级），保留原版 | 动态地区组重复展开正则使配置约 1.27 MB、下载变慢；单遍锚点版约 496 KB。gzip 依赖客户端解压，age 是加密不是压缩；锚点解析后仍是原字符串，但具体客户端导入流程仍需验证 |
| 传输压缩 | CF Compression Rule（Media Type=text → Brotli/Gzip） | 锚点只把传输降到 407 KB（-48%）；规则使线上响应 496 KB → 27.6 KB（-94%）。协商式压缩，不支持解压的客户端自动拿原文。text/yaml 不在 CF 默认压缩列表（官方 CSV 示例证明规则可压缩列表外类型）；规则语言无 `http.response.content_type` 字段，用 `media_type`；Rulesets API 写操作需 API Token（OAuth 报 10405） |
| 部署触发 | push master 相关路径 / 手动 / 每天 6:00 北京时间 | 每次配置更新 = 一次原子部署 |

## 渲染管线（一次 generate）

```
load_settings（settings.yaml）
  → load_data（data 列表 → data_merge 合并：平台段 + 动态段）
  → check_providers 一次（UA 回退探测 → 排除不可用 → 提取节点名 + 流量注释 + 快照）
  → prepare_runtime 一次
      → load matchers
      → compile_dynamic_groups（质量→地区，按 flatten 填充 AUTO 引用）
  → 对每个平台：build_context（复用 runtime → 平台覆盖/去 Emoji）
      → 模板渲染（clash_config.yaml.j2，上下文 = settings）
      → 锚点版压缩（compact_group_regexes，文本级去重）
      → 两版解析对拍（YAML 解析结果必须一致，否则中止）
      → 内存校验 → 原版和锚点版分别临时文件原子替换
  → output/<platform>.yaml + output/<platform>.anchor.yaml + traffic.json
  → validate（结构校验 fail-fast）
```

## 部署链路

```
push / 手动 / 每天 6:00（北京时间）:
  python main.py generate（provider 检查 + 流量注释 + traffic.json）
  → scripts/sync_worker.sh（core + assets 同步）
  → wrangler deploy（配置随 worker 原子更新）
```

Secrets 仅需 `CLOUDFLARE_API_TOKEN`。调试：`GET /<platform>?debug=1`。

## 相关文档

- [WORKER_PITFALLS.md](WORKER_PITFALLS.md) — Python Workers 运行时排坑记录
- [BUSINESS_EXAMPLE.md](BUSINESS_EXAMPLE.md) — 业务数据文件规范
- [JINJA2_GUIDE.md](JINJA2_GUIDE.md) — Jinja2 使用指南（三步走规律）
- [TEMPLATE_REFACTOR_PLAN.md](TEMPLATE_REFACTOR_PLAN.md) — 单模板重构计划（已实施，过程记录）
- [JINJA2_GENERATOR_DESIGN.md](JINJA2_GENERATOR_DESIGN.md) — 初版设计（历史记录）
