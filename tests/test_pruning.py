from pathlib import Path
from dataclasses import replace
import unittest

from mhrsb.domain import Gear, OptionalSkill, STORMSOUL, parse_problem, read_problem_data
from mhrsb.pruning import prune_search_candidates
from mhrsb.solver import solve


ROOT = Path(__file__).resolve().parents[1]


class CandidatePruningTests(unittest.TestCase):
    def setUp(self):
        raw = read_problem_data(ROOT / "examples" / "inventory.json")
        self.problem = replace(parse_problem(raw), required={}, optional={}, talismans=(), decorations=())

    def test_pruning_keeps_slot_tradeoffs_gender_and_new_search_skill(self):
        weak = Gear("weak", {}, (1,), "male")
        male = Gear("male", {"공격": 1}, (4, 1), "male")
        female = Gear("female", {"공격": 1}, (3, 2), "female")
        slots = Gear("slots", {"공격": 1}, (3, 2, 2))
        extra = Gear("extra", {"간파": 2}, (1,), "male")
        problem = replace(self.problem, armor=self.problem.armor | {
            "head": (weak, male, female, slots, extra),
        }, required={"공격": 1}, reserved_slots=(2,))

        reduced = prune_search_candidates(problem, deadline=float("inf"))
        self.assertEqual({gear.id for gear in reduced.armor["head"]}, {"male", "slots"})
        self.assertEqual(solve(problem).status, solve(reduced).status)
        self.assertEqual(prune_search_candidates(problem, deadline=float("inf"),
                                                 locked_parts=("head",)).armor["head"],
                         problem.armor["head"])

        probe = replace(problem, required={}, optional={"간파": OptionalSkill(7, 1)})
        reduced = prune_search_candidates(probe, deadline=float("inf"))
        self.assertIn(extra, reduced.armor["head"])
        self.assertEqual(solve(probe).build.score, solve(reduced).build.score)

    def test_pruning_preserves_native_skills_activated_by_stormsoul(self):
        native = Gear("native", {"공격": 1}, (), native=frozenset({"공격"}))
        augmented = Gear("augmented", {"공격": 2}, (4,))
        storm = Gear("storm", {STORMSOUL: 5}, ())
        problem = replace(self.problem, skill_model="steam_v16",
                          caps=self.problem.caps | {STORMSOUL: 5},
                          armor=self.problem.armor | {"head": (augmented, native), "chest": (storm,)},
                          optional={"공격": OptionalSkill(7, 1)})
        reduced = prune_search_candidates(problem, deadline=float("inf"))
        self.assertIn(native, reduced.armor["head"])
        self.assertEqual(solve(problem).build.score, 3)
        self.assertEqual(solve(reduced).build.score, 3)
