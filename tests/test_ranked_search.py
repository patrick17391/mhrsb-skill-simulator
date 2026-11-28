from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from time import perf_counter
import unittest

from mhrsb.desktop import TheoryOptions, search_with_options
from mhrsb.domain import Decoration, Gear, OptionalSkill, parse_problem, read_problem_data
from mhrsb.solver import Result, solve
from mhrsb.validation import Build


ROOT = Path(__file__).resolve().parents[1]


class RankedSearchTests(unittest.TestCase):
    def setUp(self):
        base = parse_problem(read_problem_data(ROOT / "examples" / "inventory.json"))
        armor = {part: (Gear(part, {}, ()),) for part in base.armor}
        armor["head"] = (
            Gear("required-only", {"required": 1, "extra": 2, "another": 2}, ()),
            Gear("optional", {"required": 1, "optional": 1, "extra": 1}, ()),
            Gear("optional-extra", {"required": 1, "optional": 1, "extra": 2}, (4,)),
            Gear("optional-room", {"required": 1, "optional": 1, "extra": 2}, (2, 1)),
        )
        self.problem = replace(base, armor=armor, talismans=(), required={"required": 1},
                               optional={"optional": OptionalSkill(1, 1)}, weapon_slots=(),
                               caps={"required": 1, "optional": 1, "extra": 2, "another": 2},
                               decorations=(Decoration("extra-jewel", 1, {"another": 2}, 2),),
                               rank_extra_gear=True)

    def test_optional_points_precede_gear_bonus_with_every_solver(self):
        methods = ("exhaustive",) + tuple(
            method for method, dep in (("cp-sat", "ortools"), ("milp", "scipy")) if find_spec(dep)
        )
        for method in methods:
            with self.subTest(method=method):
                result = solve(self.problem, method)
                self.assertEqual((result.status, result.build.score, result.build.gear_extra_levels),
                                 ("optimal", 1, 2))
                self.assertFalse(result.build.decorations)
                result = solve(replace(self.problem, optional={}), method)
                self.assertEqual(result.build.armor["head"], "required-only")
                self.assertEqual(result.build.gear_extra_levels, 4)

    @unittest.skipUnless(find_spec("ortools"), "OR-Tools is required")
    def test_alternatives_are_distinct_and_keep_roomy_equipment(self):
        result, _ = search_with_options(self.problem, "cp-sat", perf_counter() + 5,
                                        TheoryOptions(), (), multiple=True)
        builds = [result.build, *result.alternatives]
        self.assertEqual(len(builds), 4)
        self.assertEqual(len({build.armor["head"] for build in builds}), 4)
        self.assertEqual(builds[0].score, 1)
        self.assertTrue(any(len(build.empty_slots) == 2 for build in builds))

    def test_five_incumbents_skip_the_alternative_pass(self):
        from unittest.mock import patch

        template = Build({"head": "template"}, None, (), (), {"required": 1}, 1, {})
        builds = [replace(template, armor={"head": str(index)}, gear_extra_levels=index)
                  for index in range(5)]
        previews = []

        def solve_with_incumbents(problem, method, seconds, *, stop, progress, on_build, workers):
            self.assertEqual(workers, 8)
            for build in builds:
                on_build(build)
            return Result("optimal", builds[-1], 1)

        with patch("mhrsb.desktop.solve", side_effect=solve_with_incumbents), patch(
            "mhrsb.desktop.find_alternative_builds"
        ) as alternatives:
            result, _ = search_with_options(
                self.problem, "cp-sat", perf_counter() + 5, TheoryOptions(), (), multiple=True,
                solver_workers=8, on_preview=lambda result, _: previews.append(result),
            )

        alternatives.assert_not_called()
        self.assertEqual(len(previews), 5)
        self.assertTrue(all(preview.status == "feasible" for preview in previews))
        self.assertEqual(result.status, "optimal")
        self.assertEqual(len(result.alternatives), 4)
