from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass

from .domain import Gear, Problem, STORMSOUL


@dataclass(frozen=True)
class Slot:
    owner: str
    index: int
    size: int


@dataclass(frozen=True)
class Placement:
    decoration_id: str
    slot: Slot


@dataclass(frozen=True)
class Build:
    armor: dict[str, str]
    talisman: str | None
    decorations: tuple[Placement, ...]
    empty_slots: tuple[Slot, ...]
    skill_levels: dict[str, int]
    score: int
    armor_bonuses: dict[str, int]
    gear_extra_levels: int = 0


def available_slots(problem: Problem, armor: dict[str, Gear], talisman: Gear | None) -> tuple[Slot, ...]:
    sources = {part: gear.slots for part, gear in armor.items()}
    sources["weapon"] = problem.weapon_slots
    if talisman is not None:
        sources["talisman"] = talisman.slots
    return tuple(Slot(owner, index, size) for owner, slots in sources.items()
                 for index, size in enumerate(slots, start=1))


def inspect_build(
    problem: Problem,
    armor: dict[str, Gear],
    talisman: Gear | None,
    placements: tuple[Placement, ...],
) -> Build | None:
    """Check a concrete assignment and independently calculate its score."""
    if armor.keys() != problem.armor.keys() or any(
        piece not in problem.armor[part] for part, piece in armor.items()
    ):
        raise ValueError("보유·고정·제외 조건에 맞지 않는 방어구 조합입니다.")
    if talisman is not None and talisman not in problem.talismans:
        raise ValueError("보유 목록에 없는 호석입니다.")
    if len({piece.sex for piece in armor.values()} - {"both"}) > 1:
        return None

    free = set(available_slots(problem, armor, talisman))
    levels: Counter[str] = Counter()
    used: Counter[str] = Counter()
    for gear in armor.values():
        levels.update(gear.skills)
    armor_bonuses = {}
    if problem.skill_model == "steam_v16":
        bonus = min(2, max(0, levels[STORMSOUL] - 3))
        if bonus:
            native = set().union(*(piece.native for piece in armor.values())) - {STORMSOUL}
            armor_bonuses = {skill: bonus for skill in sorted(native)}
            levels.update(armor_bonuses)
    if talisman is not None:
        levels.update(talisman.skills)
    gear_extra = sum(min(level, problem.gear_bonus_caps[skill])
                     for skill, level in levels.items() if skill in problem.gear_bonus_caps)
    decorations = {item.id: item for item in problem.decorations}
    for placement in placements:
        deco = decorations.get(placement.decoration_id)
        slot = placement.slot
        if deco is None or slot not in free or deco.size > slot.size:
            raise ValueError("장식주를 해당 슬롯에 장착할 수 없습니다.")
        used[deco.id] += 1
        if used[deco.id] > deco.owned:
            raise ValueError(f"장식주 보유 수량을 초과했습니다. {deco.id}")
        free.remove(slot)
        levels.update(deco.skills)

    if any(
        sum(slot.size >= size for slot in free) < sum(slot >= size for slot in problem.reserved_slots)
        for size in range(1, 5)
    ):
        return None
    effective = {skill: min(level, problem.caps[skill]) for skill, level in sorted(levels.items())}
    if any(effective.get(skill, 0) < level for skill, level in problem.required.items()):
        return None
    score = sum(opt.weight * min(opt.target, effective.get(skill, 0))
                for skill, opt in problem.optional.items())
    return Build(
        {part: gear.id for part, gear in armor.items()},
        talisman.id if talisman is not None else None,
        tuple(sorted(placements, key=lambda item: (item.slot.owner, item.slot.index))),
        tuple(sorted(free, key=lambda slot: (slot.owner, slot.index))),
        effective, score, armor_bonuses, gear_extra,
    )


def levels_with_free_slots(problem: Problem, build: Build, candidates: dict[str, int]) -> dict[str, int]:
    """Find independently achievable levels with the mandatory set kept equipped."""
    slots = sorted(slot.size for slot in build.empty_slots)
    for size in sorted(problem.reserved_slots):
        slots.pop(bisect_left(slots, size))

    used = Counter(placement.decoration_id for placement in build.decorations)
    jewels = [item for item in problem.decorations if item.owned > used[item.id]]
    levels = {}
    for skill, cap in candidates.items():
        level = build.skill_levels.get(skill, 0)
        available = sorted(
            (item for item in jewels if skill in item.skills),
            key=lambda item: item.skills[skill], reverse=True,
        )
        stock = {item.id: item.owned - used[item.id] for item in available}
        # An eligible jewel in a smaller slot can always be moved to a later, larger slot.
        for size in slots:
            if level >= cap:
                break
            jewel = next((item for item in available if item.size <= size and stock[item.id]), None)
            if jewel is not None:
                level += jewel.skills[skill]
                stock[jewel.id] -= 1
        levels[skill] = min(cap, level)
    return levels
