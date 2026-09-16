"""动态组的公开配置行为回归测试。"""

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


if __name__ == "__main__":
    unittest.main()
