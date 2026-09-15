# 业务数据文件规范（单模板架构）

> 以 ai 业务（config/data/proxy_group/01-ai.yaml）为基准；其余 10 个业务同构。
> 一个业务 = 一个数据文件；数据文件是**纯 YAML**（不渲染，没有 Jinja2 语法），只有模板渲染。

## 目录结构

```
config/data/
├── platform.yaml            平台列表 + 各平台覆盖段（android/ios 的 proxy-groups.type: select）
├── proxy_provider.yaml      全部机场（proxy-providers 段）
└── proxy_group/             业务数据（文件名 NN-<id>.yaml，NN = 规则优先级，文件名排序）
    ├── 00-base.yaml         基础组（订阅信息 / DNS_PROXY_GROUP / BACKUP 备用组），无规则
    ├── 01-ai.yaml           业务示例
    ├── 10-stream.yaml
    └── ...
```

- 加载合并：settings.data 声明目录 → loader 按文件名排序读入 → data_merge 语义合并（proxy-groups/rules 拼接、rule-providers/proxy-providers 合并）。
- **停用业务**：改后缀离开 `*.yaml` 匹配即可（如 `30-dev.yaml.disabled`），或移出目录。
- 删业务 = 删文件。规则并给别的业务 = 挪到那个文件里。

## 数据文件三段落（以 01-ai.yaml 为例）

```yaml
proxy-groups:
  - name: "🤖 [AI]人工智能服务"        # ★ 主组排第一，rules 默认目标就是它
    type: fallback
    interval: 5                        # 可选：业务级微调（不写则用模板默认 60）
    proxies:
      - __[AI][HI]高质量线路           # 叶组引用（__ 前缀约定）
      - __[AI][STD]标准线路
      - __[BACKUP][AI]AI备用线路       # 跨业务引用 00-base 的备用组
    include-all: false                 # 主组三 false：只引用叶组，不自动拉节点
    include-all-providers: false
    include-all-proxies: false

  - name: __[AI][HI]高质量线路         # 叶组：url-test + filter，自动拉全部 provider
    type: url-test
    filter: '(?i)(AI专用|ChatGPT|OpenAI|Claude|...)'

rule-providers:
  ai_domain:                           # 与最终 YAML 的 rule-providers 段同名键
    type: http
    behavior: domain
    url: https://...
    path: ./rules/ai_domain.yaml
    interval: 86400
    proxy: GLOBAL

rules:
  - 'RULE-SET,ai_domain,🤖 [AI]人工智能服务'    # 逗号字符串，组名直接内联（主组名）
  - 'RULE-SET,ai_classical,🤖 [AI]人工智能服务'
  - 'DOMAIN-SUFFIX,anthropic.com,🤖 [AI]人工智能服务'
```

## 三条硬规则

1. **组名内联**：规则第三条（POLICY）写死组名，不再有 `${proxy_group_name}` 占位符——改组名时全局替换（文件名 + 规则行）。
2. **主组第一**：proxy-groups 列表第一项 = 业务主组，业务规则默认指向它。叶组用 `__` 前缀（隐藏+排序到末尾）。
3. **键名就是最终段名**：`proxy-groups` / `rule-providers` / `rules` 与 mihomo 输出段名一致（复数），模板直接循环，无翻译层。

## 字段默认值在哪

- 组字段默认值：模板 proxy-groups 循环里的 `| default(...)`（url: gstatic、interval: 60、strategy: sticky-sessions、lazy: false……）。
- provider 字段默认值：模板 proxy-providers 循环里的 `| default(...)`；**proxy-name 没写（或空列表）→ 模板 if/else 输出默认三条**（空白统一 / 去开头空格 / 去结尾空格），写了列表 → 用数据。
- 平台覆盖组字段：platform.yaml 平台段写 `proxy-groups: {字段: 值}`（模板读 `group_overrides`），优先级：平台 > 数据 > 模板默认。两种写法：静态值 `type: select`（全组生效）；条件开关 `auto-select: true`（url-test 且非 hidden 的组 → select，DNS_PROXY_GROUP 保留；android/ios 在用）。
