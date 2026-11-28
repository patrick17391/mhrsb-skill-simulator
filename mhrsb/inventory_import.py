from __future__ import annotations

import csv
from copy import deepcopy
from uuid import uuid4


class HunterSexRequired(ValueError):
    """The export contains an armor name shared by male and female pieces."""


def make_augment_copy(base):
    return deepcopy(base) | {
        "id": f"qurious-{uuid4().hex}", "base_id": base["id"],
        "name": f'{base["name"]} · 연성', "enabled": True, "augmentable": False,
    }


def _signature(row):
    return (tuple(sorted(row.get("skills", {}).items())),
            tuple(sorted(row.get("slots", ()), reverse=True)))


def _talisman(fields, caps):
    skills = {}
    for name, value in zip(fields[:4:2], fields[1:4:2]):
        level = int(value)
        if level == 0:
            continue
        if not 1 <= level <= caps.get(name, 0) or name in skills:
            raise ValueError(f"호석 스킬 또는 레벨 확인 필요 ({name} {level})")
        skills[name] = level
    slots = [int(value) for value in fields[4:]]
    if any(not 0 <= size <= 4 for size in slots):
        raise ValueError("호석 슬롯의 범위는 0~4입니다.")
    name = " / ".join(f"{skill} Lv{level}" for skill, level in skills.items()) or "가져온 호석"
    return {"id": f"import-talisman-{uuid4().hex}", "name": name, "skills": skills,
            "slots": sorted((size for size in slots if size), reverse=True)}


def _armor(fields, bases, caps, hunter_sex):
    name = fields[0]
    matches = bases.get(name, ())
    if len(matches) > 1:
        if hunter_sex == "auto" and {base.get("sex") for _, base in matches} == {"male", "female"}:
            raise HunterSexRequired(name)
        matches = [(part, base) for part, base in matches if base.get("sex", "both") == hunter_sex]
    if len(matches) != 1:
        raise ValueError(f"기본 방어구를 하나로 식별할 수 없습니다 ({name})")
    part, base = matches[0]
    # The export includes defense and five resistance changes before the slot offsets.
    stats = [int(value) for value in fields[1:10]]
    original = [*base.get("slots", []), 0, 0, 0][:3]
    slots = [size + change for size, change in zip(original, stats[6:])]
    if any(not 0 <= size <= 4 for size in slots) or slots != sorted(slots, reverse=True):
        raise ValueError(f"연성 적용 후 슬롯을 확인하세요 ({name})")

    skills = dict(base.get("skills", {}))
    for skill, value in zip(fields[10::2], fields[11::2]):
        if not skill and not value:
            continue
        change = int(value)
        if skill not in caps or change < 0 and skill not in base.get("skills", {}):
            raise ValueError(f"연성 스킬의 기본 정보를 확인하세요 ({name} · {skill})")
        skills[skill] = skills.get(skill, 0) + change
    # Skills removed by crafting contribute zero when the net level is nonpositive.
    skills = {skill: level for skill, level in skills.items() if level > 0}
    if any(level > caps[skill] for skill, level in skills.items()):
        raise ValueError(f"연성 적용 후 최대 스킬 레벨을 초과합니다 ({name})")
    return part, make_augment_copy(base) | {"skills": skills, "slots": [size for size in slots if size]}


def import_equipment(raw, paths, *, hunter_sex="auto"):
    if raw.get("skill_model") != "steam_v16":
        raise ValueError("Steam Ver.16 보유 목록에서 가져올 수 있습니다.")
    inventory = deepcopy(raw)
    caps = inventory["skill_caps"]
    bases = {}
    armor_signatures = set()
    for part, rows in inventory["armor"].items():
        for row in rows:
            if row.get("base_id"):
                armor_signatures.add((row["base_id"], _signature(row)))
            elif row.get("augmentable") and "name" in row:
                bases.setdefault(row["name"], []).append((part, row))
    talismans = inventory.setdefault("talismans", [])
    talisman_signatures = {_signature(row) for row in talismans}
    added_talismans = added_armor = duplicates = 0
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            try:
                for fields in reader:
                    fields = [field.strip() for field in fields]
                    if not any(fields):
                        continue
                    if len(fields) == 7:
                        row = _talisman(fields, caps)
                        signature = _signature(row)
                        if signature in talisman_signatures:
                            duplicates += 1
                            continue
                        talisman_signatures.add(signature)
                        talismans.append(row)
                        added_talismans += 1
                    elif len(fields) >= 18 and len(fields) % 2 == 0:
                        part, row = _armor(fields, bases, caps, hunter_sex)
                        signature = (row["base_id"], _signature(row))
                        if signature in armor_signatures:
                            duplicates += 1
                            continue
                        armor_signatures.add(signature)
                        inventory["armor"][part].append(row)
                        added_armor += 1
                    else:
                        raise ValueError("호석 7열 또는 괴이연성 방어구 18열 이상의 형식이 필요합니다.")
            except HunterSexRequired:
                raise
            except (ValueError, csv.Error) as exc:
                raise ValueError(f"{path.name} {reader.line_num}행 · {exc}") from exc
    return inventory, added_talismans, added_armor, duplicates
