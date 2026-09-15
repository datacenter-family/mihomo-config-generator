"""workers 模块桩。"""

class WorkerEntrypoint:
    @property
    def env(self): return getattr(self, "_env")

# workers SDK 桩：正确处理 Python dict（与 js 桩的关键区别）
def _conv(value):
    return value

class Response:
    def __init__(self, body="", status=200, headers=None):
        self.body = body
        self.status = status
        self.headers = headers or {}

async def fetch(url, headers=None):
    import js  # 复用 js 桩的网络模拟
    return await js.fetch(url, {"headers": headers or {}})
