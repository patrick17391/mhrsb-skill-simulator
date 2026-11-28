from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import random
import unittest

from mhrsb.domain import PARTS, parse_problem
from mhrsb.solver import solve
from mhrsb.validation import Placement, Slot, inspect_build


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "inventory.json"
METHODS = ("exhaustive",) + tuple(
    method for method, module in (("cp-sat", "ortools"), ("milp", "scipy"))
    if importlib.util.find_spec(module) is not None
)


def example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class SearchTests(unittest.TestCase):
    def check_solvers(self, raw, expected_status, expected_score=None):
        problem = parse_problem(raw)
        results = {}
        for method in METHODS:
            with self.subTest(method=method):
                result = solve(problem, method)
                self.assertEqual(result.status, expected_status)
                self.assertEqual(result.upper_bound, expected_score)
                self.assertEqual(result.build.score if result.build else None, expected_score)
                results[method] = result
        return results

    def test_large_decoration_and_talisman_supply_three_required_skills(self):
        for result in self.check_solvers(example(), "optimal", 4).values():
            self.assertEqual(result.build.talisman, "talisman-owned")
            self.assertEqual(result.build.armor["head"], "head-augmented-copy")
            self.assertEqual(result.build.skill_levels["공격"], 2)
            self.assertEqual(result.build.decorations, (
                Placement("attack-plus-4", Slot("weapon", 1, 4)),
            ))

    def test_repeated_decorations_use_inventory_and_separate_slots(self):
        raw = example()
        raw["weapon_slots"] = [2, 2]
        for result in self.check_solvers(raw, "optimal", 4).values():
            self.assertEqual([p.decoration_id for p in result.build.decorations], ["attack-2"] * 2)
        raw["decorations"][0]["owned"] = 1
        self.check_solvers(raw, "infeasible")

    def test_two_small_slots_do_not_fit_one_large_decoration(self):
        raw = example()
        raw["weapon_slots"] = [2, 2]
        raw["decorations"] = raw["decorations"][1:]
        self.check_solvers(raw, "infeasible")

    def test_reserved_slots_need_distinct_empty_compatible_slots(self):
        raw = example()
        raw["weapon_slots"] = [4, 2]
        raw["reserved_slots"] = [2]
        for result in self.check_solvers(raw, "optimal", 4).values():
            self.assertEqual(result.build.empty_slots, (Slot("weapon", 2, 2),))
        raw["reserved_slots"] = [3]
        self.check_solvers(raw, "infeasible")
        raw["reserved_slots"] = [1, 1]
        self.check_solvers(raw, "infeasible")

    def test_talisman_slot_only_and_decorations_without_talisman(self):
        raw = example()
        raw["required_skills"] = {"공격": 2}
        raw["weapon_slots"] = []
        raw["talismans"] = [{"id": "slot-only", "slots": [4]}]
        for result in self.check_solvers(raw, "optimal", 4).values():
            self.assertEqual(result.build.talisman, "slot-only")
            self.assertEqual(result.build.decorations[0].slot.owner, "talisman")
        raw["weapon_slots"] = [4]
        raw["talismans"] = []
        for result in self.check_solvers(raw, "optimal", 4).values():
            self.assertIsNone(result.build.talisman)

    def test_armor_fixed_excluded_and_missing_part(self):
        raw = example()
        raw["fixed_armor"] = {"head": "head-base"}
        self.check_solvers(raw, "optimal", 2)
        raw["excluded_armor"] = ["head-base"]
        with self.assertRaisesRegex(ValueError, "excluded_armor"):
            parse_problem(raw)
        del raw["fixed_armor"]
        self.check_solvers(raw, "optimal", 4)
        raw["excluded_armor"].append("head-augmented-copy")
        self.check_solvers(raw, "infeasible")

    def test_levels_are_capped_and_optional_score_caps_at_target(self):
        raw = example()
        raw["skill_caps"]["간파"] = 3
        raw["armor"]["chest"][0]["skills"] = {"간파": 3}
        raw["optional_skills"]["간파"]["target"] = 2
        for result in self.check_solvers(raw, "optimal", 4).values():
            self.assertEqual(result.build.skill_levels["간파"], 3)

    def test_no_goals_is_feasible_at_zero_score(self):
        raw = example()
        raw["optional_skills"] = {}
        raw["required_skills"] = {}
        self.check_solvers(raw, "optimal", 0)

    def test_unknown_goal_without_any_supply_is_infeasible(self):
        raw = example()
        raw["skill_caps"]["장인"] = 5
        raw["required_skills"]["장인"] = 1
        self.check_solvers(raw, "infeasible")

    def test_invalid_schema_is_rejected(self):
        for key, value in (
            ("weapon_slots", [2, 5]),
            ("required_skills", {"공격": 8}),
            ("required_skills", {"간파": True}),
            ("required_skills", {"없는 스킬": 1}),
            ("skill_model", "unsupported"),
            ("qurious_theory", True),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                parse_problem(example() | {key: value})

    def test_slot_and_inventory_verification_are_independent(self):
        problem = parse_problem(example())
        armor = {part: gear[0] for part, gear in problem.armor.items()}
        talisman = problem.talismans[0]
        with self.assertRaisesRegex(ValueError, "장착할 수 없습니다"):
            inspect_build(problem, armor, talisman, (
                Placement("attack-plus-4", Slot("weapon", 1, 2)),
            ))
        with self.assertRaisesRegex(ValueError, "장착할 수 없습니다"):
            placement = Placement("attack-plus-4", Slot("weapon", 1, 4))
            inspect_build(problem, armor, talisman, (placement, placement))

    def test_timeout_without_a_solution_is_not_infeasible(self):
        raw = example()
        raw["decorations"] = []
        for method in METHODS:
            with self.subTest(method=method):
                result = solve(parse_problem(raw), method, 1e-12)
                self.assertIn(result.status, {"unknown", "infeasible"})
                if method == "exhaustive":
                    self.assertEqual(result.status, "unknown")
                    self.assertEqual(result.upper_bound, 6)

    def test_random_small_cases_agree_with_explicit_slot_enumeration(self):
        rng = random.Random(836)
        template = example()
        for case in range(60):
            raw = deepcopy(template)
            raw["skill_caps"] = dict.fromkeys("abc", 3)
            raw["armor"] = {part: [{"id": part}] for part in PARTS}
            for part in PARTS[:2]:
                raw["armor"][part] = [
                    {"id": f"{part}-{i}", "skills": {rng.choice("abc"): rng.randint(1, 2)},
                     "slots": [rng.randint(1, 4)] if rng.randrange(2) else []}
                    for i in range(2)
                ]
            raw["weapon_slots"] = [rng.randint(1, 4)]
            raw["talismans"] = [{
                "id": "talisman", "skills": {rng.choice("abc"): rng.randint(1, 2)},
                "slots": [rng.randint(1, 4)],
            }]
            raw["decorations"] = [
                {"id": f"jewel-{i}", "slot": rng.randint(1, 4),
                 "skills": {skill: rng.randint(1, 2)}, "owned": rng.randint(0, 2)}
                for i, skill in enumerate("abc")
            ]
            raw["required_skills"] = {"a": rng.randint(1, 3), "b": rng.randint(1, 3)}
            raw["optional_skills"] = {"b": {"target": 3, "weight": 1},
                                      "c": {"target": 3, "weight": 2}}
            with self.subTest(case=case):
                expected = solve(parse_problem(raw))
                self.check_solvers(raw, expected.status, expected.upper_bound)


if __name__ == "__main__":
    unittest.main()

