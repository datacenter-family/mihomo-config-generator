"""js 模块桩：模拟 Pyodide 的 JS 互操作。"""

class Response:
    def __init__(self, body="", status=200, headers=None):
        self.body = body
        self.status = status
        self.headers = headers or {}

    @classmethod
    def new(cls, body="", status=200, headers=None):
        return cls(body, status, headers)

class _Headers:
    def __init__(self, data): self.data = data
    def get(self, k):
        for key, v in self.data.items():
            if key.lower() == k.lower(): return v
        return None

class _Resp:
    def __init__(self, status=200, body="", headers=None):
        self.status = status
        self.ok = 200 <= status < 300
        self.headers = _Headers(headers or {})
        self._body = body
    async def text(self): return self._body

SUBS = {
    "https://sub1.example.com/api": {"subscription-userinfo": "upload=100; download=200; total=1000; expire=1700000000"},
    "https://sub2.example.com/api": {"subscription-userinfo": "upload=50; download=50; total=500; expire=1700000000"},
}

async def fetch(url, init=None):
    headers = (init or {}).get("headers") or {}
    ua = headers.get("User-Agent", "")
    if url.startswith("https://"):
        # clash-verge UA 才返回流量头（模拟良心云面板行为）
        if "clash-verge" in ua:
            return _Resp(200, "", {"subscription-userinfo": "upload=100; download=200; total=1000; expire=1700000000"})
        return _Resp(200, "", {})
    return _Resp(404)

class Headers:
    def __init__(self, data=None): self.data = data or {}
    def get(self, k):
        for key, v in self.data.items():
            if key.lower() == k.lower(): return v
        return None
