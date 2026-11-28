from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest

from mhrsb.domain import PARTS, parse_problem, read_problem_data
from mhrsb.solver import solve


ROOT = Path(__file__).resolve().parents[1]
METHODS = ("exhaustive",) + tuple(
    method for method, module in (("cp-sat", "ortools"), ("milp", "scipy"))
    if importlib.util.find_spec(module) is not None
)


class CatalogTests(unittest.TestCase):
    def test_extracted_catalog(self):
        raw = read_problem_data(ROOT / "data" / "steam_inventory.json")
        problem = parse_problem(raw)
        self.assertEqual(len(problem.caps), 147)
        self.assertEqual(len(problem.decorations), 244)
        self.assertEqual([len(problem.armor[part]) for part in PARTS], [348, 308, 297, 303, 304])
        self.assertEqual(problem.caps["공격"], 7)
        jewels = {row["name"]: row for row in raw["decorations"]}
        self.assertEqual(jewels["공격주【2】"]["skills"], {"공격": 1})
        self.assertEqual(jewels["공격주Ⅱ【4】"]["skills"], {"공격": 2})
        primal = next(row for row in raw["armor"]["chest"] if row["name"] == "프라이멀메일")
        self.assertEqual(primal["slots"], [4, 4, 2])
        self.assertEqual(primal["skills"], {"혈기각성": 1, "연격": 1})

    def assert_search_status(self, raw, status):
        problem = parse_problem(raw)
        for method in METHODS:
            with self.subTest(method=method):
                self.assertEqual(solve(problem, method).status, status)

    def test_unchecked_gear_is_excluded_and_stock_survives_rechecking(self):
        raw = read_problem_data(ROOT / "examples" / "inventory.json")
        self.assert_search_status(raw, "optimal")
        for key, item in (
            ("armor", raw["armor"]["chest"][0]),
            ("talismans", raw["talismans"][0]),
            ("decorations", raw["decorations"][1]),
        ):
            with self.subTest(category=key):
                item["enabled"] = False
                self.assert_search_status(raw, "infeasible")
                item["enabled"] = True
                self.assert_search_status(raw, "optimal")
        self.assertEqual(raw["decorations"][1]["owned"], 1)

    def test_armor_sex_compatibility(self):
        raw = read_problem_data(ROOT / "examples" / "inventory.json")
        raw["armor"]["chest"][0]["sex"] = "male"
        raw["armor"]["arms"][0]["sex"] = "female"
        self.assert_search_status(raw, "infeasible")
        raw["armor"]["arms"][0]["sex"] = "both"
        self.assert_search_status(raw, "optimal")
        raw["hunter_sex"] = "female"
        self.assert_search_status(raw, "infeasible")

    def test_stormsoul_applies_once_per_native_skill_and_excludes_augmented_only_skills(self):
        raw = read_problem_data(ROOT / "examples" / "inventory.json")
        raw["skill_model"] = "steam_v16"
        raw["skill_caps"]["풍뢰합일"] = 5
        raw["required_skills"] = {"풍뢰합일": 5}
        raw["optional_skills"] = {
            "간파": {"target": 7},
            "공격": {"target": 7},
            "기절 내성": {"target": 3},
        }
        raw["armor"] = {part: [{"id": part, "skills": {"풍뢰합일": 1, "간파": 1}}] for part in PARTS}
        base = raw["armor"]["head"][0]
        base["augmentable"] = True
        base["enabled"] = False
        new = {"id": "augmented", "base_id": "head", "skills": base["skills"] | {"공격": 1}}
        raw["armor"]["head"].append(new)
        for method in METHODS:
            with self.subTest(method=method):
                result = solve(parse_problem(deepcopy(raw)), method)
                self.assertEqual(result.status, "optimal")
                self.assertEqual(result.build.armor["head"], "augmented")
                self.assertEqual(result.build.armor_bonuses, {"간파": 2})
                self.assertEqual(result.build.skill_levels["공격"], 3)
                self.assertEqual(result.build.skill_levels["간파"], 7)
                self.assertEqual(result.build.skill_levels["기절 내성"], 1)


if __name__ == "__main__":
    unittest.main()
