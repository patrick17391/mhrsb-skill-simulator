from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
import json
from pathlib import Path


PARTS = ("head", "chest", "arms", "waist", "legs")
SCHEMA_VERSION = 1
STORMSOUL = "풍뢰합일"
SEXES = ("male", "female")


@dataclass(frozen=True)
class Gear:
    id: str
    skills: dict[str, int]
    slots: tuple[int, ...]
    sex: str = "both"
    native: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Decoration:
    id: str
    size: int
    skills: dict[str, int]
    owned: int


@dataclass(frozen=True)
class OptionalSkill:
    target: int
    weight: int


@dataclass(frozen=True)
class Problem:
    dataset: str
    caps: dict[str, int]
    armor: dict[str, tuple[Gear, ...]]
    talismans: tuple[Gear, ...]
    decorations: tuple[Decoration, ...]
    weapon_slots: tuple[int, ...]
    required: dict[str, int]
    optional: dict[str, OptionalSkill]
    reserved_slots: tuple[int, ...] = ()
    skill_model: str = "additive_v1"
    rank_extra_gear: bool = False

    @cached_property
    def gear_bonus_caps(self) -> dict[str, int]:
        targets = self.required.keys() | self.optional.keys()
        return {skill: cap for skill, cap in self.caps.items() if skill not in targets} if self.rank_extra_gear else {}

    @cached_property
    def score_factor(self) -> int:
        return 1 + sum(self.gear_bonus_caps.values())

    @property
    def objective_ceiling(self) -> int:
        return sum(skill.target * skill.weight for skill in self.optional.values())


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label}: 객체가 필요합니다.")
    return value


def _fields(data, allowed, label):
    unknown = data.keys() - allowed
    if unknown:
        raise ValueError(f"{label}: 지원하지 않는 필드 {', '.join(sorted(unknown))}")


def _array(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label}: 배열이 필요합니다.")
    return value


def _text(value, label):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{label}: 앞뒤 공백 없는 비어 있지 않은 문자열이 필요합니다.")
    return value


def _integer(value, label, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{label}: {lower}~{upper} 범위의 정수가 필요합니다.")
    return value


def _enabled(row):
    flag = row.get("enabled", True)
    if type(flag) is not bool:
        raise ValueError("enabled는 true 또는 false여야 합니다.")
    return flag


def _slots(value, label):
    sizes = _array(value, label)
    if len(sizes) > 3:
        raise ValueError(f"{label}: 일반 슬롯은 최대 3개입니다.")
    return tuple(_integer(size, label, 1, 4) for size in sizes)


def _skills(value, caps, label):
    levels = _object(value, label)
    for skill, level in levels.items():
        if skill not in caps:
            raise ValueError(f"{label}: 알 수 없는 스킬 {skill!r}")
        _integer(level, f"{label}/{skill}", 1, caps[skill])
    return levels


def _gear(row, caps, label, base=None):
    row = _object(row, label)
    _fields(row, {"id", "skills", "slots", "enabled", "name", "rank", "sex",
                  "base_id", "augmentable"}, label)
    gear_id = _text(row.get("id"), f"{label}/id")
    if "name" in row:
        _text(row["name"], f"{gear_id}/name")
    if "rank" in row and row["rank"] not in ("LR", "HR", "MR"):
        raise ValueError(f"{gear_id}: 장비 등급이 올바르지 않습니다.")
    if "augmentable" in row and type(row["augmentable"]) is not bool:
        raise ValueError(f"{gear_id}: 괴이연성 가능 여부는 true 또는 false여야 합니다.")
    skills = _skills(row.get("skills", {}), caps, gear_id)
    sex = row.get("sex", "both") if base is None else base.get("sex", "both")
    if sex not in ("both", *SEXES):
        raise ValueError(f"{gear_id}: 착용 가능한 헌터 유형이 올바르지 않습니다.")
    native = skills.keys() if base is None else skills.keys() & base.get("skills", {}).keys()
    return Gear(
        gear_id, skills, _slots(row.get("slots", []), gear_id), sex, frozenset(native),
    )


def _unique_ids(ids, label):
    if len(ids) != len(set(ids)):
        raise ValueError(f"{label}: 중복 ID가 있습니다.")


def _unique_fields(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"JSON 중복 필드 {key!r}")
        value[key] = item
    return value


def read_problem_data(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_fields)


def load_problem(path: Path) -> Problem:
    return parse_problem(read_problem_data(path))


def parse_problem(raw) -> Problem:
    raw = _object(raw, "입력")
    _fields(raw, {
        "schema_version", "platform", "dataset", "skill_model", "skill_caps", "armor",
        "fixed_armor", "excluded_armor", "talismans", "decorations", "weapon_slots",
        "required_skills", "optional_skills", "reserved_slots", "hunter_sex",
    }, "입력")
    _integer(raw.get("schema_version"), "schema_version", SCHEMA_VERSION, SCHEMA_VERSION)
    skill_model = raw.get("skill_model")
    if raw.get("platform") != "steam" or skill_model not in ("additive_v1", "steam_v16"):
        raise ValueError("지원하는 Steam 스킬 모델을 선택하세요.")
    hunter_sex = raw.get("hunter_sex", "auto")
    if hunter_sex not in ("auto", *SEXES):
        raise ValueError("헌터 유형은 auto, male, female 중 하나여야 합니다.")
    dataset = _text(raw.get("dataset"), "dataset")
    caps = _object(raw.get("skill_caps"), "skill_caps")
    for skill, cap in caps.items():
        _text(skill, "스킬 ID")
        _integer(cap, f"skill_caps/{skill}", 1, 100)

    inventory = _object(raw.get("armor"), "armor")
    if set(inventory) != set(PARTS):
        raise ValueError("armor에는 head, chest, arms, waist, legs가 각각 필요합니다.")
    armor, disabled_armor = {}, set()
    for part in PARTS:
        rows = [_object(row, part) for row in _array(inventory[part], part)]
        base_rows = {_text(row.get("id"), f"{part}/id"): row for row in rows
                     if "base_id" not in row}
        pieces = []
        for row in rows:
            base = None
            if "base_id" in row:
                base_id = _text(row["base_id"], f"{part}/base_id")
                base = base_rows.get(base_id)
                if base is None or not base.get("augmentable"):
                    raise ValueError(f"{base_id}: 괴이연성이 가능한 같은 부위의 기본 방어구가 필요합니다.")
            gear = _gear(row, caps, part, base)
            pieces.append(gear)
            if not _enabled(row) or hunter_sex not in ("auto", gear.sex) and gear.sex != "both":
                disabled_armor.add(gear.id)
        armor[part] = tuple(pieces)
    armor_parts = {piece.id: part for part, pieces in armor.items() for piece in pieces}
    _unique_ids([piece.id for pieces in armor.values() for piece in pieces], "armor")

    locked = _object(raw.get("fixed_armor", {}), "fixed_armor")
    for part, gear_id in locked.items():
        _text(gear_id, f"fixed_armor/{part}")
        if part not in armor or armor_parts.get(gear_id) != part:
            raise ValueError(f"fixed_armor/{part}: 해당 부위에 없는 ID {gear_id!r}")
    excluded = _array(raw.get("excluded_armor", []), "excluded_armor")
    for gear_id in excluded:
        _text(gear_id, "excluded_armor")
        if gear_id not in armor_parts or gear_id in locked.values():
            raise ValueError(f"excluded_armor: 미등록 또는 고정된 ID {gear_id!r}")
    armor = {
        part: tuple(piece for piece in pieces if piece.id not in excluded
                    and piece.id not in disabled_armor
                    and (part not in locked or locked[part] == piece.id))
        for part, pieces in armor.items()
    }

    talisman_rows = [_object(row, "talisman") for row in _array(raw.get("talismans", []), "talismans")]
    talismans = tuple(_gear(row, caps, "talisman") for row in talisman_rows)
    _unique_ids([item.id for item in talismans], "talismans")
    if any(len(item.skills) > 2 for item in talismans):
        raise ValueError("호석의 스킬은 최대 두 종류입니다.")
    talismans = tuple(gear for gear, row in zip(talismans, talisman_rows) if _enabled(row))

    decorations = []
    for data in _array(raw.get("decorations", []), "decorations"):
        row = _object(data, "decoration")
        _fields(row, {"id", "slot", "skills", "owned", "enabled", "name"}, "decoration")
        item_id = _text(row.get("id"), "decoration/id")
        if "name" in row:
            _text(row["name"], f"{item_id}/name")
        owned = _integer(row.get("owned"), f"{item_id}/owned", 0, 1_000_000)
        decorations.append(Decoration(
            item_id,
            _integer(row.get("slot"), f"{item_id}/slot", 1, 4),
            _skills(row.get("skills"), caps, item_id),
            owned if _enabled(row) else 0,
        ))
    _unique_ids([item.id for item in decorations], "decorations")

    required = _skills(raw.get("required_skills", {}), caps, "required_skills")
    optional = {}
    for skill, data in _object(raw.get("optional_skills", {}), "optional_skills").items():
        row = _object(data, skill)
        _fields(row, {"target", "weight"}, skill)
        target = _skills({skill: row.get("target")}, caps, "optional_skills")[skill]
        optional[skill] = OptionalSkill(target, _integer(row.get("weight", 1), skill, 1, 1_000_000))
    reserved = _array(raw.get("reserved_slots", []), "reserved_slots")
    return Problem(
        dataset, caps, armor, talismans, tuple(decorations),
        _slots(raw.get("weapon_slots", []), "weapon_slots"), required, optional,
        tuple(_integer(size, "reserved_slots", 1, 4) for size in reserved), skill_model,
    )

