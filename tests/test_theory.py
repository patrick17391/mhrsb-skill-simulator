from copy import deepcopy
from pathlib import Path
from time import perf_counter
import unittest

from mhrsb.desktop import search_with_options
from mhrsb.domain import PARTS, parse_problem, read_problem_data
from mhrsb.theory import TheoryOptions, prepare, read_theory_catalog
from mhrsb.solver import solve


ROOT = Path(__file__).resolve().parents[1]


def theory_fixture():
    raw = read_problem_data(ROOT / "data" / "steam_inventory.json")
    original = next(piece for piece in raw["armor"]["arms"] if piece["id"] == "armor-arms-430")
    raw["armor"] = {part: [{"id": f"check-{part}"}] for part in PARTS}
    raw["armor"]["arms"] = [original]
    raw["decorations"] = []
    raw["required_skills"] = {"냉기 연성": 1, "복마향명": 1}
    return raw


class TheoryTests(unittest.TestCase):
    def test_scope_contains_observed_talismans_and_sampled_armors(self):
        catalog = read_theory_catalog()
        self.assertEqual(len(catalog["talismans"]), 282)
        self.assertEqual(len(catalog["armor"]), 673)
        self.assertEqual(sum(len(entry[2]) for entry in catalog["armor"].values()), 27330)
        self.assertEqual({row[0] for row in catalog["talismans"]}, {10, 11})
        for _, rows, slots in catalog["talismans"]:
            self.assertEqual(len(rows), len(dict(rows)))
            self.assertTrue(all(1 <= slot <= 4 for slot in slots))

    def test_toggles_are_independent_and_combination_works(self):
        problem = parse_problem(theory_fixture())
        for options in (TheoryOptions(), TheoryOptions(talismans=True), TheoryOptions(armor=True)):
            with self.subTest(options=options):
                self.assertEqual(solve(prepare(problem, options).problem).status, "infeasible")
        prepared = prepare(problem, TheoryOptions(True, True))
        result = solve(prepared.problem)
        self.assertEqual(result.status, "optimal")
        self.assertIn(result.build.armor["arms"], prepared.items)
        self.assertIn(result.build.talisman, prepared.items)
        self.assertEqual(result.build.skill_levels["냉기 연성"], 1)
        self.assertGreaterEqual(result.build.skill_levels["복마향명"], 1)
        self.assertFalse(problem.talismans)
        self.assertEqual(len(problem.armor["arms"]), 1)

    def test_theory_talisman_dominance_keeps_skill_and_slot_tradeoffs(self):
        raw = theory_fixture()
        raw["required_skills"] = {"냉기 연성": 2}
        raw["optional_skills"] = {"복마향명": {"target": 2}}
        raw["talismans"] = [{"id": "owned", "skills": {"냉기 연성": 1}, "slots": [1]}]
        problem = parse_problem(raw)
        high = [("냉기 연성", 3), ("복마향명", 2)]
        low = [("냉기 연성", 2), ("복마향명", 2)]
        catalog = {"talismans": [
            (10, low, [2, 1]),
            (10, high, [3, 1]),
            (11, low, [4]),
            (11, low, [2, 2, 1]),
            (11, high[::-1], [1, 3]),
        ]}
        prepared = prepare(problem, TheoryOptions(talismans=True), catalog=catalog)

        self.assertEqual(prepared.talisman_count, 3)
        self.assertEqual([gear.id for gear in prepared.problem.talismans],
                         ["owned", "theory-talisman-1", "theory-talisman-2", "theory-talisman-3"])
        self.assertEqual(set(prepared.items), {"theory-talisman-1", "theory-talisman-2", "theory-talisman-3"})
        self.assertEqual(solve(prepared.problem).build.score, 2)

    def test_locked_part_and_modified_base_do_not_emit_variants(self):
        raw = theory_fixture()
        options = TheoryOptions(armor=True)
        prepared = prepare(parse_problem(raw), options, locked_parts=("arms",))
        self.assertEqual(prepared.armor_count, 0)
        edited = deepcopy(raw)
        edited["armor"]["arms"][0]["slots"] = [4, 3]
        self.assertEqual(prepare(parse_problem(edited), options).armor_count, 0)
        raw["armor"]["arms"][0]["enabled"] = False
        self.assertEqual(prepare(parse_problem(raw), options).armor_count, 0)

    def test_expired_prepare_is_unknown(self):
        result, _ = search_with_options(parse_problem(theory_fixture()), "exhaustive",
                                        perf_counter() - 1, TheoryOptions(True, True), ())
        self.assertEqual(result.status, "unknown")
        self.assertIsNone(result.build)


if __name__ == "__main__":
    unittest.main()
