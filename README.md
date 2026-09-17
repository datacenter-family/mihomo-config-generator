# Mihomo Config Generator

从 YAML 配置数据生成多平台 Clash/Mihomo 配置文件，并通过 Cloudflare Workers 全静态分发（含订阅流量汇总）。

> **私有仓库 · 禁止商用**。详见 [LICENSE](LICENSE)。
> 本仓库含订阅 URL、控制面密钥等敏感信息，**请勿公开**。推送前须确认 GitHub 仓库为 Private；`.gitignore` 无法清除已提交文件及历史中的凭据。

## 架构总览

```
config/（纯 YAML 数据 + 唯一模板）
  ├── settings.yaml              唯一配置入口：模板路径 + data 数据位置 + data_merge 合并语义 + output + user_agents
  ├── matcher/                  qualities / regions 节点分类规则
  ├── template/clash_config.yaml.j2     唯一 Jinja2 模板（静态骨架 + 五个循环 + 全部默认值）
  └── data/
      ├── platform.yaml          平台列表 + 覆盖段（深合并进 clash-config）
      ├── proxy_provider.yaml    全部机场（UA 头 / override 骨架）
      └── proxy_group/           业务数据：00-base 基础组 + 01-ai ~ 100-general（NN = 规则优先级）
                                 一个业务一个文件：proxy-groups + rule-providers + rules

core/                            公共逻辑（generator 与 worker 共用）
  ├── subscription.py            订阅解析 / 流量聚合 / 字节格式化 / 格式识别
  └── traffic.py                 探测与聚合 API（probe_sync/probe_async/快照）

根目录 Python 模块 = generator 本体
  main.py        CLI 入口（python main.py <command>）
  loader.py      配置加载（settings.data + data_merge 合并语义）+ Jinja2 环境（yaml_inline/yaml_block）
  aggregator.py  输出校验
  context.py     渲染上下文（平台覆盖 + provider 检查 + 段组装）
  provider_check.py   provider 可用性检查（过期/无节点排除）
  dynamic_groups.py  订阅节点分类 + AUTO 动态地区组编译
  yaml_anchors.py   渲染后单遍设置锚点并复用长正则（解析对拍校验）

cloudflare/worker/cf-clash-config/    Python Worker（全静态分发）
tests/worker_smoke/                   冒烟测试（js/workers 桩 + 完整请求流程）
```

## 快速开始

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

.venv/bin/python main.py generate        # 每平台生成原始版 .yaml 与锚点版 .anchor.yaml
.venv/bin/python main.py validate        # 校验输出
.venv/bin/python main.py list            # 列出平台与业务概况
```

或使用 `scripts/mihomo-gen`（等价 `.venv/bin/python3 main.py`）：

```bash
scripts/mihomo-gen generate                    # 全部平台
scripts/mihomo-gen generate -p windows,macos   # 指定平台集合
scripts/mihomo-gen generate --skip-provider-check   # 离线生成（跳过订阅检查）
```

## 设计原则

- **一个模板 + 纯数据渲染**：`config/template/clash_config.yaml.j2` 是唯一模板，五个循环渲染数据（proxy-providers / proxy-groups / rule-providers / sub-rules / rules）；数据文件是纯 YAML。旧的输入锚点、`${}` 替换、sections 预渲染已退役；输出锚点由生成器自动处理。数据缺失时模板兜底：单值默认用 `| default(...)`，带注释的整块默认用 `{% if %}/{% else %}`（如 provider 未写 proxy-name 时输出默认三条空白清理正则）。
- **代码与数据分离**：数据位置由 `settings.data` 声明、同键合并语义由 `settings.data_merge` 声明（list 拼接 / map 合并 / 其余覆盖）；Mihomo 输出字段默认值在模板 `| default(...)`，动态组由生成期编译器展开，Worker 运行时参数在 wrangler vars。
- **优先级链：平台 > group = provider > 模板**。平台覆盖 = platform.yaml 平台段深合并进 clash-config；组字段经模板 `group_overrides` 钩子同样支持平台覆盖。
- **键名即段名**：数据顶层键与 mihomo 输出段名一致（`proxy-groups` / `rule-providers` / `proxy-providers` / `rules`）。
- **provider 可用性检查**：生成时并发拉取订阅（支持 Clash YAML / base64 URI 列表 / 明文 URI 三种格式，UA 依次回退），过期/空响应/无节点的 provider 自动排除，网络异常保守保留。
- **动态 AUTO 组**：一次订阅探测取得节点名，按质量和地区 matcher 生成有节点的 `url-test` 组；同一节点可进入多个匹配分类。全部业务显式使用 `x-dynamic-proxies.flatten: true`，AUTO 按质量、地区顺序直接引用叶组；单个业务设为 `false` 可恢复质量 fallback 中间层。VOICE 的 AUTO 只包含美加地区，MANUAL 仍可选全部节点。离线生成没有节点名，不展开动态组。
- **流量信息**：每个平台配置头部有流量注释块（各订阅 + 合计）；`output/traffic.json` 含各订阅流量与合并汇总，随静态资源部署供 worker 兜底。
- **双版本输出**：每个平台同时生成原始 `<platform>.yaml` 与锚点版 `<platform>.anchor.yaml`。后者单遍扫描 `proxy-groups`：首次遇到至少 80 字符的 `filter` / `exclude-filter` 就设置 YAML 锚点，后续相同值使用别名；未被引用的锚点也可保留。两个版本解析结果必须完全一致，否则停止写入。

## Cloudflare 部署（全静态）

```
workflow（push / 手动 / 每天 6:00 北京时间）:
  生成 → scripts/sync_worker.sh（core + assets 同步）→ wrangler deploy
     │
clash-config.zxce.org/<platform>   ← Worker：ASSETS 读配置 + 订阅流量头
```

- Worker 三个职责：按平台分发、流量汇总头（`Subscription-Userinfo`）、配置缓存（时长在 wrangler vars）。
- 默认 `GET /<platform>` 返回原始版；`GET /<platform>?anchors=1` 返回锚点版。两版使用不同缓存键，缺少锚点文件时返回 404；`debug=1` 的 `assetPath` 也反映所选版本。
- **传输压缩（zone 级 Compression Rule，Dashboard：Rules → Compression Rules）**：条件 Media Type = `text`（text/yaml 不在 CF 默认压缩列表，必须显式规则；规则语言无 `http.response.content_type` 字段，合法字段是 `http.response.content_type.media_type`），动作自定义 Brotli→Gzip。实测订阅响应 496 KB → 27.6 KB（-94%）；客户端不支持解压时自动回退原文。
- 运行时参数全部在 `wrangler.jsonc` 的 vars（USER_AGENTS / 缓存时长 / 超时 / 并发 / DEFAULT_PLATFORM / SUBSCRIPTION_SOURCES）。
- 流量聚合：实时探测优先；面板封 Cloudflare IP（403）或超时的订阅用 `traffic.json` 快照兜底（`source: "snapshot"`）；全部失败时用快照 summary 整体兜底。
- 调试：`GET /<platform>?debug=1` 返回流量详情与逐 UA 探测明细；异常仅在 debug 下透出 traceback。
- 本地部署：先 `sh scripts/sync_worker.sh`，再在 `cloudflare/worker/cf-clash-config` 下 `npx wrangler deploy`。Secrets 仅需 `CLOUDFLARE_API_TOKEN`。

## 测试

```bash
.venv/bin/python tests/worker_smoke/smoke.py   # worker 全流程冒烟（原始/锚点配置、流量头、异常门控）
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'  # 动态组与锚点压缩行为回归
scripts/mihomo-gen generate --skip-provider-check -o /tmp/mihomo-check  # 静态配置与模板检查
```

GitHub Actions 在部署前运行生成器测试与 Worker 冒烟测试。冒烟测试使用同步后的静态资源和本地运行时桩，不请求订阅网络。

## 已知排障记录（Python Workers 运行时）

| 坑 | 修法 |
|---|---|
| 未声明 env var 抛 AttributeError（非 JS undefined） | `getattr(env, name, None)` 防御式读取 + vars 补声明 |
| `js.*` Web API 传 Python dict → FFI "not of type 'Sequence'" 致命崩溃 | 一律用 `workers` SDK（Response/fetch） |
| `js setTimeout` + Python 回调 → Pyodide 致命崩溃 | `asyncio.wait_for` 超时 |
| handler 注册 10068 | `class Default(WorkerEntrypoint)` 入口类风格 |
| 模块解析相对入口目录 | core 同步到 `src/core/` |

## 敏感信息清单（保持私有）

- `config/data/proxy_provider.yaml` — 订阅 URL 与 token
- `config/template/clash_config.yaml.j2` — mihomo 控制面 secret（模板默认值）
- `output/*.yaml`、`cloudflare/.../assets/` — 生成产物（已 gitignore）
- git 历史中可能残留已废弃凭据（如旧 GIST_TOKEN），请及时吊销

## 文档

- [doc/ai/README.md](doc/ai/README.md) — 当前文档与历史草稿索引
- [doc/ai/ARCHITECTURE.md](doc/ai/ARCHITECTURE.md) — 架构与决策记录
- [doc/ai/JINJA2_GUIDE.md](doc/ai/JINJA2_GUIDE.md) — Jinja2 使用指南（三步走规律）
- [doc/ai/BUSINESS_EXAMPLE.md](doc/ai/BUSINESS_EXAMPLE.md) — 业务数据文件规范
- [doc/ai/WORKER_PITFALLS.md](doc/ai/WORKER_PITFALLS.md) — Python Workers 排坑记录
- [doc/ai/MEMORY.md](doc/ai/MEMORY.md) — 项目现状与历史决策索引

## License

非商业使用。详见 [LICENSE](LICENSE)。
