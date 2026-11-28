from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, get_ident
import unittest
from unittest.mock import patch

from mhrsb.desktop import STATUS, find_extra_skills
from mhrsb.domain import parse_problem, read_problem_data
from mhrsb.solver import Result
from mhrsb.theory import Prepared, TheoryOptions
from mhrsb.validation import Build


ROOT = Path(__file__).resolve().parents[1]


class ExtraSkillReuseTests(unittest.TestCase):
    def test_confirmed_level_and_other_skills_reuse_the_same_build(self):
        fixture = parse_problem(read_problem_data(ROOT / "examples" / "inventory.json"))
        fixture = replace(fixture, required={"Maxed": 1}, decorations=(),
                          caps={"A": 3, "B": 3, "C": 2, "Maxed": 1})

        def build(identifier, skills):
            return Build({"head": identifier}, None, (), (), skills | {"Maxed": 1}, 0, {})

        first = build("first", {"A": 1, "C": 1})
        other = build("other", {"A": 2, "B": 3, "C": 1})
        calls = []

        def search(probe, *args, on_build, **kwargs):
            skill, = probe.optional
            calls.append((skill, probe.required[skill]))
            if skill == "A":
                on_build(other)
                return Result("optimal", replace(other, score=2), 2), None
            return Result("infeasible", None, None), None

        with patch("mhrsb.desktop.search_with_options", side_effect=search):
            rows, summary = find_extra_skills(fixture, "cp-sat", 2, known_build=first, workers=1)

        self.assertEqual(calls, [("A", 2), ("C", 2)])
        self.assertEqual(rows, [("A", 2, STATUS["optimal"]),
                                ("B", 3, STATUS["optimal"]),
                                ("C", 1, STATUS["optimal"])])
        self.assertEqual(summary, "최대 레벨 확인 3/3개")

    def test_parallel_workers_share_levels_and_stop_a_resolved_probe(self):
        fixture = parse_problem(read_problem_data(ROOT / "examples" / "inventory.json"))
        fixture = replace(fixture, required={}, decorations=(), caps={"A": 2, "B": 2})
        base = Build({"head": "first"}, None, (), (), {}, 0, {})
        found = replace(base, armor={"head": "other"}, skill_levels={"A": 2, "B": 2}, score=2)
        both_started = Barrier(2)
        shared = Event()
        jobs = []

        def search(probe, method, deadline, options, locked_parts, stop, progress, *, on_build, **kwargs):
            skill, = probe.optional
            jobs.append((skill, get_ident()))
            both_started.wait(timeout=3)
            if skill == "A":
                on_build(found)
                shared.set()
                return Result("optimal", found, 2), None
            if not shared.wait(timeout=3):
                raise AssertionError("The other worker did not publish its build")
            self.assertTrue(stop.is_set())
            return Result("cancelled", None, 2), None

        with patch("mhrsb.desktop.search_with_options", side_effect=search):
            rows, summary = find_extra_skills(fixture, "cp-sat", 8, known_build=base, workers=2)
        self.assertCountEqual([skill for skill, _ in jobs], ["A", "B"])
        self.assertEqual(len({thread for _, thread in jobs}), 2)
        self.assertEqual(rows, [("A", 2, STATUS["optimal"]), ("B", 2, STATUS["optimal"])])
        self.assertEqual(summary, "최대 레벨 확인 2/2개")

    def test_theory_inventory_is_prepared_once_for_all_skill_probes(self):
        fixture = parse_problem(read_problem_data(ROOT / "examples" / "inventory.json"))
        fixture = replace(fixture, required={}, decorations=(), caps={"A": 2, "B": 2})
        base = Build({"head": "first"}, None, (), (), {}, 0, {})
        shared = Prepared(fixture, {})

        with patch("mhrsb.desktop.prepare", return_value=shared) as prep, patch(
            "mhrsb.desktop.search_with_options", return_value=(Result("infeasible", None, None), shared),
        ) as search:
            rows, summary = find_extra_skills(fixture, "cp-sat", 2, TheoryOptions(armor=True),
                                              known_build=base, workers=8)
        prep.assert_called_once()
        self.assertTrue(prep.call_args.args[0].rank_extra_gear)
        self.assertEqual(search.call_count, 2)
        self.assertTrue(all(call.kwargs["shared_inventory"] is shared for call in search.call_args_list))
        self.assertEqual(search.call_args_list[0].kwargs["solver_workers"], 4)
        self.assertIn(search.call_args_list[1].kwargs["solver_workers"], (4, 8))
        self.assertEqual(rows, [])
        self.assertEqual(summary, "최대 레벨 확인 2/2개")
