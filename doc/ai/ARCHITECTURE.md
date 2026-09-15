# 架构设计与决策记录

> 2026-09-16 定稿（单模板重构实施完毕）。记录项目从 YAML 合并器演进到 Jinja2 全静态生成体系的最终架构与关键决策。

## 演进历程

| 阶段 | 形态 | 问题 |
|---|---|---|
| 1. Go YAML 合并器 | yaml.Node 节点级合并（anchor 展开、`${}` 占位符、concat/merge-map） | 655 行合并逻辑、注释保留对抗 YAML 格式 |
| 2. Jinja2 多模板 | 组/规则/机场逐文件渲染 + sections 预渲染 + 锚点 | 文件多、管线长、`${}` 替换与锚点互相纠缠 |
| 3. 单模板 + 纯数据（当前） | 一个模板循环渲染数据文件；锚点/替换/sections 全部退役 | — |

## 最终架构

```
config/
  settings.yaml             唯一入口：template 路径 + data 数据位置 + data_merge 合并语义 + output + user_agents
  template/clash_config.yaml.j2   唯一 Jinja2 模板（静态骨架 + 五个循环 + 全部默认值）
  data/
    platform.yaml           平台列表 + 覆盖段（android/ios: proxy-groups.type: select）
    proxy_provider.yaml     全部机场（liangxinyun/riolu，UA 头 + override 骨架）
    proxy_group/            00-base 基础组 + 01-ai ~ 100-general 业务（NN 前缀 = 规则优先级）

core/                       generator 与 worker 共享
  subscription.py           纯函数：解析/聚合/格式化/格式识别
  traffic.py                探测聚合 API：probe_sync/probe_async/collect_from_probes/快照

根目录模块 = generator       main/loader/aggregator/context/provider_check
cloudflare/worker/           Python Worker（入口类 + 静态资源）
output/                     <platform>.yaml + traffic.json（不提交）
```

## 设计原则

1. **代码与数据分离**：代码只做「加载数据 → 平台覆盖 → 渲染模板」；数据位置由 settings.data 声明、合并语义由 settings.data_merge 声明、字段默认值在模板内 `| default(...)`、运行时参数在 wrangler vars。代码零硬编码。
2. **唯一模板**：clash_config.yaml.j2 是唯一 Jinja2 模板；数据文件是纯 YAML。五个循环：proxy-providers / proxy-groups / rule-providers / sub-rules / rules。
3. **优先级链：平台 > group = provider > 模板**。平台覆盖 = platform.yaml 平台段深合并进 clash-config（列表形式逐项合并）；组字段经模板 `group_overrides` 钩子支持两种平台覆盖：静态值（`type: select` 全组生效）与条件开关（`auto-select: true`：url-test 且非 hidden 的组 → select，android/ios 在用，DNS_PROXY_GROUP 保持 url-test）。
4. **键名即段名**：数据顶层键 `proxy-groups`/`rule-providers`/`proxy-providers`/`rules` 与 mihomo 输出段名完全一致（复数），无翻译层。
5. **业务即文件**：`config/data/proxy_group/<NN>-<id>.yaml`——NN 决定规则优先级与组顺序；改名离开 `*.yaml`（如 `.yaml.disabled`）即停用。主组排第一、叶组 `__` 前缀、规则逗号字符串组名内联。
6. **provider 可用性检查**：生成时并发探测（三种订阅格式 + UA 依次回退，clash-verge 优先）；确认不可用（非 2xx/过期/空/无节点）排除，网络异常保守保留。`--skip-provider-check` 离线生成。
7. **流量双链路**：配置头部人类可读注释 + traffic.json 机器快照（含 summary 合并汇总），worker 实时优先、快照兜底。

## 关键决策记录

| 决策 | 选择 | 理由 |
|---|---|---|
| 语言 | Python + Jinja2（真 Jinja2） | 用户明确要求；模板即文本天然保注释 |
| 旧 Go 代码 | 干净删除 | 迁移对拍验证等价后切换 |
| 模板数量 | 唯一一个（clash_config.yaml.j2） | 全部动态段用循环渲染数据；默认值集中一处 |
| 数据键名 | `proxy-groups` 等复数，与输出段名一致 | 数据 = 最终 YAML 段，无翻译、无歧义 |
| 同键多文件合并 | settings.data + data_merge（list 拼接/map 合并/其余覆盖） | 11 个业务文件各有 proxy-groups 段，靠声明语义合体 |
| 平台覆盖 | platform.yaml 段深合并进 clash-config；组字段经 group_overrides | 平台 > 数据 > 模板默认，兄弟键保留 |
| 规则引组名 | 逗号字符串第三条直接写组名（内联） | `${}` 替换机制退役，数据文件自包含 |
| provider 无 proxy-name 数据 | 模板 `{% if %}/{% else %}` 输出默认三条空白清理正则 | 数据缺失自动补默认；整块默认（带注释）用 if/else，单值默认用 `\| default` |
| provider 分发 | 全静态（assets 随部署） | 无第三方依赖；gist/KV 方案评估后放弃 |
| worker 语言 | Python（入口类风格） | 与 generator 共享 core；`workers` SDK 避 FFI 坑 |
| 流量兜底 | traffic.json 快照 | 面板封 CF IP 时保持流量数据可用 |
| 部署触发 | push master 相关路径 / 手动 / 每天 6:00 北京时间 | 每次配置更新 = 一次原子部署 |

## 渲染管线（一次 generate）

```
load_settings（settings.yaml）
  → load_data（data 列表 → data_merge 合并：平台段 + 动态段）
  → build_context（平台覆盖深合并进 clash-config）
  → check_providers（UA 回退探测 → 排除不可用 → 流量注释 + 快照）
  → 模板渲染（clash_config.yaml.j2，上下文 = settings）
  → output/<platform>.yaml + traffic.json
  → validate（结构校验 fail-fast）
```

每个平台各跑一遍全流程。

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
