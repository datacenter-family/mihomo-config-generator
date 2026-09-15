# 单模板重构计划（✅ 已实施完成）

> 2026-09-15 定稿，2026-09-16 实施完毕：**一个模板 + 纯数据渲染**已上线——锚点、sections 预渲染、
> 模块文件、`${}` 替换机制全部退役。实施结果与本文档计划的差异见文末「实施差异」。本文档保留作过程记录。

## 目标形态

```
config/
  template/clash_config.yaml.j2      # ★ 唯一模板（静态骨架 + 五个数据循环）
  settings.yaml                      # 全局数据 + 唯一入口（template 路径一行）
  platforms/*.yaml                   # 平台数据
  data/
    businesses/<NN>-<id>.yaml        # 业务数据：groups + rules 合一（每业务一个文件）
    providers.yaml                   # 机场数据：全部一个文件

输出：output/<platform>.yaml（一次渲染直接生成）
```

## settings 形态

```yaml
template: config/template/clash_config.yaml.j2

dirs:
  businesses: config/data/businesses
  providers: config/data/providers.yaml
  platforms: config/platforms
  output: output

user_agents: [clash-verge/v2.0.0, mihomo/1.19.18, ClashforWindows/0.20.39]
```

## 数据 schema 草案（实施前逐字段定稿）

```yaml
# config/data/businesses/00-ai.yaml
id: ai
enabled: true                      # 替代 .disabled 目录后缀
groups:
  - name: "🤖 [AI]人工智能服务"    # 组名即数据，主组排第一（规则默认目标）
    type: fallback
    proxies: ["__[AI][HI]高质量线路", ...]
  - name: "__[AI][HI]高质量线路"
    type: url-test
    filter: '(?i)(...)'
    interval: 5                    # 可选：业务级微调（模板默认值之上）
rules:                             # 原 rule/ 下全部文件合并；policy 省略 = 主组名
  - RULE-SET,ai_domain
  - RULE-SET,ai_classical
  - DOMAIN-SUFFIX,anthropic.com
rule_providers:                    # 或并入 rules 段结构（待定稿）
  ai_domain: {type: http, url: "..."}
  ai_classical: {type: http, url: "..."}
```

```yaml
# config/data/providers.yaml
providers:
  kuliyun:
    enabled: true
    url: "https://..."
    path: ./proxies/kuliyun.yaml
    suffix: " | kuliyun"
  liangxinyun: {...}
  riolu: {...}
# 公共字段（interval/health-check/override 骨架/proxy-name 正则）全部由模板展开
```

## 单模板职责（五个循环 + 静态骨架）

| 段 | 渲染方式 |
|---|---|
| proxy-providers | `{% for name, p in providers.items() %}`，公共字段模板展开，平台差异 `settings.platform.*` |
| proxy-groups | `{% for b in businesses %}{% for g in b.groups %}`；主组/叶组 `{% if %}` 分支；组类型 `settings.platform.group_type` |
| rule-providers | `{% for b in businesses %}{% for name, rp in b.rule_providers %}` |
| **sub-rules** | 业务规则渲染成 `sub-rules.<业务id>` 块 |
| **rules** | 每业务一条 `SUB-RULE,<业务id>` + 兜底 `MATCH` |

## 退役清单（迁移后删除）

| 机制 | 归宿 |
|---|---|
| YAML 锚点（`<<:` / `&` / `*`） | 模板逐字段展开公共值 |
| proxy_groups.common.yaml / proxy_providers.common.yaml / base_proxy_groups.yaml | 内容进模板（结构）或 settings（数据） |
| `${proxy_group_name}` 文本替换 | 模板直接填 `{{ b.main_group.name }}` |
| sections 预渲染 / yaml_text / indent 注入 | 单模板一次渲染 |
| 组文件/规则文件/机场文件的逐文件渲染管线 | 数据文件纯加载（不渲染），只有唯一模板渲染 |
| provider_check 的流量注释/快照 | 保留（数据加载后、渲染前执行，注入上下文） |
| .disabled 目录后缀 | 数据文件 `enabled: false` |

## 迁移步骤

1. **schema 逐字段定稿**（business 数据、providers 数据、模板默认值表）
2. **迁移脚本**：11 个业务目录 + 3 个机场 → 新数据文件（含组+规则合并、policy 剥离）
3. **单模板重写**：静态骨架搬移 + 五个循环
4. **校验适配**：新数据 schema 的 fail-fast 校验（enabled、主组、rules 引用等）
5. **对拍验证**：新输出与旧输出逐项一致（扣除已知有意差异）→ 删旧文件

## 保留不变的部分

- 平台差异机制（`settings.platform.*` + 模板 `| default`，三步走规律）
- provider 可用性检查 + 流量注释 + traffic.json 快照（cloudflare 兜底链路）
- Cloudflare 全静态部署（workflow / sync / worker）
- core/ 共享 API（subscription/traffic）

## 待定细节

- [ ] business 数据的 rules 与 rule_providers 是平铺还是按站点分段
- [ ] providers 的 enabled 与业务 enabled 的停用语义
- [ ] 模板默认值表（公共组字段/机场字段的默认值从旧 common 文件搬进模板）
- [ ] 迁移对拍的具体差异清单（已知有意差异：叶组 __ 前缀、exclude-filter 删除、组顺序等）

## 实施差异（计划 vs 落地，2026-09-16）

| 计划项 | 落地情况 |
|---|---|
| settings.dirs 声明目录 | **未采用**。数据位置由 `settings.data` 列表声明（文件或目录），同键合并语义由 `settings.data_merge` 声明；输出目录为顶层 `output` 键。dirs 段中途用过，最终删除（死配置） |
| config/data/businesses/ 目录 | **改名**为 `config/data/proxy_group/`（与输出段名呼应），平台数据单文件 `config/data/platform.yaml` |
| providers.yaml 一个文件 | 落地为 `config/data/proxy_provider.yaml` ✓ |
| 数据键名 `groups:` / `rules:` | 键名与 mihomo 输出段名完全一致：**`proxy-groups:`（复数，勿改单数）/ `rule-providers:` / `rules:`** |
| business 的 `enabled: false` 停用 | **未实现**。停用 = 改名离开 `*.yaml` 匹配（如 `<id>.yaml.disabled`），数据文件零多余字段 |
| sub-rules 按业务分组 + 主 rules 每条 SUB-RULE | **未采用**。规则平铺：每条逗号字符串第三条直接写主组名（用户决策，组名内联） |
| 模板 `settings.platform.group_type` | 落地为 platform.yaml 平台段 `proxy-groups: {type: select}` + 模板 `group_overrides` 钩子（android/ios 全组 select 已验证） |
| 迁移对拍 | 以用户手写 00-ai.yaml 为基准脚本迁移全部业务；结构对拍一致（35 组/230 rule-providers/224 rules），旧格式目录已删 |

## 迁移后清理记录

- 旧格式目录 `config/proxy_group/`、`config/proxy_provider/`、`config/platforms/` 已删除
- 一次性迁移脚本 `scripts/migrate_to_data.py` 已删除
- 根目录旧参考输出 `test.yaml` 已删除（对比完成后）
- settings.yaml 的 `dirs:` 段已删除；头部注释同步更新
