# Python Workers 运行时排坑记录

> 2026-09-15 实战总结。Cloudflare Python Workers（Pyodide + V8，open beta）的每个坑都消耗过至少一次部署往返。

## 1. 兼容性标志

```jsonc
"compatibility_flags": ["python_workers"],
```

- 缺失 `python_workers` → wrangler 忽略 .py 的 `main`，报 `Missing entry-point`
- 顶层 `on_fetch` 是旧风格，2025-08-14 起默认要求入口类，否则报 `10068 no registered event handlers`。**用入口类**：

```python
from workers import WorkerEntrypoint

class Default(WorkerEntrypoint):
    async def fetch(self, request):
        return await _handle(request, self.env)   # env 经 self.env
```

## 2. 模块解析相对入口目录

`import core` 的解析路径是**入口文件所在目录**（src/），不是 worker 项目根。core 必须同步到 `src/core/`。`--dry-run` 不校验 Python 模块打包，`--dry-run --outdir` 可以看打包产物。

## 3. 未声明的 env var 抛 AttributeError

workers 的 Python env 封装对**未声明的变量直接抛异常**（不是 JS 的 undefined）。可选变量一律：

```python
raw = getattr(env, "SUBSCRIPTION_SOURCES", None)   # 而不是 env.SUBSCRIPTION_SOURCES
```

同时把可选变量在 wrangler vars 里补声明（空字符串）。

## 4. js.* Web API + Python 容器 → Pyodide 致命崩溃

**最大的坑**。`js.Response.new(...)`、`js.fetch(...)` 直接传 Python dict/list 时，FFI 转 WebIDL 失败：

```
TypeError: Incorrect type: the provided value is not of type 'Sequence'.
Pyodide has suffered a fatal error.
```

**一律用 workers SDK**（它负责 Python ↔ JS 转换）：

```python
from workers import Response, fetch

Response(body, status=200, headers={"Content-Type": "text/yaml"})   # 构造器收 Python dict
await fetch(url, headers={"User-Agent": ua})                        # kwargs 形式
```

## 5. js setTimeout + Python 回调 → 致命崩溃

`setTimeout(lambda: controller.abort(), ms)` 的 Python 回调在 JS 定时器上下文触发时整个 isolate 崩溃。超时用纯 Python 层：

```python
import asyncio

async def fetch_with_timeout(fetch_fn, url, timeout_s):
    try:
        return await asyncio.wait_for(fetch_fn(url), timeout_s)
    except TimeoutError:
        return None    # 放弃等待；底层请求可能继续但不阻塞
```

## 6. 面板封 Cloudflare 出口 IP

部分订阅面板（如良心云）对 CF 机房 IP 返回 403——worker 服务端实时拉流量被拒（**节点下载不受影响**，那是客户端直连）。方案：生成时把流量写入 traffic.json 随静态资源部署，worker 实时失败按订阅兜底、全失败用快照 summary。

## 7. 其他

- `asyncio` 在函数内局部 import 会让整个函数作用域视为局部变量 → 非 debug 路径 `UnboundLocalError`。模块级 import。
- Smart Placement 与 `run_worker_first + assets` 冲突（拉远静态 CDN 距离）→ 不用 Smart Placement。
- wrangler 保持最新（Python Workers 是 open beta）；workflow 部署前 `npm ci` 确保用仓库版本而非系统旧版。
- 本地冒烟测试：`tests/worker_smoke/`（js/workers 模块桩 + 完整请求流程），改逻辑先跑它，避免部署往返。
