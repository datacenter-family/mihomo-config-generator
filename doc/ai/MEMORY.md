# 项目记忆存档

> 2026-09-16 更新：单模板重构与动态 matcher 业务组树实施完毕后整体刷新。
> 覆盖 2026-09-13 ~ 09-16 全部会话的持久化知识；过期内容标注为「历史」。

## 用户与工作方式（feedback）

- **迭代风格**：用户会直接手改配置文件并说「按照我修改之后的为准」——发现配置与预期不符时，先读当前文件再下结论，**用户的手改版本永远优先**。
- **强原则（多次强调）**：代码与数据分离——代码只「读取、组装、渲染」，不硬编码字段名/默认值/路径；配置随时可改而代码不动。
- **设计习惯**：先「只设计」讨论，确认后才编码；中途可能大转弯（如 gist 方案三度变化：单 gist → 每平台 gist → 全静态）。
- **语言**：中文交流；文档也中文。
- **部署环境**：本地 macOS 走代理网络（wrangler 需 `env -u https_proxy ...`）；CI 在 GitHub Actions。

## 项目大事记（2026-09-13 ~ 16）

| 日期 | 里程碑 |
|---|---|
| 09-13 | 确定重构方向：暂停 web、转 CLI；Python + Jinja2 直生成 |
| 09-14 | Go 代码干净删除；115 个规则文件全部迁移为 11 个业务目录；对拍等价验证 |
| 09-14 | 业务目录结构三轮迭代定稿（锚点式组文件、`${proxy_group_name}` 引用、`__` 叶组前缀） |
| 09-14 | settings 单一入口 + 根目录约定化；平台化（模板默认值 + platforms/*.yaml） |
| 09-15 | provider 可用性检查（三种订阅格式、UA 回退）；流量注释头 + traffic.json 快照 |
| 09-15 | Cloudflare 全静态部署定稿（gist 彻底移除）；Python Worker 七坑排完；线上可用 |
| 09-16 | **单模板重构实施完毕**：一个模板 + 纯数据渲染；锚点/sections/`${}` 全部退役 |
| 09-16 | 收尾：master 全部历史压成单提交；provider proxy-name 模板默认三条；settings 注释重写 |
| 09-16 | 新增 qualities/regions matcher；订阅节点按“质量→地区”生成 AUTO fallback 组树，MANUAL 保留全手动选择 |
| 09-16 | AI、STREAM、DRIVE、DEV、SEARCH、VOICE、FINANCE、TIKTOK、TOR、GENERAL 统一动态结构；STREAM/TIKTOK 用 `filter-append` 扩展 HI |
| 09-16 | 生成性能修复：provider 查询和 matcher 组树编译提升到平台循环外；节点在每个 matcher 维度只分类一次 |
| 09-16 | 锚点压缩：渲染后自动收敛 proxy-groups 重复长正则（787 KB → 407 KB，-48.3%）；解析对拍不一致即中止；五平台内核 `-t` 通过 |
| 09-17 | 传输压缩上线：CF Compression Rule（Media Type=text）使线上订阅响应 496 KB → 27.6 KB（-94%）；无解压能力的客户端自动回退原文 |

## 当前状态快照

- **生成**：`scripts/mihomo-gen generate`（默认全平台，`-p` 指定集合，`--skip-provider-check` 离线）→ 每平台的原始 `output/<platform>.yaml`、锚点 `output/<platform>.anchor.yaml`，以及 `traffic.json`；`validate` / `list` 子命令。渲染后经 yaml_anchors 设置锚点（见关键约定），两版解析对拍、校验后分别通过临时文件原子替换。
- **配置体系**：settings.yaml 入口包含 template、matchers、data、data_merge、output、user_agents。`matchers` 当前注册 `config/matcher/qualities.yaml` 与 `regions.yaml`；数据文件全部纯 YAML（不渲染）。
- **优先级链**：平台 > group = provider > 模板。平台覆盖写 platform.yaml 平台段（深合并进 clash-config）；组字段经模板 `group_overrides` 钩子——静态值 `type: select` 或条件开关 `auto-select: true`（android 在用：url-test 组 → select，其余不动）。
- **数据键名**：`proxy-groups`/`rule-providers`/`proxy-providers`/`rules` 复数，与 mihomo 输出段名一致（proxy-groups 为正确键名，勿改单数）。
- **业务**：`config/data/proxy_group/<NN>-<id>.yaml` 一个业务一个文件（00-base 基础组 + 10 业务）；停用 = 改名离开 `*.yaml`（如 `.yaml.disabled`）；porn 规则目前并入 20-drive。
- **组格式**：业务主组为 select，固定引用 AUTO/MANUAL；AUTO 为 fallback，生成器按 qualities→regions 发现地区 url-test。`x-dynamic-proxies.flatten` 默认 true，AUTO 直接引用叶组；设为 false 时展开质量 fallback 中间层。VOICE 的 AUTO 地区仅允许 US/CA，MANUAL 仍可选择全部节点。
- **动态发现**：provider 检查成功时同步提取节点名；`dynamic_groups.py` 在内存副本中编译 `x-dynamic-proxies`，只生成有节点的质量/地区组合。`--skip-provider-check` 没有节点发现数据，因此只验证静态结构和模板渲染，不会展开地区组。
- **生成复用**：`cmd_generate` 在平台循环前调用一次 `probe_provider_results` 和一次 `prepare_runtime`。五个平台共享 provider 结果、节点列表、流量快照和已展开组树；`build_context` 只处理平台覆盖。120 秒 provider 缓存保留为底层防护。
- **matcher 语义**：quality 与 region 都允许多重命中，`order` 仅决定输出顺序；质量未命中时进入 `default: true` 的 LOW，地区无默认桶，未识别地区不进入 AUTO、但 MANUAL 仍可选。默认桶 `regexp` 不参与分类。维度之间为 AND，RE2 不支持 lookahead，因此生成器用所有顺序排列编译无顺序交集，最多四个 AND 条件。
- **地区分配**：用户确认允许遗漏无地区标签节点，故移除 `regions.other`，并取消动态维度必须有默认桶的校验。非默认叶组允许质量/地区重叠，只有默认桶排除全部非默认规则。合成测试：`香港 IEPL BGP` 同时进入 HI/HK 和 STD/HK；`香港 台湾 IEPL` 同时进入 HI/HK 和 HI/TW。此前无 OTHER 版本真实订阅测试读取 104 节点，五平台生成与校验通过；当时 macOS 285 组、0 个 OTHER 组，MANUAL 仍启用全部 provider。
- **业务扩展**：`overrides.<bucket>.filter-append` 与该桶原 `regexp` 使用 OR 合并，只作用于当前业务临时 matcher。STREAM 和 TIKTOK 扩展 high：业务标签、全局高质量标签任一命中即可进入 HI；有效 HI 也用于默认 LOW 桶排除，STD 可与 HI 重叠。
- **provider**：全部在 config/data/proxy_provider.yaml（liangxinyun 需 clash-verge UA 头、riolu 有 proxy-name 16 条正则）；kuliyun 订阅已死（空响应，自动排除）。
- **部署**：workflow 单任务（生成 → sync_worker.sh → wrangler deploy），定时每天 6:00 北京时间；secrets 仅 CLOUDFLARE_API_TOKEN。
- **worker**：入口类 + 静态资源 + workers SDK；默认返回原始版，`?anchors=1` 返回锚点版，两版独立缓存；流量实时优先、traffic.json 兜底（含 summary 整体兜底）；debug=1 透出详情与 traceback。
- **敏感信息**：订阅 token（config/data/proxy_provider.yaml）、mihomo secret（模板默认值）——私有仓库前提；旧 GIST_TOKEN 在 git 历史中，需吊销。
- **测试**：冒烟测试 tests/worker_smoke/（桩模拟运行时全流程）；`tests/test_dynamic_groups.py` 覆盖 flatten 默认/关闭、重叠质量、类型校验；`tests/test_yaml_anchors.py` 覆盖锚点复用范围、已有锚点名避让、短值不处理；generator 侧用 generate+validate 检查输出。此前一次真实全平台测试读取 liangxinyun 57 + riolu 47 个节点，provider 探测 1 次、动态编译 1 次，五个平台均通过校验；节点数和组数随订阅变化。锚点版真实订阅五平台 787,127 → 406,600 字节，Mihomo 内核 `-t` 全部通过。

## 关键约定（速查）

- 业务数据文件三段：`proxy-groups`（主组第一）+ `rule-providers`（与输出段同名键）+ `rules`（逗号字符串、组名内联）。
- 动态业务统一以 `01-ai.yaml` 为模板；`00-base.yaml` 是基础设施组，不套用动态业务模板。修改业务拓扑前先重读当前 AI 文件，用户手改优先。
- `filter-append` 是 OR 追加，不是字符串前后顺序，也不是 AND；质量与地区两个 matcher 维度之间才是 AND。
- 性能约束：不要把 provider 探测或 `compile_dynamic_groups` 放回平台循环；同一维度先为每个节点分类一次并分桶，禁止按每个桶重复调用 `_classify()`。
- `generated-group` 只声明业务需要覆盖的字段，其他 Mihomo 字段继续由唯一模板提供默认值；`x-dynamic-proxies` 不得出现在最终输出。
- 锚点版单遍处理 proxy-groups 中 ≥80 字符的 filter/exclude-filter 标量：首现即加 `&mihomo_regex_N`，后续相同文本用别名；未被引用的锚点保留。锚点名自动避开已有 N；优化前后解析结果对拍不一致即中止生成（见 yaml_anchors.py）。
- 新平台差异三步走：platform.yaml 平台段加键 → 模板写表达式（带 default）→ 代码不动。
- 整块默认内容（带注释）用 `{% if %}…{% else %}…{% endif %}`；**else 绑定最近的未闭合块**——两层 if 想 else 属外层，先关内层或合并成 `{% if a is defined and a %}` 单层。
- StrictUndefined：模板变量不存在即报错；**条件里的缺键必须 `is defined` 守卫**（裸真值判断 `{% if d['x'] %}` 也抛错）；嵌套取键先 `{% set x = clash_config['某键'] | default({}) %}` 再取子键。
- Jinja2 过滤器：`yaml_inline`（单行标量，字符串自动单引号）、`yaml_block`（多行段）、`tojson`。
- core 共享 API：subscription.py（纯函数）+ traffic.py（探测聚合）；worker 经 sync_worker.sh 复制 core 到 src/core。

## 历史（已废弃，仅供溯源）

- **Go 时代**：yaml.Node 合并器（anchor 展开/`${}` 占位符/--concat/--merge-map/--no-emoji/--keep-comments）、gist 上传、CLI 脚本——全部删除。
- **web 计划**：Go API + React 前端（PROJECT_DESIGN.md）——暂停未实施。
- **中间方案**：每平台一个 gist、GIST_URL_MAP、KV 存储、`# TRAFFIC` 注释行兜底——评估后先后放弃（详见 ARCHITECTURE.md 决策记录）。
- **Downloads 侧的设计草稿**：`~/Downloads/mihomo_generator_design`（分层设计初稿）与 `~/Downloads/layer_dsl_example.yaml.md`（Layer DSL v1：dynamic_dimension / ordered_matcher / ordered_buckets / business_ordered_dimension / leaf 五类 Layer + 动态 Region 发现 + filter 编译语义）——灵感来源，未接入本仓库。
