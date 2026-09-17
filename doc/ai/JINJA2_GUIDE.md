# Jinja2 使用指南（本项目·单模板架构）

> 面向第一次接触 Jinja2 的使用者。只讲本项目用得到的语法与规律。
> 当前架构：**只有唯一模板 config/template/clash_config.yaml.j2 会被渲染**；config/data/ 下全部是纯 YAML 数据文件，不渲染。

## 1. 渲染上下文：唯一变量 `settings`

代码（context.py build_context）组装一个 dict 传给模板，模板里全部数据从它取：

| settings 键 | 内容 | 数据来源 |
|---|---|---|
| `clash-config` | 平台覆盖后的骨架参数 | platform.yaml 的平台段（深合并） |
| `proxy-providers` | 全部机场 | proxy_provider.yaml（map 合并） |
| `proxy-groups` | 全部组（基础+业务） | proxy_group/*.yaml（list 拼接） |
| `rule-providers` | 全部规则集 | 各业务文件（map 合并） |
| `rules` | 全部规则行 | 各业务文件（list 拼接） |
| `sub-rules` | sub-rules 块（预留） | 数据文件 sub-rules 键 |

模板开头用 `{% set %}` 把 `_settings['xxx']` 收进变量（见模板 1~20 行），后面直接用变量。

## 2. 优先级链与「三步走」规律

**平台 > 数据（group = provider） > 模板默认值。**

要加一个「各平台不同」的参数，三步走（代码永不动）：

1. **平台文件加键**——config/data/platform.yaml 的平台段：
   ```yaml
   android:
     proxy-groups:
       type: select        # ① 平台覆盖段
   ```
2. **模板写表达式（必带 default）**——clash_config.yaml.j2（以 android 的 auto-select 为例）：
   ```jinja
   {% set group_overrides = clash_config['proxy-groups'] | default({}) %}   {# 先收进变量再取子键 #}
   {% set gtype = group_overrides.type | default(group.type) | default('select') %}
   {% if group_overrides['auto-select'] is defined and group_overrides['auto-select'] and (group.type | default('')) == 'url-test' %}
   {% set gtype = 'select' %}
   {% endif %}
       type: {{ gtype | yaml_inline }}
   ```
   读法：平台覆盖 → 数据值 → 模板默认，层层回退；平台文件只写开关 `proxy-groups: {auto-select: true}`。
3. **生成验证**——`scripts/mihomo-gen generate`，完事。

骨架段（port/dns/tun…）同理：模板直接写 `{{ clash_config.dns.enable | default(true) }}`，平台段写 `dns: {enable: false}` 就覆盖。

## 3. 语法速查

| 写法 | 含义 |
|---|---|
| `{{ clash_config.port }}` | 输出变量值 |
| `{{ clash_config.port \| default(7891) }}` | 未定义时用默认值（已定义的空字符串、`false`、`0` 不会被替换） |
| `{% if x %}…{% endif %}` / `{% for g in proxy_groups %}…{% endfor %}` | 条件 / 循环 |
| `{% if x %}…{% else %}…{% endif %}` | 条件分支；**带注释的整块默认内容**用这个（如 proxy-name 默认三条），单值默认用 `\| default(...)` |
| `{# 注释，不输出 #}` | 模板注释（数据文件用 YAML 的 `#`） |
| `dns.enable` | 点号 = 字典取键（等价 `dns['enable']`；带 `-` 的键必须用 `['exclude-filter']` 写法） |

**注意**：`{% else %}` 绑定**最近的未闭合块**。if 里再套 if 时，想让 else 属于外层 if，必须把内层 if 先 `{% endif %}` 关闭；条件合并成 `{% if a is defined and a %}` 单层最省事。

本项目自定义过滤器：

| 过滤器 | 用途 | 例 |
|---|---|---|
| `\| yaml_inline` | 值 → YAML 单行标量（字符串自动单引号，安全） | `type: {{ group.type \| default('select') \| yaml_inline }}` |
| `\| yaml_block` | dict/list → 多行 YAML 文本 | 注入整段结构时用 |
| `\| tojson` | JSON 序列化（bool/数字最稳） | `port: {{ clash_config.port \| default(7891) \| tojson }}` |

## 4. 坑：StrictUndefined 与嵌套取键

环境开了 `StrictUndefined`：**变量不存在直接报错**（好事，拼错键名立刻暴露），所以可选参数一律带 `| default(...)`。

**条件判断里的缺键必须用 `is defined` 守卫**：`{% if d['x'] and ... %}` 在 StrictUndefined 下**裸真值判断也会抛错**（实测）——写成 `{% if d['x'] is defined and d['x'] %}...`，`is defined` 为假时短路，安全。模板里所有可选字段都是这个写法。

**嵌套取键一层都不能缺**：`clash_config['proxy-groups']['type']` 在 `proxy-groups` 键不存在时会直接抛 UndefinedError——第一层 getitem 变成 Undefined 后，第二层取键就炸。正确做法是像上面第 2 节那样先 `{% set group_overrides = clash_config['proxy-groups'] | default({}) %}`，再取 `group_overrides.type`。

## 5. 数据文件 ≠ 模板

- config/data/ 下的 yaml 是**数据**：改内容直接生效，不要写 `{{ }}`。
- config/template/clash_config.yaml.j2 是**唯一模板**：静态骨架 + 五个循环（proxy-providers / proxy-groups / rule-providers / sub-rules / rules），所有默认值都在它里面。
- 渲染顺序：settings.yaml 声明数据位置 → loader 合并数据 → provider 检查与动态组编译各执行一次 → 各平台分别覆盖、渲染模板 → 从原始版生成并校验锚点版 → 写出 `output/<platform>.yaml` 和 `output/<platform>.anchor.yaml`。`traffic.json` 单独记录流量快照。

参考：[ARCHITECTURE.md](ARCHITECTURE.md)（设计原则与决策）、[BUSINESS_EXAMPLE.md](BUSINESS_EXAMPLE.md)（业务数据文件规范）。
