from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import product
import math
from threading import Event, Thread
from time import perf_counter
from typing import Iterator

from .domain import Decoration, Gear, PARTS, Problem, SEXES, STORMSOUL
from .validation import Build, Placement, Slot, available_slots, inspect_build


METHODS = ("exhaustive", "cp-sat", "milp")


@dataclass(frozen=True)
class Result:
    status: str
    build: Build | None
    upper_bound: int | None
    alternatives: tuple[Build, ...] = ()


def _rank(problem: Problem, build: Build) -> int:
    return build.score * problem.score_factor + build.gear_extra_levels


def _rank_ceiling(problem: Problem) -> int:
    return (problem.objective_ceiling + 1) * problem.score_factor - 1


def _assignments(
    slots: tuple[Slot, ...],
    decorations: tuple[Decoration, ...],
) -> Iterator[tuple[Placement, ...]]:
    remaining = {item.id: item.owned for item in decorations}
    chosen: list[Placement] = []

    def visit(index: int) -> Iterator[tuple[Placement, ...]]:
        if index == len(slots):
            yield tuple(chosen)
            return
        slot = slots[index]
        yield from visit(index + 1)
        for item in decorations:
            if item.size <= slot.size and remaining[item.id] > 0:
                remaining[item.id] -= 1
                chosen.append(Placement(item.id, slot))
                yield from visit(index + 1)
                chosen.pop()
                remaining[item.id] += 1

    yield from visit(0)


def _exhaustive(problem: Problem, seconds: float | None, stop: Event | None, progress, on_build) -> Result:
    best = None
    deadline = math.inf if seconds is None else perf_counter() + seconds
    targets = problem.required.keys() | problem.optional.keys()
    decorations = tuple(item for item in problem.decorations if item.skills.keys() & targets)
    for pieces in product(*(problem.armor[part] for part in PARTS), (None, *problem.talismans)):
        armor = dict(zip(PARTS, pieces[:-1]))
        talisman = pieces[-1]
        for placements in _assignments(available_slots(problem, armor, talisman), decorations):
            if stop is not None and stop.is_set():
                return Result("cancelled", best, problem.objective_ceiling)
            if perf_counter() >= deadline:
                return Result("feasible" if best else "unknown", best, problem.objective_ceiling)
            build = inspect_build(problem, armor, talisman, placements)
            if build is not None and (best is None or _rank(problem, build) > _rank(problem, best)):
                if best is None and progress:
                    progress("유효 조합 발견 · 최적성 확인 중")
                best = build
                if on_build is not None:
                    on_build(build)
                if _rank(problem, best) == _rank_ceiling(problem):
                    return Result("optimal", best, best.score)
    return Result("optimal", best, best.score) if best else Result("infeasible", None, None)


@dataclass(frozen=True)
class Row:
    coefficients: dict[int, int]
    lower: int | None
    upper: int | None = None


@dataclass(frozen=True)
class IntegerModel:
    upper: list[int]
    rows: list[Row]
    objective: dict[int, int]
    armor_indices: dict[str, list[int]]
    talisman_indices: list[int]
    decoration_indices: list[int]


def _indicator(coefficients, threshold, maximum, upper, rows):
    """Create a binary variable equal to one exactly when the sum reaches a threshold."""
    index = len(upper)
    upper.append(1)
    rows.append(Row(coefficients | {index: -threshold}, 0))
    rows.append(Row(coefficients | {index: -maximum}, None, threshold - 1))
    return index


def _integer_model(problem: Problem) -> IntegerModel:
    upper: list[int] = []
    rows: list[Row] = []
    gear: dict[int, Gear] = {}
    armor_indices = {}
    for part in PARTS:
        group = list(range(len(upper), len(upper) + len(problem.armor[part])))
        armor_indices[part] = group
        gear.update(zip(group, problem.armor[part]))
        upper.extend([1] * len(group))
        rows.append(Row(dict.fromkeys(group, 1), 1, 1))

    armor_gear = dict(gear)
    talisman_indices = list(range(len(upper), len(upper) + len(problem.talismans)))
    gear.update(zip(talisman_indices, problem.talismans))
    upper.extend([1] * len(talisman_indices))
    if talisman_indices:
        rows.append(Row(dict.fromkeys(talisman_indices, 1), None, 1))

    decoration_indices = list(range(len(upper), len(upper) + len(problem.decorations)))
    decos = dict(zip(decoration_indices, problem.decorations))
    targets = problem.required.keys() | problem.optional.keys()
    max_slots = (len(PARTS) + 2) * 3
    upper.extend(min(item.owned, max_slots) if item.skills.keys() & targets else 0
                 for item in problem.decorations)

    # Every decoration uses one slot of its own size or greater.
    for size in range(1, 5):
        coefficients = {index: 1 for index, item in decos.items() if item.size >= size}
        for index, item in gear.items():
            count = sum(slot >= size for slot in item.slots)
            if count:
                coefficients[index] = -count
        weapon_capacity = sum(slot >= size for slot in problem.weapon_slots)
        reserved = sum(slot >= size for slot in problem.reserved_slots)
        rows.append(Row(coefficients, None, weapon_capacity - reserved))

    objective = {}
    sources = gear | decos
    bonus_skills = {skill for item in gear.values() for skill in item.skills} & problem.gear_bonus_caps.keys()
    restricted = [{index: 1 for index, item in armor_gear.items() if item.sex == sex} for sex in SEXES]
    if all(restricted):
        male, female = restricted
        switch = len(upper)
        upper.append(1)
        rows.append(Row(male | {switch: -len(PARTS)}, None, 0))
        rows.append(Row(female | {switch: len(PARTS)}, None, len(PARTS)))

    tiers = []
    if problem.skill_model == "steam_v16":
        storm = {index: item.skills[STORMSOUL] for index, item in armor_gear.items()
                 if STORMSOUL in item.skills}
        storm_max = sum(max((storm.get(index, 0) for index in indices), default=0)
                        for indices in armor_indices.values())
        for threshold in (4, 5):
            if storm_max >= threshold:
                tiers.append(_indicator(storm, threshold, storm_max, upper, rows))

    gear_groups = (*armor_indices.values(), talisman_indices)
    for skill in sorted(targets | bonus_skills):
        skill_sources = gear if skill in bonus_skills else sources
        supply = {index: item.skills[skill] for index, item in skill_sources.items() if skill in item.skills}
        armor_bonus_possible = 0
        if tiers and skill != STORMSOUL:
            native = {index: 1 for index, item in armor_gear.items() if skill in item.native}
            if native:
                armor_bonus_possible = len(tiers)
                presence = _indicator(native, 1, len(PARTS), upper, rows)
                for tier in tiers:
                    bonus = _indicator({tier: 1, presence: 1}, 2, 2, upper, rows)
                    supply[bonus] = 1
        if skill in problem.required:
            rows.append(Row(supply, problem.required[skill]))
        if skill in problem.optional:
            goal = problem.optional[skill]
            objective[len(upper)] = goal.weight * problem.score_factor
            rows.append(Row(supply | {len(upper): -1}, 0))
            upper.append(goal.target)
        if skill in bonus_skills:
            cap = problem.gear_bonus_caps[skill]
            natural_max = armor_bonus_possible + sum(
                max((supply.get(index, 0) for index in group), default=0) for group in gear_groups
            )
            if natural_max <= cap:
                for index, level in supply.items():
                    objective[index] = objective.get(index, 0) + level
            else:
                objective[len(upper)] = 1
                rows.append(Row(supply | {len(upper): -1}, 0))
                upper.append(cap)
    return IntegerModel(upper, rows, objective, armor_indices, talisman_indices, decoration_indices)


def _decode(problem: Problem, model: IntegerModel, values: list[int]) -> Build:
    if len(values) != len(model.upper) or any(not 0 <= value <= upper
                                              for value, upper in zip(values, model.upper)):
        raise RuntimeError("솔버가 범위를 벗어난 장비 선택을 반환했습니다.")
    armor = {}
    for part in PARTS:
        selected = [piece for piece, index in zip(problem.armor[part], model.armor_indices[part])
                    if values[index]]
        if len(selected) != 1:
            raise RuntimeError(f"솔버가 {part} 부위를 정확히 하나 선택하지 않았습니다.")
        armor[part] = selected[0]

    talismans = [item for item, index in zip(problem.talismans, model.talisman_indices) if values[index]]
    if len(talismans) > 1:
        raise RuntimeError("솔버가 호석을 두 개 이상 선택했습니다.")
    talisman = next(iter(talismans), None)

    slots = sorted(available_slots(problem, armor, talisman),
                   key=lambda slot: (slot.size, slot.owner, slot.index))
    decos = sorted(zip(problem.decorations, model.decoration_indices),
                   key=lambda pair: (-pair[0].size, pair[0].id))
    placements = []
    for item, index in decos:
        for _ in range(values[index]):
            slot_index = next((i for i, slot in enumerate(slots) if slot.size >= item.size), None)
            if slot_index is None:
                raise RuntimeError("솔버가 배치할 수 없는 장식주 조합을 반환했습니다.")
            placements.append(Placement(item.id, slots.pop(slot_index)))

    build = inspect_build(problem, armor, talisman, tuple(placements))
    if build is None:
        raise RuntimeError("솔버 결과가 독립 필수 스킬 검증을 통과하지 못했습니다.")
    encoded = sum(weight * values[index] for index, weight in model.objective.items())
    if encoded > _rank(problem, build):
        raise RuntimeError("솔버 목적값이 독립 검증 점수보다 큽니다.")
    if problem.rank_extra_gear and placements:
        fixed = replace(problem, armor={part: (gear,) for part, gear in armor.items()},
                        talismans=(talisman,) if talisman is not None else ())
        # Remove redundant decorations first from the highest-size occupied slots.
        for placement in sorted(placements, key=lambda item: -item.slot.size):
            remaining = tuple(item for item in build.decorations if item != placement)
            candidate = inspect_build(fixed, armor, talisman, remaining)
            if candidate is not None and candidate.score == build.score:
                build = candidate
    return build


def _cp_sat(problem: Problem, model: IntegerModel, seconds: float | None, stop: Event | None,
            progress, on_build, workers=1, *, first_solution=False) -> Result:
    started = perf_counter()
    from ortools.sat.python import cp_model

    cp = cp_model.CpModel()
    variables = [cp.new_int_var(0, limit, f"x{index}") for index, limit in enumerate(model.upper)]
    for row in model.rows:
        if stop is not None and stop.is_set():
            return Result("cancelled", None, problem.objective_ceiling)
        linear = sum(coef * variables[index] for index, coef in row.coefficients.items())
        if row.lower is not None:
            cp.add(linear >= row.lower)
        if row.upper is not None:
            cp.add(linear <= row.upper)
    cp.maximize(sum(weight * variables[index] for index, weight in model.objective.items()))
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = workers
    solver.parameters.stop_after_first_solution = first_solution
    if seconds is not None:
        remaining = seconds - (perf_counter() - started)
        if remaining <= 0:
            return Result("unknown", None, problem.objective_ceiling)
        solver.parameters.max_time_in_seconds = remaining
    class SolutionCallback(cp_model.CpSolverSolutionCallback):
        def __init__(self):
            super().__init__()
            self.reported = False

        def on_solution_callback(self):
            if not self.reported and progress:
                self.reported = True
                progress("유효 조합 발견 · 최적성 확인 중")
            if on_build is not None:
                on_build(_decode(problem, model, [self.value(var) for var in variables]))

    callback = SolutionCallback() if progress or on_build is not None else None
    if progress:
        progress("장비 조합 탐색 중")
    if stop is None:
        status = solver.solve(cp, callback)
    else:
        if stop.is_set():
            return Result("cancelled", None, problem.objective_ceiling)
        finished = Event()

        def watch():
            # CP-SAT initializes its stop handler inside solve(). Polling also
            # catches a cancellation made in the small startup window.
            while not finished.wait(0.025):
                if stop.is_set():
                    solver.stop_search()

        watcher = Thread(target=watch, daemon=True)
        watcher.start()
        try:
            status = solver.solve(cp, callback)
        finally:
            finished.set()
            watcher.join()
    if status == cp_model.MODEL_INVALID:
        raise RuntimeError(solver.response_stats())
    if status == cp_model.INFEASIBLE:
        return Result("infeasible", None, None)
    if status == cp_model.UNKNOWN:
        mode = "cancelled" if stop is not None and stop.is_set() else "unknown"
        return Result(mode, None, problem.objective_ceiling)
    if progress:
        progress("장착 결과 검산 중")
    build = _decode(problem, model, [solver.value(var) for var in variables])
    if first_solution:
        return Result("feasible", build, problem.objective_ceiling)
    bound = min(_rank_ceiling(problem), math.ceil(solver.best_objective_bound))
    rank = _rank(problem, build)
    if bound < rank:
        raise RuntimeError("CP-SAT 상계가 검증된 점수보다 작습니다.")
    if bound == rank:
        return Result("optimal", build, build.score)
    mode = "cancelled" if stop is not None and stop.is_set() else "feasible"
    return Result(mode, build, bound // problem.score_factor)


def find_alternative_builds(problem: Problem, builds: tuple[Build, ...], *,
                            deadline, stop, limit: int, workers=1):
    """Return new valid configurations without proving their individual ranks."""
    if perf_counter() >= deadline or stop is not None and stop.is_set():
        return
    model = _integer_model(problem)
    armor_lookup = {part: {gear.id: index for gear, index in zip(problem.armor[part], indices)}
                    for part, indices in model.armor_indices.items()}
    talisman_lookup = {gear.id: index for gear, index in zip(problem.talismans, model.talisman_indices)}
    def exclude(current):
        chosen = {armor_lookup[part][identifier]: 1 for part, identifier in current.armor.items()}
        if current.talisman is None:
            maximum = len(chosen) - 1
            chosen.update(dict.fromkeys(talisman_lookup.values(), -1))
        else:
            chosen[talisman_lookup[current.talisman]] = 1
            maximum = len(chosen) - 1
        model.rows.append(Row(chosen, None, maximum))

    for build in builds:
        exclude(build)
    for _ in range(limit):
        remaining = deadline - perf_counter()
        if remaining <= 0 or stop is not None and stop.is_set():
            break
        result = _cp_sat(problem, model, None if math.isinf(remaining) else remaining,
                         stop, None, None, workers, first_solution=True)
        if result.build is None:
            break
        exclude(result.build)
        yield result.build


def _milp(problem: Problem, model: IntegerModel, seconds: float | None) -> Result:
    started = perf_counter()
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import coo_array

    objective = np.zeros(len(model.upper))
    for index, weight in model.objective.items():
        objective[index] = -weight
    entries = [(i, j, weight) for i, row in enumerate(model.rows)
               for j, weight in row.coefficients.items()]
    row_ids, col_ids, weights = zip(*entries)
    matrix = coo_array((weights, (row_ids, col_ids)), shape=(len(model.rows), len(model.upper))).tocsc()
    constraints = LinearConstraint(
        matrix,
        [row.lower if row.lower is not None else -np.inf for row in model.rows],
        [row.upper if row.upper is not None else np.inf for row in model.rows],
    )
    options = {"mip_rel_gap": 0.0}
    if seconds is not None:
        remaining = seconds - (perf_counter() - started)
        if remaining <= 0:
            return Result("unknown", None, problem.objective_ceiling)
        options["time_limit"] = remaining
    result = milp(objective, integrality=np.ones(len(model.upper)),
                  bounds=Bounds(0, model.upper), constraints=constraints, options=options)
    if result.status == 2:
        return Result("infeasible", None, None)
    if result.status not in (0, 1):
        raise RuntimeError(f"MILP 실패: {result.message}")
    if result.x is None:
        return Result("unknown", None, problem.objective_ceiling)

    values = [round(value) for value in result.x]
    if any(abs(value - integer) > 1e-6 for value, integer in zip(result.x, values)):
        raise RuntimeError("MILP가 정수 허용 오차를 초과했습니다.")
    build = _decode(problem, model, values)
    bound = _rank_ceiling(problem)
    rank = _rank(problem, build)
    dual = result.get("mip_dual_bound")
    if dual is not None and math.isfinite(dual):
        raw_bound = -dual
        if raw_bound < rank - 1e-6:
            raise RuntimeError("MILP 상계가 검증된 점수보다 작습니다.")
        # Preserve the solver's integer objective lattice without a relative gap.
        bound = min(bound, math.floor(raw_bound + 1e-6))
    return Result("optimal" if bound == rank else "feasible", build, bound // problem.score_factor)


def solve(problem: Problem, method: str = "exhaustive", seconds: float | None = None,
          *, stop: Event | None = None, progress=None, on_build=None, workers=1) -> Result:
    if method not in METHODS:
        raise ValueError(f"지원하지 않는 솔버 {method!r}")
    if seconds is not None and (not math.isfinite(seconds) or seconds < 0):
        raise ValueError("제한 시간은 0 이상의 유한한 초 단위 값이어야 합니다.")
    if stop is not None and stop.is_set():
        return Result("cancelled", None, problem.objective_ceiling)
    seconds = seconds or None
    if any(not choices for choices in problem.armor.values()):
        return Result("infeasible", None, None)
    if method == "exhaustive":
        if progress:
            progress("장비 조합 탐색 중")
        return _exhaustive(problem, seconds, stop, progress, on_build)
    started = perf_counter()
    if progress:
        progress("탐색 모델 구성")
    model = _integer_model(problem)
    if stop is not None and stop.is_set():
        return Result("cancelled", None, problem.objective_ceiling)
    if seconds is not None:
        seconds -= perf_counter() - started
        if seconds <= 0:
            return Result("unknown", None, problem.objective_ceiling)
    if method == "cp-sat":
        return _cp_sat(problem, model, seconds, stop, progress, on_build, workers)
    if stop is not None:
        raise ValueError("실행 중 중지는 CP-SAT와 완전 탐색에서 지원합니다.")
    if progress:
        progress("장비 조합 탐색 중")
    return _milp(problem, model, seconds)

