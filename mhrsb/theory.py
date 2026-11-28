"""Project game-witnessed and reproducibly sampled equipment into a search request."""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
import gzip
import json
from pathlib import Path
from time import perf_counter

from .domain import Gear, Problem, STORMSOUL
from .pruning import covers_skills_and_slots


CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "theory.json.gz"
MELDING = {10: "괴이 연금술 · 패기 (Vigor)", 11: "괴이 연금술 · 원환 (Cyclus)"}
AUGMENT = {0: "일반 연성", 1: "스킬 특화형", 2: "슬롯 특화형", 3: "안정형"}


@dataclass(frozen=True)
class TheoryOptions:
    talismans: bool = False
    armor: bool = False

    @property
    def enabled(self) -> bool:
        return self.talismans or self.armor


@dataclass(frozen=True)
class TheoryItem:
    title: str
    method: str
    skills: dict[str, int]
    previous_slots: tuple[int, ...]
    slots: tuple[int, ...]
    base_id: str | None = None


@dataclass(frozen=True)
class Prepared:
    problem: Problem
    items: dict[str, TheoryItem]
    talisman_count: int = 0
    armor_count: int = 0


@lru_cache(maxsize=1)
def read_theory_catalog():
    with gzip.open(CATALOG_PATH, "rt", encoding="utf-8") as stream:
        payload = json.load(stream)
    if payload["schema_version"] != 1:
        raise ValueError("이론 후보 데이터 버전이 올바르지 않습니다.")
    return payload


def _projection(gear: Gear, relevant, native_relevant):
    return (
        tuple(sorted((skill, level) for skill, level in gear.skills.items() if skill in relevant)),
        tuple(sorted(gear.slots, reverse=True)),
        gear.native & native_relevant,
    )


def _check_time(deadline, stop):
    if stop is not None and stop.is_set():
        raise InterruptedError("이론 후보 준비를 중지했습니다.")
    if perf_counter() >= deadline:
        raise TimeoutError("이론 후보 준비 중 검색 시간이 지났습니다.")


def prepare(problem: Problem, options: TheoryOptions, *, locked_parts=(), deadline=float("inf"),
            catalog=None, stop=None, progress=None) -> Prepared:
    _check_time(deadline, stop)
    if not options.enabled:
        return Prepared(problem, {})
    if problem.skill_model != "steam_v16":
        raise ValueError("이론 후보는 Steam Ver.16 기본 목록에서 사용할 수 있습니다.")
    if catalog is None:
        catalog = read_theory_catalog()
    _check_time(deadline, stop)
    relevant = problem.required.keys() | problem.optional.keys() | problem.gear_bonus_caps.keys()
    items = {}
    talismans = list(problem.talismans)
    if options.talismans:
        if progress:
            progress("괴이호석 후보 준비")
        seen = {_projection(gear, relevant, frozenset()) for gear in talismans}
        seen.add(_projection(Gear("", {}, ()), relevant, frozenset()))
        candidates = {}
        for index, (method, listed_skills, slots) in enumerate(catalog["talismans"]):
            _check_time(deadline, stop)
            skills = dict(listed_skills)
            if any(level > problem.caps.get(skill, 0) for skill, level in skills.items()):
                continue
            gear = Gear(f"theory-talisman-{index}", skills, tuple(slots))
            key = _projection(gear, relevant, frozenset())
            if key in seen:
                continue
            seen.add(key)
            candidates[key] = (gear, method)

        comparison = [(key, dict(key[0])) for key in seen]
        for key, (gear, method) in candidates.items():
            _check_time(deadline, stop)
            skills, slots, _ = key
            skills = dict(skills)
            if any(
                other_key != key and covers_skills_and_slots(other_skills, other_key[1], skills, slots)
                for other_key, other_skills in comparison
            ):
                continue
            items[gear.id] = TheoryItem("이론 괴이호석", MELDING[method], gear.skills, (), gear.slots)
            talismans.append(gear)

    armor = {}
    augment_count = 0
    if options.armor:
        if progress:
            progress("괴이연성 후보 준비")
        relevant = relevant | {STORMSOUL}
    for part, base_items in problem.armor.items():
        if not options.armor or part in locked_parts:
            armor[part] = base_items
            continue
        group = list(base_items)
        for base in base_items:
            _check_time(deadline, stop)
            entry = catalog["armor"].get(base.id)
            if entry is None:
                continue
            base_skills, base_slots, variants = entry
            # Imported files may customize an ID. Reuse a sampled roll only on
            # the exact game base from which it was generated.
            if base_skills != base.skills or tuple(base_slots) != base.slots:
                continue
            seen = {_projection(base, relevant, relevant)}
            for index, (method, changes, slots) in enumerate(variants):
                changes = dict(changes)
                skills = dict(base.skills)
                for skill, delta in changes.items():
                    level = skills.get(skill, 0) + delta
                    if level > 0:
                        skills[skill] = level
                    else:
                        skills.pop(skill, None)
                if any(level > problem.caps.get(skill, 0) for skill, level in skills.items()):
                    continue
                gear = Gear(f"theory-{base.id}-{index}", skills, tuple(slots), base.sex,
                            base.native.intersection(skills))
                key = _projection(gear, relevant, relevant)
                if key in seen:
                    continue
                seen.add(key)
                items[gear.id] = TheoryItem(
                    "이론 괴이연성", AUGMENT[method], changes, base.slots, gear.slots, base.id,
                )
                group.append(gear)
                augment_count += 1
        armor[part] = tuple(group)
    return Prepared(replace(problem, armor=armor, talismans=tuple(talismans)), items,
                    len(talismans) - len(problem.talismans), augment_count)

