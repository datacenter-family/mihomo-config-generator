"""动态组的公开配置行为回归测试。"""

import copy
import unittest

from dynamic_groups import compile_dynamic_groups
from loader import LoadError


MATCHERS = {
    "qualities": {
        "high": {"abbr": "HI", "name": "高质量", "order": 1, "regexp": "(?i)IEPL"},
        "standard": {"abbr": "STD", "name": "标准", "order": 2, "regexp": "(?i)BGP"},
        "low": {"abbr": "LOW", "name": "备用", "order": 3, "default": True},
    },
    "regions": {
        "hk": {"abbr": "HK", "name": "香港", "order": 1, "regexp": "(?i)香港"},
        "us": {"abbr": "US", "name": "美国", "order": 2, "regexp": "(?i)美国"},
    },
}


def source_groups():
    return [{
        "name": "· DEMO · AUTO · 自动",
        "type": "fallback",
        "proxies": [],
        "include-all": False,
        "include-all-providers": False,
        "include-all-proxies": False,
        "x-dynamic-proxies": {
            "dimensions": [
                {
                    "matcher": "qualities", "as": "quality",
                    "name-template": "· DEMO · {quality_abbr} · {quality_name}线路",
                    "generated-group": {"type": "fallback"},
                },
                {
                    "matcher": "regions", "as": "region",
                    "include": ["us"],
                    "name-template": "· DEMO · {quality_abbr} · {region_abbr} · {region_name}",
                    "generated-group": {"type": "url-test"},
                },
            ],
        },
    }]


class DynamicGroupsTest(unittest.TestCase):
    def setUp(self):
        self.nodes = ["美国 IEPL", "美国 BGP", "美国 普通", "香港 IEPL", "未知 IEPL"]

    def test_flatten_defaults_to_direct_leaf_references(self):
        result = compile_dynamic_groups(source_groups(), MATCHERS, self.nodes)
        self.assertEqual(result[0]["proxies"], [
            "· DEMO · HI · US · 美国",
            "· DEMO · STD · US · 美国",
            "· DEMO · LOW · US · 美国",
        ])
        self.assertTrue(all(group["type"] == "url-test" for group in result[1:]))
        self.assertTrue(all("x-level" not in group for group in result))

    def test_flatten_false_keeps_quality_fallbacks(self):
        groups = source_groups()
        groups[0]["x-dynamic-proxies"]["flatten"] = False
        result = compile_dynamic_groups(groups, MATCHERS, self.nodes)
        by_name = {group["name"]: group for group in result}
        self.assertEqual(result[0]["proxies"], [
            "· DEMO · HI · 高质量线路",
            "· DEMO · STD · 标准线路",
            "· DEMO · LOW · 备用线路",
        ])
        for abbr, name in zip(("HI", "STD", "LOW"), result[0]["proxies"]):
            self.assertEqual(by_name[name]["type"], "fallback")
            self.assertEqual(by_name[name]["proxies"], [f"· DEMO · {abbr} · US · 美国"])

    def test_flatten_requires_boolean(self):
        groups = source_groups()
        groups[0]["x-dynamic-proxies"]["flatten"] = "false"
        with self.assertRaisesRegex(LoadError, "flatten 必须为布尔值"):
            compile_dynamic_groups(groups, MATCHERS, self.nodes)

    def test_overlapping_qualities_are_both_emitted(self):
        result = compile_dynamic_groups(source_groups(), MATCHERS, ["美国 IEPL BGP"])
        self.assertEqual(result[0]["proxies"], [
            "· DEMO · HI · US · 美国",
            "· DEMO · STD · US · 美国",
        ])

    def test_empty_dynamic_group_and_parent_reference_are_removed(self):
        groups = [{
            "name": "DEMO",
            "type": "select",
            "proxies": ["· DEMO · AUTO · 自动", "MANUAL"],
        }, *source_groups(), {
            "name": "MANUAL",
            "type": "select",
            "include-all": True,
        }]
        result = compile_dynamic_groups(groups, MATCHERS, ["香港 IEPL"])
        by_name = {group["name"]: group for group in result}
        self.assertNotIn("· DEMO · AUTO · 自动", by_name)
        self.assertEqual(by_name["DEMO"]["proxies"], ["MANUAL"])

    def test_empty_cleanup_applies_to_each_business_independently(self):
        available_auto = source_groups()[0]
        empty_auto = copy.deepcopy(available_auto)
        empty_auto["name"] = "· OTHER · AUTO · 自动"
        empty_auto["x-dynamic-proxies"]["dimensions"][0]["name-template"] = (
            "· OTHER · {quality_abbr} · {quality_name}线路"
        )
        region = empty_auto["x-dynamic-proxies"]["dimensions"][1]
        region["include"] = ["hk"]
        region["name-template"] = "· OTHER · {quality_abbr} · {region_abbr} · {region_name}"
        groups = [
            {"name": "DEMO", "type": "select", "proxies": [available_auto["name"], "MANUAL"]},
            available_auto,
            {"name": "OTHER", "type": "select", "proxies": [empty_auto["name"], "MANUAL"]},
            empty_auto,
            {"name": "MANUAL", "type": "select", "include-all": True},
        ]

        result = compile_dynamic_groups(groups, MATCHERS, ["美国 IEPL"])
        by_name = {group["name"]: group for group in result}
        self.assertIn("· DEMO · AUTO · 自动", by_name)
        self.assertNotIn("· OTHER · AUTO · 自动", by_name)
        self.assertEqual(by_name["OTHER"]["proxies"], ["MANUAL"])

    def test_incomplete_discovery_keeps_auto_on_all_providers(self):
        result = compile_dynamic_groups(
            source_groups(), MATCHERS, [], discovery_complete=False,
            fallback_providers=["airport-a", "airport-b"],
        )
        by_name = {group["name"]: group for group in result}
        auto = by_name["· DEMO · AUTO · 自动"]
        self.assertEqual(auto["proxies"], [])
        self.assertEqual(auto["use"], ["airport-a", "airport-b"])
        self.assertEqual(len(result), 1)


if __name__ == "__main__":
    unittest.main()
