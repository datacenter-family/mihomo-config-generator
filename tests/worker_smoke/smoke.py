"""本地冒烟测试：完整跑一遍 /macos/ 请求流程。"""
import asyncio, sys, types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # js/workers 桩  # js/workers 桩
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "cloudflare/worker/cf-clash-config/src"))  # entry + core  # entry + core

import entry

CONFIG = (Path(__file__).parent.parent.parent / "cloudflare/worker/cf-clash-config/assets/macos.yaml").read_text()
CONFIG_ANCHOR = "# 锚点版测试文件\n" + CONFIG

class FakeRequest:
    url = "https://clash-config.zxce.org/macos/"
    method = "GET"
    path = "/macos/"

class FakeRequestAnchors:
    url = "https://clash-config.zxce.org/macos/?anchors=1"
    method = "GET"

class FakeRequestAnchorsDebug:
    url = "https://clash-config.zxce.org/macos/?debug=1&anchors=1"
    method = "GET"

class FakeEnv:
    def __init__(self, d):
        self._d = d
        self.requested_assets = []
        self.ASSETS = types.SimpleNamespace()
        self.ASSETS.fetch = self._assets_fetch
    async def _assets_fetch(self, url):
        self.requested_assets.append(url)
        class R:
            ok = True
            status = 200
            async def text(self):
                return CONFIG_ANCHOR if url.endswith("/macos.anchor.yaml") else CONFIG
        return R()
    def __getattr__(self, name):
        if name in self._d:
            return self._d[name]
        raise AttributeError(name)

env = FakeEnv({
    "USER_AGENTS": "clash-verge/v2.0.0,mihomo/1.19.18",
    "CONFIG_CACHE_TTL_S": "60",
    "TRAFFIC_CACHE_TTL_S": "300",
    "TRAFFIC_TIMEOUT_S": "5",
    "TRAFFIC_CONCURRENCY": "5",
    "PROFILE_UPDATE_INTERVAL_HOURS": "1",
    "DEFAULT_PLATFORM": "",
    "SUBSCRIPTION_SOURCES": "",
})

worker = entry.Default()
worker._env = env

resp = asyncio.run(worker.fetch(FakeRequest()))
print("status:", resp.status)
print("body 前 40 字符:", repr(resp.body[:40]))
print("headers:", resp.headers)
assert resp.status == 200
assert resp.body == CONFIG
assert "Subscription-Userinfo" in resp.headers
assert "upload=200" in resp.headers["Subscription-Userinfo"]  # 100+100
assert "total=2000" in resp.headers["Subscription-Userinfo"]  # 1000+1000
assert "expire=1700000000" in resp.headers["Subscription-Userinfo"]
assert any(url.endswith("/macos.yaml") for url in env.requested_assets)
anchor_resp = asyncio.run(worker.fetch(FakeRequestAnchors()))
assert anchor_resp.status == 200
assert anchor_resp.body == CONFIG_ANCHOR
assert anchor_resp.headers["Content-Disposition"].endswith("clash-macos.anchor.yaml")
assert any(url.endswith("/macos.anchor.yaml") for url in env.requested_assets)
debug_resp = asyncio.run(worker.fetch(FakeRequestAnchorsDebug()))
assert '"assetPath": "/macos.anchor.yaml"' in debug_resp.body
class FakeEnvNoAnchor(FakeEnv):
    async def _assets_fetch(self, url):
        if url.endswith("/linux.anchor.yaml"):
            return types.SimpleNamespace(ok=False)
        return await super()._assets_fetch(url)

missing_worker = entry.Default()
missing_worker._env = FakeEnvNoAnchor(env._d)
missing_request = types.SimpleNamespace(url="https://clash-config.zxce.org/linux/?anchors=1", method="GET")
missing_resp = asyncio.run(missing_worker.fetch(missing_request))
assert missing_resp.status == 404
assert "/linux.anchor.yaml" in missing_resp.body
print("✓ 冒烟测试全部通过（配置返回 + 流量汇总头）")

# ---- 异常路径验证 ----
# 用未缓存的平台（macos 已被前面正常测试写入模块级缓存）
class FakeRequestNoDebug:
    url = "https://clash-config.zxce.org/windows/"
    method = "GET"

class FakeRequestDebug:
    url = "https://clash-config.zxce.org/windows/?debug=1"
    method = "GET"

class FakeEnvBroken(FakeEnv):
    def __init__(self, d): super().__init__(d)
    async def _assets_fetch(self, url):
        raise RuntimeError("模拟内部错误")

broken = FakeEnvBroken({
    "USER_AGENTS": "clash-verge/v2.0.0",
    "CONFIG_CACHE_TTL_S": "60",
    "TRAFFIC_CACHE_TTL_S": "300",
    "TRAFFIC_TIMEOUT_S": "5",
    "TRAFFIC_CONCURRENCY": "5",
    "PROFILE_UPDATE_INTERVAL_HOURS": "1",
    "DEFAULT_PLATFORM": "",
    "SUBSCRIPTION_SOURCES": "",
})

# 无 debug：通用 500，不暴露异常
w2 = entry.Default(); w2._env = broken
r2 = asyncio.run(w2.fetch(FakeRequestNoDebug()))
assert r2.status == 500
assert "模拟内部错误" not in r2.body
assert "Traceback" not in r2.body
print("✓ 无 debug：通用 500，无异常细节")

# 有 debug：返回完整 traceback
w3 = entry.Default(); w3._env = broken
r3 = asyncio.run(w3.fetch(FakeRequestDebug()))
assert r3.status == 500
assert "模拟内部错误" in r3.body
assert "Traceback" in r3.body
print("✓ 有 debug：返回完整 traceback")
