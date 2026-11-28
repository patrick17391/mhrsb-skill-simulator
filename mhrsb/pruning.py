from __future__ import annotations

from dataclasses import replace
from time import perf_counter

from .domain import Gear, Problem, STORMSOUL


def covers_skills_and_slots(other_skills, other_slots, skills, slots):
    """Check whether sorted slots and skill contributions can all be replaced."""
    return (
        len(other_slots) >= len(slots)
        and all(other >= size for other, size in zip(other_slots, slots))
        and all(other_skills.get(skill, 0) >= level for skill, level in skills.items())
    )


def prune_search_candidates(problem: Problem, *, deadline, stop=None, locked_parts=()) -> Problem:
    targets = problem.required.keys() | problem.optional.keys()
    gear_targets = targets | problem.gear_bonus_caps.keys()
    armor_targets = gear_targets
    bonus_targets = frozenset()
    if problem.skill_model == "steam_v16":
        storm_max = sum(max((gear.skills.get(STORMSOUL, 0) for gear in group), default=0)
                        for group in problem.armor.values())
        if storm_max >= 4:
            armor_targets = gear_targets | {STORMSOUL}
            bonus_targets = gear_targets - {STORMSOUL}

    armor = {part: group if part in locked_parts else _frontier(
        group, armor_targets, bonus_targets, deadline, stop, armor=True,
    ) for part, group in problem.armor.items()}
    talismans = _frontier(problem.talismans, gear_targets, frozenset(), deadline, stop, armor=False)
    decorations = tuple(item for item in problem.decorations if item.owned and item.skills.keys() & targets)
    return replace(problem, armor=armor, talismans=talismans, decorations=decorations)


def _frontier(group: tuple[Gear, ...], targets, bonus_targets, deadline, stop, *, armor: bool) -> tuple[Gear, ...]:
    if len(group) < 2:
        return group

    profiles = []
    seen = set()
    for gear in group:
        skills = {skill: level for skill, level in gear.skills.items() if skill in targets}
        slots = tuple(sorted(gear.slots, reverse=True))
        native = gear.native & bonus_targets
        profile = (frozenset(skills.items()), slots, native, gear.sex if armor else None)
        if profile in seen:
            continue
        seen.add(profile)
        profiles.append((gear, skills, slots, native))

    # A strict replacement ranks higher. Stable sorting keeps one of equal profiles.
    profiles.sort(
        key=lambda row: sum(row[1].values()) + sum(row[2]) + len(row[3]) + (row[0].sex == "both"),
        reverse=True,
    )
    kept = []
    for gear, skills, slots, native in profiles:
        if stop is not None and stop.is_set():
            raise InterruptedError("장비 후보 정리를 중지했습니다.")
        if perf_counter() >= deadline:
            raise TimeoutError("장비 후보 정리 중 검색 시간이 지났습니다.")
        if any(
            (not armor or other.sex in ("both", gear.sex))
            and native <= other_native
            and covers_skills_and_slots(other_skills, other_slots, skills, slots)
            for other, other_skills, other_slots, other_native in kept
        ):
            continue
        kept.append((gear, skills, slots, native))
    return tuple(gear for gear, _, _, _ in kept)
