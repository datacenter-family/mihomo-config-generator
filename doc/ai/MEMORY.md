# 项目记忆存档

> 2026-09-16 更新：单模板重构实施完毕后整体刷新（大事记/状态快照/关键约定）。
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

## 当前状态快照

- **生成**：`scripts/mihomo-gen generate`（默认全平台，`-p` 指定集合，`--skip-provider-check` 离线）→ `output/<platform>.yaml` + `traffic.json`；`validate` / `list` 子命令。
- **配置体系**：settings.yaml 五键——template（唯一模板）+ data（数据位置列表）+ data_merge（同键合并语义：list 拼接/map 合并/其余覆盖）+ output + user_agents。数据文件全部纯 YAML（不渲染）。
- **优先级链**：平台 > group = provider > 模板。平台覆盖写 platform.yaml 平台段（深合并进 clash-config）；组字段经模板 `group_overrides` 钩子——静态值 `type: select` 或条件开关 `auto-select: true`（android 在用：url-test 组 → select，其余不动）。
- **数据键名**：`proxy-groups`/`rule-providers`/`proxy-providers`/`rules` 复数，与 mihomo 输出段名一致（proxy-groups 为正确键名，勿改单数）。
- **业务**：`config/data/proxy_group/<NN>-<id>.yaml` 一个业务一个文件（00-base 基础组 + 11 业务）；停用 = 改名离开 `*.yaml`（如 `.yaml.disabled`）；porn 已并入 20-drive。
- **组格式**：主组排第一 fallback + include-all 三 false；叶组 url-test + `__` 前缀；规则逗号字符串第三条直接写组名。
- **provider**：全部在 config/data/proxy_provider.yaml（liangxinyun 需 clash-verge UA 头、riolu 有 proxy-name 16 条正则）；kuliyun 订阅已死（空响应，自动排除）。
- **部署**：workflow 单任务（生成 → sync_worker.sh → wrangler deploy），定时每天 6:00 北京时间；secrets 仅 CLOUDFLARE_API_TOKEN。
- **worker**：入口类 + 静态资源 + workers SDK；流量实时优先、traffic.json 兜底（含 summary 整体兜底）；debug=1 透出详情与 traceback。
- **敏感信息**：订阅 token（config/data/proxy_provider.yaml）、mihomo secret（模板默认值）——私有仓库前提；旧 GIST_TOKEN 在 git 历史中，需吊销。
- **测试**：冒烟测试 tests/worker_smoke/（桩模拟运行时全流程）；generator 侧无单测（生成+validate 全绿为准）。

## 关键约定（速查）

- 业务数据文件三段：`proxy-groups`（主组第一）+ `rule-providers`（与输出段同名键）+ `rules`（逗号字符串、组名内联）。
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
