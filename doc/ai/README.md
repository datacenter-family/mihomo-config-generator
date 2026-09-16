# 项目文档索引

维护当前配置时，先看 [ARCHITECTURE.md](ARCHITECTURE.md) 了解生成管线，再看 [BUSINESS_EXAMPLE.md](BUSINESS_EXAMPLE.md) 修改业务组；Jinja2 字段写法见 [JINJA2_GUIDE.md](JINJA2_GUIDE.md)，Worker 运行问题见 [WORKER_PITFALLS.md](WORKER_PITFALLS.md)。[MEMORY.md](MEMORY.md) 保存决策脉络，其中的订阅节点数和生成耗时仅是当时的测试记录。

[JINJA2_GENERATOR_DESIGN.md](JINJA2_GENERATOR_DESIGN.md) 和 [TEMPLATE_REFACTOR_PLAN.md](TEMPLATE_REFACTOR_PLAN.md) 是实施前的设计草稿，保留供溯源；其中的路径、组名和配置结构不能作为现行用法。

当前配置的权威来源是 `config/settings.yaml`、`config/data/`、`config/matcher/` 和唯一模板 `config/template/clash_config.yaml.j2`。业务组以 `config/data/proxy_group/01-ai.yaml` 为示例，生成期扩展字段 `x-dynamic-proxies` 由 `dynamic_groups.py` 编译。
