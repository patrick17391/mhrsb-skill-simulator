"""Create the finite theory candidate catalog from pinned data and observed rolls."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import random
import sys
from types import ModuleType

from build_steam_catalog import DUMP_SHA256, PARTS, messages, tagged


HASHES = {
    "engine.py": "fb0743adf5cd03186e24046c92af6b4eb0a48e68eb60b7628b77be08dfb55f58",
    "rng.py": "26bf2930c6fb11e39467446d719c98f38d40d33b30f067f3a48195eb756eea80",
    "exporter_export.py": "68cdd5aea1e472138fed9a0e32ff6e6b06ec0e789177434833fedea3047f1ec0",
    "melding_samples.json": "0c97e08f828b1681db2f4ab84aaeefcdc4eabb4b74fba39712ea4328c7e30849",
}
MELD_METHODS = {10: "AlchemyHaki", 11: "AlchemyEnkan"}
SAMPLES_PER_METHOD = 16


def check_hash(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unexpected source SHA-256: {path.name}")


def skill_id(record):
    kind, value = tagged(record)
    return value + {"Skill": 1, "MrSkill": 112}[kind]


def load_engine(source):
    package = ModuleType("_pinned_qurious")
    package.__path__ = [str(source.resolve())]
    sys.modules[package.__name__] = package
    from _pinned_qurious import engine
    return engine


def make_tables(raw, engine):
    return engine.Tables(
        [engine.Buildup(r["table_no"], r["id"], r["category_id"], r["cost"],
                        tuple(r["value_table"]), tuple(r["lot_table"]))
         for r in raw["custom_buildup_base"]["param"]],
        [(r["table_no"], r["category_id"], r["id"], r["lot_num"])
         for r in raw["custom_buildup_armor_lot"]["param"]],
        {r["table_no"]: r["lot_num"] for r in raw["custom_buildup_armor_category_lot"]["param"]},
        [(skill_id(r["skill_id"]), r["cost"]) for r in raw["custom_buildup_equip_skill_detail"]["param"]],
        {skill_id(r["id"]): r["max_level"] for r in raw["equip_skill"]["param"]},
    )


def armor_skills(row):
    return [(skill_id(s), level) for s, level in zip(row["skill_list"], row["skill_lv_list"])
            if isinstance(s, dict) and level]


def verify_real_armor(raw_armor, names, engine, tables):
    observed = {
        1: (-16, 1, {"dragon": 2}, {"Intrepid Heart": -1}),
        16: (-18, 1, {"fire": -3}, {"Razor Sharp": -1, "Ballistics": 1}),
        17: (-23, 1, {}, {"Water Attack": 1}),
        18: (-12, 2, {"dragon": 1}, {"Razor Sharp": -2}),
    }
    row = raw_armor["armor-arms-430"]
    rng = engine.XorShift128((3431597797, 1326392685, 2179619026, 828648148))
    for n in range(1, 19):
        change = engine.summarize(engine.create_result(
            rng, tables, row["custom_table_no"], row["custom_cost"], armor_skills(row), 2,
        ))
        if n in observed:
            skills = Counter()
            for skill, delta in change.skills:
                skills[names[skill][1]] += delta
            result = (change.defense, change.slots, change.resistances, dict(skills))
            if observed[n] != result:
                raise ValueError(f"Game armor replay did not match recorded roll {n}.")


def observed_talismans(records, raw, names, caps):
    tables = {(r["patturn"], skill_id(r["skill_id"])): r for r in raw["alchemy_pl_skill"]["param"]}
    output = {}
    for run in records["runs"]:
        method = run["method"]
        if method not in MELD_METHODS:
            continue
        for skills, slots in run["talismans"]:
            translated = []
            for seat, (identifier, level) in enumerate(skills):
                name = names[identifier][0]
                table = tables[MELD_METHODS[method], identifier]
                fields = ("skill1_rate_list", "miss_rate_list") if seat == 0 else ("skill2_rate_list",)
                if not 1 <= level <= caps[name] or not any(table[field][level - 1] for field in fields):
                    raise ValueError(f"Unsupported observed talisman seat: {method} {name} {level}")
                translated.append((name, level))
            slots = tuple(sorted((x for x in slots if x), reverse=True))
            if translated:
                output[method, tuple(translated), slots] = None
    return list(output)


def sample_armor(raw_armor, base_rows, names, engine, tables, apply_slots):
    seed = random.Random(20261127)
    result = {}
    for identifier, base in base_rows.items():
        if not base["augmentable"]:
            continue
        row = raw_armor[identifier]
        if row["custom_table_no"] not in tables.category_lots:
            raise ValueError(f"Missing armor augment table: {identifier}")
        original = armor_skills(row)
        variants = {}
        for method in (0, 1, 2, 3):
            rng = engine.XorShift128([seed.getrandbits(32) for _ in range(4)])
            for _ in range(SAMPLES_PER_METHOD):
                change = engine.summarize(engine.create_result(
                    rng, tables, row["custom_table_no"], row["custom_cost"], original, method,
                ))
                levels = Counter()
                for skill, delta in change.skills:
                    levels[names[skill][0]] += delta
                stats = tuple(sorted((skill, delta) for skill, delta in levels.items() if delta))
                slots = tuple(x for x in apply_slots(base["slots"], change.slots) if x)
                if stats or slots != tuple(base["slots"]):
                    variants.setdefault((stats, slots), method)
        if variants:
            result[identifier] = [
                base["skills"], base["slots"],
                [[method, changes, slots] for (changes, slots), method in variants.items()],
            ]
    return result


def slot_function(path):
    parsed = ast.parse(path.read_text(encoding="utf-8"))
    definition = next(node for node in parsed.body
                      if isinstance(node, ast.FunctionDef) and node.name == "apply_slot_bonus")
    namespace = {}
    exec(compile(ast.Module(body=[definition], type_ignores=[]), str(path), "exec"), namespace)
    return namespace["apply_slot_bonus"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dump", type=Path)
    parser.add_argument("upstream", type=Path, help="Folder with pinned engine.py, rng.py and game records")
    parser.add_argument("base_catalog", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    check_hash(args.dump, DUMP_SHA256)
    for name, digest in HASHES.items():
        check_hash(args.upstream / name, digest)

    with lzma.open(args.dump, "rt", encoding="utf-8") as stream:
        raw = json.load(stream)
    base = json.loads(args.base_catalog.read_text(encoding="utf-8"))
    caps = base["skill_caps"]
    base_rows = {item["id"]: item for items in base["armor"].values() for item in items}
    all_names = messages(raw, "player_skill_name_msg")
    names = {}
    for entry in raw["equip_skill"]["param"]:
        kind, number = tagged(entry["id"])
        name_id = number + (200 if kind == "MrSkill" else 0)
        names[skill_id(entry["id"])] = all_names[f"PlayerSkill_{name_id:03d}_Name"]
    if len(names) != len(caps):
        raise ValueError("Duplicate or missing game skill IDs.")

    raw_armor = {}
    for entry in raw["armor"]["param"]:
        kind, number = tagged(entry["pl_armor_id"])
        raw_armor[f"armor-{PARTS[kind]}-{number}"] = entry
    engine = load_engine(args.upstream)
    tables = make_tables(raw, engine)
    verify_real_armor(raw_armor, names, engine, tables)
    records = json.loads((args.upstream / "melding_samples.json").read_text(encoding="utf-8"))
    talismans = observed_talismans(records, raw, names, caps)
    armor = sample_armor(raw_armor, base_rows, names, engine, tables,
                         slot_function(args.upstream / "exporter_export.py"))
    payload = {"schema_version": 1, "talismans": talismans, "armor": armor}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    args.output.write_bytes(gzip.compress(encoded, mtime=0))
    print(f"{len(talismans)} talismans, {len(armor)} base armor IDs, {sum(len(x[2]) for x in armor.values())} augments")


if __name__ == "__main__":
    main()

