"""最终配置的锚点去重必须保持解析结果完全一致。"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yaml

from loader import LoadError
from main import _generate_one
from yaml_anchors import compact_group_regexes


class YamlAnchorsTest(unittest.TestCase):
    def test_reuses_only_long_repeated_group_regexes(self):
        regex = "(?i)(" + "HongKong|香港|HK|" * 9 + "US)"
        original = (
            f"proxy-providers:\n  airport:\n    filter: '{regex}'\n"
            "proxy-groups:\n"
            f"  - name: one\n    filter: '{regex}'\n"
            f"    exclude-filter: '{regex}'\n"
            f"  - name: two\n    filter: '{regex}'\n"
            "rules:\n  - MATCH,one\n"
        )
        compacted = compact_group_regexes(original)
        self.assertEqual(yaml.safe_load(original), yaml.safe_load(compacted))
        self.assertEqual(compacted.count("&mihomo_regex_1"), 1)
        self.assertEqual(compacted.count("*mihomo_regex_1"), 2)
        self.assertIn(f"    filter: '{regex}'\nproxy-groups:", compacted)
        self.assertLess(len(compacted), len(original))

    def test_preserves_existing_anchor_names_and_unrelated_text(self):
        regex = "(?i)(" + "IEPL|IPLC|" * 12 + "US)"
        original = (
            "existing: &mihomo_regex_1 value\n"
            "proxy-groups:\n"
            f"  - name: one\n    filter: '{regex}'\n"
            f"  - name: two\n    exclude-filter: '{regex}'\n"
        )
        compacted = compact_group_regexes(original)
        self.assertIn("&mihomo_regex_2", compacted)
        self.assertIn("*mihomo_regex_2", compacted)
        self.assertEqual(yaml.safe_load(original), yaml.safe_load(compacted))

    def test_unique_long_value_gets_anchor_but_short_values_do_not(self):
        regex = "(?i)(" + "IEPL|IPLC|" * 12 + "US)"
        original = (
            "proxy-groups:\n"
            f"  - name: one\n    filter: '{regex}'\n"
            "  - name: two\n    filter: 'HK'\n"
        )
        compacted = compact_group_regexes(original)
        self.assertEqual(yaml.safe_load(original), yaml.safe_load(compacted))
        self.assertIn("filter: &mihomo_regex_1", compacted)
        self.assertNotIn("*mihomo_regex_1", compacted)
        self.assertIn("filter: 'HK'", compacted)

    def test_mismatch_never_overwrites_existing_versions(self):
        class Template:
            def render(self, **kwargs):
                return "proxy-groups:\n  - name: original\n"

        class Environment:
            def get_template(self, path):
                return Template()

        with TemporaryDirectory() as folder:
            output_dir = Path(folder)
            raw = output_dir / "macos.yaml"
            anchor = output_dir / "macos.anchor.yaml"
            raw.write_text("old raw")
            anchor.write_text("old anchor")
            with patch("main.build_context", return_value={"settings": {}, "traffic_comment": "# test"}), \
                 patch("main.template_env", return_value=Environment()), \
                 patch("main.compact_group_regexes", return_value="proxy-groups:\n  - name: changed\n"):
                with self.assertRaisesRegex(LoadError, "改变了 YAML 内容"):
                    _generate_one(output_dir, "macos", {"template": "test"})
            self.assertEqual(raw.read_text(), "old raw")
            self.assertEqual(anchor.read_text(), "old anchor")


if __name__ == "__main__":
    unittest.main()
