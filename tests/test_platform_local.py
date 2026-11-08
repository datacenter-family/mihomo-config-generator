"""平台局部节点、策略组和前置规则的隔离行为。"""

import unittest

import yaml

from aggregator import validate_output
from context import build_context
from loader import template_env


class PlatformLocalTest(unittest.TestCase):
    def test_easyconnect_is_only_in_macos_context(self):
        macos = build_context("macos", check_provider_urls=False)["settings"]
        windows = build_context("windows", check_provider_urls=False)["settings"]

        macos_proxies = {proxy["name"] for proxy in macos["clash-config"]["proxies"]}
        windows_proxies = {
            proxy["name"] for proxy in windows["clash-config"].get("proxies", [])
        }
        self.assertIn("🏢 EASYCONNECT", macos_proxies)
        self.assertNotIn("🏢 EASYCONNECT", windows_proxies)

        macos_groups = {group["name"] for group in macos["proxy-groups"]}
        windows_groups = {group["name"] for group in windows["proxy-groups"]}
        self.assertIn("🏢 CORP · 公司内网", macos_groups)
        self.assertNotIn("🏢 CORP · 公司内网", windows_groups)
        self.assertEqual(
            macos["proxy-groups"][-1]["name"],
            "🏢 CORP · 公司内网",
        )

        self.assertEqual(
            macos["rules"][:2],
            [
                "DOMAIN,vpn.aspirecn.com,DIRECT",
                "DOMAIN-KEYWORD,aspirecn,🏢 CORP · 公司内网",
            ],
        )
        self.assertIn(
            "DOMAIN-KEYWORD,aspirecn,🏢 CORP · 公司内网",
            macos["rules"],
        )
        self.assertNotIn(
            "DOMAIN-KEYWORD,aspirecn,🏢 CORP · 公司内网",
            windows["rules"],
        )

    def test_unicode_local_proxy_reference_survives_rendering(self):
        context = build_context("macos", check_provider_urls=False)["settings"]
        rendered = template_env().get_template(
            "config/template/clash_config.yaml.j2"
        ).render(settings=context)
        doc = yaml.safe_load(rendered)

        self.assertEqual(doc["proxies"][0]["name"], "🏢 EASYCONNECT")
        self.assertEqual(validate_output(doc, "macos.yaml"), [])


if __name__ == "__main__":
    unittest.main()
