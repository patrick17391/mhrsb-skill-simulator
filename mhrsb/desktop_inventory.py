from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from .desktop_widgets import PART_NAMES, display_skills, display_slots, table
from .inventory_import import HunterSexRequired, import_equipment, make_augment_copy


CATEGORIES = ("방어구", "호석", "장식주", "스킬 목록")
ARMOR_PARTS = tuple(name for key, name in PART_NAMES.items() if key not in {"weapon", "talisman"})
PART_KEYS = {name: key for key, name in PART_NAMES.items()}
HUNTERS = {"자동": "auto", "남성": "male", "여성": "female"}


class InventoryPanel(ttk.Frame):
    def __init__(self, parent, get_data, apply_data, name_for):
        super().__init__(parent, padding=18)
        self.get_data = get_data
        self.apply_data = apply_data
        self.name_for = name_for
        self.category = tk.StringVar(value=CATEGORIES[0])
        self.query = tk.StringVar()
        self.rank = tk.StringVar(value="전체")
        self.part_filter = tk.StringVar(value="전체")
        self.hunter = tk.StringVar(value="자동")
        self.count = tk.StringVar()

        header = ttk.Frame(self)
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text="보유 목록", style="Title.TLabel").pack(side="left", padx=(0, 18))
        picker = ttk.Combobox(header, textvariable=self.category, values=CATEGORIES,
                              state="readonly", width=12)
        picker.pack(side="left")
        picker.bind("<<ComboboxSelected>>", self.on_category)
        for label, command in (("삭제", self.remove), ("편집", self.edit)):
            ttk.Button(header, text=label, command=command).pack(side="right", padx=(6, 0))
        self.add_button = ttk.Button(header, text="추가", command=self.add)
        self.add_button.pack(side="right", padx=(6, 0))
        self.import_button = ttk.Button(header, text="게임 장비 가져오기", command=self.import_game_equipment)
        self.import_button.pack(side="right", padx=(6, 0))

        filters = ttk.Frame(self)
        filters.pack(fill="x", pady=(0, 8))
        ttk.Label(filters, text="이름 검색").pack(side="left", padx=(0, 6))
        ttk.Entry(filters, textvariable=self.query, width=22).pack(side="left", padx=(0, 8))
        self.query.trace_add("write", lambda *_: self.refresh())
        for title, var, values in (
            ("부위", self.part_filter, ("전체", *ARMOR_PARTS)),
            ("등급", self.rank, ("전체", "LR", "HR", "MR")),
            ("헌터", self.hunter, tuple(HUNTERS)),
        ):
            ttk.Label(filters, text=title).pack(side="left", padx=(4, 4))
            box = ttk.Combobox(filters, textvariable=var, values=values, width=6, state="readonly")
            box.pack(side="left", padx=(0, 6))
            box.bind("<<ComboboxSelected>>", self.set_hunter if var is self.hunter else lambda _: self.refresh())
        ttk.Label(filters, textvariable=self.count, style="Muted.TLabel").pack(side="right")

        checks = ttk.Frame(self)
        checks.pack(fill="x", pady=(0, 8))
        self.include_button = ttk.Button(checks, text="표시 항목 모두 포함",
                                         command=lambda: self.set_checks(self.rows, True))
        self.exclude_button = ttk.Button(checks, text="표시 항목 모두 제외",
                                         command=lambda: self.set_checks(self.rows, False))
        self.include_button.pack(side="left", padx=(0, 6))
        self.exclude_button.pack(side="left", padx=(0, 10))
        ttk.Label(checks, text="체크를 해제한 항목은 검색에서 제외됩니다.",
                  style="Muted.TLabel").pack(side="left")

        frame, self.view = table(self, [
            ("included", "포함", 60, False), ("name", "이름", 235, True),
            ("part", "부위 / 수량", 105, False),
            ("slots", "일반 슬롯", 120, False), ("skills", "스킬", 315, True),
        ], height=12)
        frame.pack(fill="both", expand=True)
        self.view.bind("<ButtonRelease-1>", self.on_click)
        self.view.bind("<space>", self.toggle_selected)
        self.view.bind("<Double-1>", self.on_double_click)
        self.view.tag_configure("excluded", foreground="#a4afa6")

        self.hint = tk.StringVar()
        ttk.Label(self, textvariable=self.hint,
                  style="Muted.TLabel").pack(anchor="w", pady=(10, 0))

    def on_category(self, _event=None):
        self.query.set("")
        self.part_filter.set("전체")
        self.rank.set("전체")
        self.refresh()

    def set_hunter(self, _event=None):
        if not self.get_data():
            return
        raw = deepcopy(self.get_data())
        raw["hunter_sex"] = HUNTERS[self.hunter.get()]
        self.apply_data(raw)
        self.refresh()

    @staticmethod
    def is_included(raw, row, part=None):
        return row.get("enabled", True) and (
            part is None or row["id"] not in raw.get("excluded_armor", [])
        )

    @staticmethod
    def is_catalog_row(row):
        return "name" in row and ("rank" in row and "base_id" not in row or row["id"].startswith("jewel-"))

    def refresh(self):
        raw = self.get_data()
        if not raw:
            return
        kind = self.category.get()
        catalog = raw["skill_model"] == "steam_v16"
        self.hunter.set(next(label for label, value in HUNTERS.items()
                             if value == raw.get("hunter_sex", "auto")))
        allowed = not (catalog and kind in ("장식주", "스킬 목록"))
        self.add_button.state(["!disabled" if allowed else "disabled"])
        self.import_button.state(["!disabled" if catalog else "disabled"])
        self.add_button["text"] = "괴이연성 추가" if catalog and kind == "방어구" else "추가"
        for button in (self.include_button, self.exclude_button):
            button.state(["disabled" if kind == "스킬 목록" else "!disabled"])
        if catalog and kind == "방어구":
            self.hint.set("기본 방어구를 선택한 뒤 괴이연성 추가를 누르면 별도 항목이 만들어집니다.")
        elif catalog and kind == "장식주":
            self.hint.set("기본 수량은 한 세트의 최대 슬롯 수인 21개입니다. 편집으로 실제 보유 수량을 지정하세요.")
        else:
            self.hint.set("")

        if kind == "방어구":
            rows = [(part, row) for part, pieces in raw["armor"].items() for row in pieces
                    if self.part_filter.get() in ("전체", PART_NAMES[part])
                    and self.rank.get() in ("전체", row.get("rank"))]
        elif kind == "스킬 목록":
            rows = [(None, {"id": skill, "max": cap}) for skill, cap in raw["skill_caps"].items()]
        else:
            rows = [(None, row) for row in raw.get("talismans" if kind == "호석" else "decorations", [])]

        query = "".join(self.query.get().casefold().split())
        self.rows = [(part, row) for part, row in rows
                     if query in "".join(self.name_for(row["id"]).casefold().split())]
        self.count.set(f"{len(self.rows):,}개 표시")

        selected = self.view.selection()
        scroll = self.view.yview()[0]
        self.view.delete(*self.view.get_children())
        for part, row in self.rows:
            detail = PART_NAMES[part] if part else (
                f"{row['owned']}개" if kind == "장식주" else "—"
            )
            if part and "rank" in row:
                detail += f" · {row['rank']}"
            slots = [row["slot"]] if kind == "장식주" else row.get("slots", [])
            skill_text = f"최대 Lv{row['max']}" if kind == "스킬 목록" else display_skills(row.get("skills", {}))
            enabled = self.is_included(raw, row, part)
            checkbox = "—" if kind == "스킬 목록" else "☑" if enabled else "☐"
            self.view.insert("", "end", iid=f"{kind}:{row['id']}",
                             values=(checkbox, self.name_for(row["id"]), detail, display_slots(slots), skill_text),
                             tags=() if enabled else ("excluded",))
        self.view.yview_moveto(scroll)
        if selected and self.view.exists(selected[0]):
            self.view.selection_set(selected[0])

    def on_click(self, event):
        row = self.view.identify_row(event.y)
        if self.view.identify_column(event.x) == "#1" and row:
            self.view.selection_set(row)
            self.toggle_selected()

    def on_double_click(self, event):
        if self.view.identify_column(event.x) != "#1" and self.view.identify_row(event.y):
            self.edit()

    def toggle_selected(self, _event=None):
        target = self.selected()
        if target and self.category.get() != "스킬 목록":
            part, row = target
            self.set_checks([target], not self.is_included(self.get_data(), row, part))

    def set_checks(self, targets, enabled):
        kind = self.category.get()
        if not targets or kind == "스킬 목록":
            return
        raw = deepcopy(self.get_data())
        selections = {(part, row["id"]) for part, row in targets}
        for part in {part for part, _ in selections}:
            for row in self.collection(raw, kind, part):
                if (part, row["id"]) not in selections:
                    continue
                row["enabled"] = enabled
                if part and raw.get("fixed_armor", {}).get(part) == row["id"] and not enabled:
                    del raw["fixed_armor"][part]
        if kind == "방어구" and enabled:
            checked = {gear_id for _, gear_id in selections}
            raw["excluded_armor"] = [gear_id for gear_id in raw.get("excluded_armor", []) if gear_id not in checked]
        self.apply_data(raw)
        self.refresh()

    def import_game_equipment(self):
        files = filedialog.askopenfilenames(
            parent=self, title="게임에서 내보낸 호석·괴이연성 파일 선택",
            filetypes=[("게임 장비 내보내기", "*.txt"), ("모든 파일", "*.*")],
        )
        if not files:
            return
        paths = [Path(path) for path in files]
        raw = self.get_data()
        title = "게임 장비 가져오기"
        try:
            try:
                result = import_equipment(raw, paths, hunter_sex=raw.get("hunter_sex", "auto"))
            except HunterSexRequired as exc:
                male = messagebox.askyesnocancel(
                    title,
                    f"‘{exc}’의 남녀용 장비 이름이 같습니다. 내보낸 캐릭터의 성별을 선택하세요.\n\n"
                    "예 = 남성  /  아니요 = 여성",
                    parent=self,
                )
                if male is None:
                    return
                result = import_equipment(raw, paths, hunter_sex="male" if male else "female")
            updated, talismans, armor, duplicates = result
            if talismans or armor:
                self.apply_data(updated)
                self.category.set("방어구" if armor else "호석")
                self.on_category()
        except (OSError, ValueError) as exc:
            messagebox.showerror(title, str(exc), parent=self)
            return

        message = f"호석 {talismans}개 · 괴이연성 방어구 {armor}개 추가\n같은 스킬·슬롯 조합 {duplicates}개 건너뜀"
        if talismans or armor:
            message += "\n\n다음 실행에서도 사용하려면 상단의 저장을 눌러 주세요."
        messagebox.showinfo(title, message, parent=self)

    def selected(self):
        selection = self.view.selection()
        return self.rows[self.view.index(selection[0])] if selection else None

    def add(self):
        if self.get_data()["skill_model"] == "steam_v16" and self.category.get() == "방어구":
            selected = self.selected()
            if selected is None or not selected[1].get("augmentable") or selected[1].get("base_id"):
                messagebox.showinfo("괴이연성 추가", "괴이연성이 가능한 기본 방어구를 선택하세요.", parent=self)
                return
            self.open_editor(None, base=selected)
            return
        self.open_editor(None)

    def edit(self):
        selection = self.selected()
        if selection is None:
            return
        kind = self.category.get()
        part, row = selection
        if kind == "장식주" and self.is_catalog_row(row):
            count = simpledialog.askinteger("장식주 수량", self.name_for(row["id"]), parent=self,
                                            initialvalue=row["owned"], minvalue=0, maxvalue=1_000_000)
            if count is not None:
                self.change(selection, (None, row | {"owned": count}))
        elif self.is_catalog_row(row) or (kind == "스킬 목록" and self.get_data()["skill_model"] == "steam_v16"):
            messagebox.showinfo("기본 데이터", "기본 방어구는 괴이연성본으로 추가할 수 있습니다.", parent=self)
        else:
            self.open_editor((part, row))

    def remove(self):
        selection = self.selected()
        if selection is None:
            return
        if self.is_catalog_row(selection[1]) or (
            self.category.get() == "스킬 목록" and self.get_data()["skill_model"] == "steam_v16"
        ):
            messagebox.showinfo("기본 데이터", "장비를 검색에서 빼려면 체크를 해제하세요.", parent=self)
            return
        if messagebox.askyesno("보유 목록 편집", "선택한 항목을 목록에서 삭제할까요?", parent=self):
            self.change(selection, None)

    def open_editor(self, old, base=None):
        kind = self.category.get()
        part, initial = old if old is not None else (None, {})
        if base is not None:
            part, original = base
            initial = make_augment_copy(original)
        augmented = "base_id" in initial
        dialog = tk.Toplevel(self)
        dialog.title(f"{kind} {'편집' if old else '추가'}")
        dialog.transient(self.winfo_toplevel())
        dialog.resizable(False, False)
        form = ttk.Frame(dialog, padding=16)
        form.pack(fill="both", expand=True)
        fields = {}

        def field(key, label, value, choices=None):
            variable = tk.StringVar(value=value)
            row = len(fields)
            fields[key] = variable
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            if choices:
                widget = ttk.Combobox(form, textvariable=variable, values=choices, state="readonly", width=32)
            else:
                widget = ttk.Entry(form, textvariable=variable, width=35)
            widget.grid(row=row, column=1, sticky="ew", pady=4)
            if row == 0:
                widget.focus_set()

        field("id", "연성 장비 이름" if augmented else "이름 / ID",
              initial.get("name" if augmented else "id", ""))
        if kind == "스킬 목록":
            field("max", "최대 레벨", initial.get("max", 1))
        else:
            if kind == "방어구" and not augmented:
                field("part", "부위", PART_NAMES[part] if part else ARMOR_PARTS[0], ARMOR_PARTS)
            if kind == "장식주":
                field("slot", "요구 슬롯", initial.get("slot", 1), (1, 2, 3, 4))
                field("owned", "보유 수량", initial.get("owned", 1))
            else:
                field("slots", "슬롯 (예 4,2,1)", ",".join(map(str, initial.get("slots", []))))
            skill_text = ", ".join(f"{skill}={level}" for skill, level in initial.get("skills", {}).items())
            field("skills", "스킬 (예 공격=2, 간파=1)", skill_text)
            ttk.Label(form, text="장비에 쓰는 스킬은 먼저 스킬 목록에 등록하세요.",
                      style="Muted.TLabel").grid(row=len(fields), columnspan=2, sticky="w", pady=(6, 0))

        def submit():
            data = {key: value.get().strip() for key, value in fields.items()}
            try:
                row = dict(initial)
                row["name" if augmented else "id"] = data["id"]
                new_part = part if augmented else PART_KEYS[data["part"]] if "part" in data else None
                if kind == "스킬 목록":
                    row["max"] = int(data["max"])
                else:
                    row["skills"] = {}
                    if data["skills"]:
                        for term in data["skills"].split(","):
                            skill, level = term.split("=", 1)
                            skill = skill.strip()
                            if skill in row["skills"]:
                                raise ValueError(f"중복 스킬 {skill}")
                            row["skills"][skill] = int(level)
                    if kind == "장식주":
                        row["slot"] = int(data["slot"])
                        row["owned"] = int(data["owned"])
                    else:
                        row["slots"] = [int(slot) for slot in data["slots"].split(",")] if data["slots"] else []
            except ValueError:
                messagebox.showerror("입력 확인", "스킬, 레벨, 슬롯, 수량의 입력 형식을 확인하세요.", parent=dialog)
                return
            if self.change(old, (new_part, row), dialog):
                dialog.destroy()

        actions = ttk.Frame(form)
        actions.grid(row=len(fields) + 1, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(actions, text="취소", command=dialog.destroy).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="적용", command=submit, style="Search.TButton").pack(side="left")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.bind("<Return>", lambda _: submit())
        dialog.grab_set()

    def change(self, old, new, parent=None):
        raw = deepcopy(self.get_data())
        kind = self.category.get()
        try:
            if kind == "스킬 목록":
                caps = raw["skill_caps"]
                if old:
                    del caps[old[1]["id"]]
                if new:
                    item = new[1]
                    if item["id"] in caps:
                        raise ValueError("같은 스킬이 이미 있습니다.")
                    caps[item["id"]] = item["max"]
            elif old and new and old[0] == new[0] and old[1]["id"] == new[1]["id"]:
                collection = self.collection(raw, kind, old[0])
                collection[collection.index(old[1])] = new[1]
            else:
                if old:
                    part, item = old
                    self.collection(raw, kind, part).remove(item)
                    if part and (new is None or new[0] != part or new[1]["id"] != item["id"]):
                        if raw.get("fixed_armor", {}).get(part) == item["id"]:
                            del raw["fixed_armor"][part]
                        if item["id"] in raw.get("excluded_armor", []):
                            raw["excluded_armor"].remove(item["id"])
                if new:
                    self.collection(raw, kind, new[0]).append(new[1])
            self.apply_data(raw)
        except ValueError as exc:
            messagebox.showerror("입력 확인", str(exc), parent=parent or self)
            return False
        self.refresh()
        return True

    @staticmethod
    def collection(raw, kind, part):
        if kind == "방어구":
            return raw["armor"][part]
        return raw.setdefault("talismans" if kind == "호석" else "decorations", [])

