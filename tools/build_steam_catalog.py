"""Build the bundled factual catalog from a version-pinned MHRice dump."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import lzma
from pathlib import Path


PARTS = {"Head": "head", "Chest": "chest", "Arm": "arms", "Waist": "waist", "Leg": "legs"}
RANKS = {"Lower": "LR", "Upper": "HR", "Master": "MR"}
SEXES = {"Both": "both", "MaleOnly": "male", "FemaleOnly": "female"}
DUMP_SHA256 = "b2f7888f9992f03fd7b78ea182fb2889afa82c258e48d6a8383801bc0797af91"


def messages(raw, section):
    entries = raw[section]["entries"] + raw[section + "_mr"]["entries"]
    out = {}
    for row in entries:
        ko = " ".join(row["content"][11].split())
        en = " ".join(row["content"][1].split())
        if ko and en and "#Rejected#" not in ko and "#Rejected#" not in en:
            previous = out.setdefault(row["name"], (ko, en))
            if previous != (ko, en):
                raise ValueError(f"conflicting message {row['name']}")
    return out


def tagged(value):
    if not isinstance(value, dict) or len(value) != 1:
        raise ValueError(f"invalid tagged ID {value!r}")
    return next(iter(value.items()))


def collect(raw):
    skill_names = messages(raw, "player_skill_name_msg")
    skills = {}
    for row in raw["equip_skill"]["param"]:
        tag, index = tagged(row["id"])
        number = index + {"Skill": 0, "MrSkill": 200}[tag]
        ko, _ = skill_names[f"PlayerSkill_{number:03d}_Name"]
        if ko in skills.values():
            raise ValueError(f"duplicated skill name: {ko}")
        skills[tag, index] = ko
    caps = {skills[tagged(row["id"])]: row["max_level"] + 1 for row in raw["equip_skill"]["param"]}

    def levels(ids, quantities):
        result = Counter()
        for item, value in zip(ids, quantities, strict=True):
            if value and item != "None":
                result[skills[tagged(item)]] += value
        return dict(result)

    series = {row["armor_series"]: RANKS[row["difficulty_group"]] for row in raw["armor_series"]["param"]}
    names = {
        "Head": messages(raw, "armor_head_name_msg"), "Chest": messages(raw, "armor_chest_name_msg"),
        "Arm": messages(raw, "armor_arm_name_msg"), "Waist": messages(raw, "armor_waist_name_msg"),
        "Leg": messages(raw, "armor_leg_name_msg"),
    }
    armor = {part: [] for part in PARTS.values()}
    counts = Counter()
    for row in raw["armor"]["param"]:
        if not row["is_valid"]:
            counts["invalid_armor"] += 1
            continue
        tag, index = tagged(row["pl_armor_id"])
        name = names[tag].get(f"A_{tag}_{index:03d}_Name")
        if name is None:
            counts["unnamed_armor"] += 1
            continue
        if row["id_after_ex_change"] == "ChangedEx":
            # The upgraded HR Ibushi/Narwa IDs share the displayed base name.
            # Keep the upgraded record as a separately selectable state.
            name = (f"{name[0]} (풍뢰합일 해금)", name[1])
        slots = [size for size, count in enumerate(row["decorations_num_list"], start=1)
                 for _ in range(count)]
        armor[PARTS[tag]].append({
            "id": f"armor-{PARTS[tag]}-{index}", "name": name[0], "rank": series[row["series"]],
            "sex": SEXES[row["sexual_equipable"]], "augmentable": row["custom_cost"] > 0,
            "slots": sorted(slots, reverse=True), "skills": levels(row["skill_list"], row["skill_lv_list"]),
        })
        counts[f"armor_{series[row['series']]}"] += 1

    # HR upgrade-only entries have empty message rows in some dumps. Resolve
    # their name from the explicit game upgrade pointer and retain both states.
    for row in raw["armor"]["param"]:
        target = row["id_after_ex_change"]
        if not row["is_valid"] or not isinstance(target, dict):
            continue
        tag, index = tagged(row["pl_armor_id"])
        target_tag, target_id = tagged(target)
        if target_tag != tag:
            raise ValueError("armor upgrade changed parts")
        output = armor[PARTS[tag]]
        identifier = f"armor-{PARTS[tag]}-{target_id}"
        if any(item["id"] == identifier for item in output):
            continue
        base = next(item for item in output if item["id"] == f"armor-{PARTS[tag]}-{index}")
        upgraded = next(item for item in raw["armor"]["param"] if item["pl_armor_id"] == target)
        if not upgraded["is_valid"] or upgraded["id_after_ex_change"] != "ChangedEx":
            raise ValueError("invalid armor upgrade")
        output.append({
            "id": identifier, "name": f'{base["name"]} (풍뢰합일 해금)', "rank": base["rank"],
            "slots": sorted((size for size, count in enumerate(upgraded["decorations_num_list"], 1)
                             for _ in range(count)), reverse=True),
            "skills": levels(upgraded["skill_list"], upgraded["skill_lv_list"]),
            "sex": SEXES[upgraded["sexual_equipable"]], "augmentable": upgraded["custom_cost"] > 0,
        })
        counts["unnamed_armor"] -= 1
        counts[f'armor_{base["rank"]}'] += 1

    decoration_names = messages(raw, "decorations_name_msg")
    decorations = []
    for row in raw["decorations"]["param"]:
        tag, index = tagged(row["id"])
        message = {"Deco": f"Decorations_{index:03d}_Name",
                   "MrDeco": f"Decorations_{index + 200:04d}_Name"}[tag]
        if (tag, index) == ("MrDeco", 0):
            # Unused rejected data row, not a named equipment item.
            continue
        name, _ = decoration_names[message]
        decorations.append({
            "id": f"jewel-{tag.lower()}-{index}", "name": name,
            "slot": row["decoration_lv"], "skills": levels(row["skill_id_list"], row["skill_lv_list"]),
            "owned": 21,
        })

    print(f"Extraction counts: {dict(counts)}. {len(caps)} skills, {len(decorations)} jewels.")
    return {
        "schema_version": 1, "platform": "steam", "skill_model": "steam_v16",
        "dataset": "Steam Ver.16.0.2.0 · 기본 장비", "skill_caps": dict(sorted(caps.items())),
        "armor": {part: sorted(items, key=lambda item: item["name"]) for part, items in armor.items()},
        "decorations": sorted(decorations, key=lambda item: item["name"]), "talismans": [],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dump", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if hashlib.sha256(args.dump.read_bytes()).hexdigest() != DUMP_SHA256:
        raise SystemExit("Unrecognized MHRice dump SHA-256.")
    with lzma.open(args.dump, "rt", encoding="utf-8") as stream:
        catalog = collect(json.load(stream))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

