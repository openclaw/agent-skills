from __future__ import annotations

import json
import struct
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent
NAME = "openclaw-agent-skills"
ICON = "./assets/openclaw.png"


def read_json(path: str) -> dict:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


class MarketplaceTest(unittest.TestCase):
    def test_marketplaces_point_to_the_same_root_skill_package(self) -> None:
        codex = read_json(".agents/plugins/marketplace.json")
        claude = read_json(".claude-plugin/marketplace.json")
        for marketplace, source in ((codex, {"source": "local", "path": "./"}), (claude, ".")):
            with self.subTest(source=source):
                self.assertEqual(marketplace["name"], NAME)
                self.assertEqual(len(marketplace["plugins"]), 1)
                entry = marketplace["plugins"][0]
                self.assertEqual(entry["name"], NAME)
                self.assertEqual(entry["source"], source)

    def test_plugin_metadata_matches_the_catalog_release(self) -> None:
        version = (ROOT / ".release-version").read_text(encoding="utf-8").strip()
        codex = read_json("plugin.json")
        claude = read_json(".claude-plugin/plugin.json")
        for plugin in (codex, claude):
            self.assertEqual(plugin["name"], NAME)
            self.assertEqual(plugin["version"], version)
        self.assertEqual(codex["description"], claude["description"])
        self.assertEqual(codex["author"], claude["author"])
        interface = codex["extensions"]["com.openai"]["interface"]
        self.assertTrue(0 < len(interface["shortDescription"]) <= 30)
        self.assertTrue(interface["longDescription"].strip())

    def test_marketplace_icons_reference_the_packaged_brand_asset(self) -> None:
        interface = read_json("plugin.json")["extensions"]["com.openai"]["interface"]
        self.assertEqual(interface["logo"], ICON)
        self.assertEqual(interface["composerIcon"], ICON)
        self.assertEqual(read_json(".claude-plugin/plugin.json")["icon"], ICON)

        image = (ROOT / ICON).read_bytes()
        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"))
        width, height = struct.unpack(">II", image[16:24])
        self.assertEqual(width, height)
        self.assertTrue(48 <= width <= 4096)
        self.assertLessEqual(len(image), 5 * 1024 * 1024)
        self.assertEqual(image[25], 2)

    def test_skills_package_the_shared_icon_and_local_source_link(self) -> None:
        expected = (ROOT / ICON).read_bytes()
        for skill in (ROOT / "skills").glob("*/SKILL.md"):
            with self.subTest(skill=skill.parent.name):
                metadata = yaml.safe_load((skill.parent / "agents/openai.yaml").read_text(encoding="utf-8"))
                self.assertEqual(metadata["interface"]["icon_small"], "./assets/icon.png")
                self.assertEqual(metadata["interface"]["icon_large"], "./assets/icon.png")
                portable = skill.parent / "assets/icon.png"
                self.assertTrue(portable.is_file() and not portable.is_symlink())
                self.assertEqual(portable.read_bytes(), expected)
                link = portable.with_name("openclaw.png")
                if link.is_symlink():
                    self.assertEqual(link.readlink(), Path("icon.png"))
                    self.assertEqual(link.read_bytes(), expected)
                else:
                    self.assertEqual(link.read_bytes(), b"icon.png")

    def test_skills_sh_groups_list_the_exact_public_skill_set(self) -> None:
        expected = [skill.parent.name for skill in (ROOT / "skills").glob("*/SKILL.md")]
        self.assertTrue(expected)
        groups = read_json("skills.sh.json")["groupings"]
        self.assertCountEqual([name for group in groups for name in group["skills"]], expected)

    def test_tool_owned_skill_paths_hold_only_their_redirects(self) -> None:
        for name in ("beam", "crabbox"):
            with self.subTest(skill=name):
                redirect = ROOT / "skills" / name
                self.assertEqual({path.name for path in redirect.iterdir()}, {"README.md"})


if __name__ == "__main__":
    unittest.main()
