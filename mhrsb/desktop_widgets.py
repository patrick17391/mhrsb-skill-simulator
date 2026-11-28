from __future__ import annotations

import tkinter as tk
from tkinter import ttk


BACK = "#171b19"
PANEL = "#222925"
EDGE = "#354038"
FIELD = "#1a201c"
INK = "#f0ede4"
MUTED = "#acb8ad"
GOLD = "#dbb46d"
FONT = "Malgun Gothic"


def configure_theme(root):
    root.configure(background=BACK)
    root.option_add("*Font", (FONT, 10))
    root.option_add("*TCombobox*Listbox.font", (FONT, 10))
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", INK)
    root.option_add("*TCombobox*Listbox.selectBackground", "#4b594a")
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=PANEL, foreground=INK, font=(FONT, 10),
                    bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE, arrowcolor=INK)
    style.configure("Back.TFrame", background=BACK)
    style.configure("Hero.TLabel", background=BACK, font=(FONT, 25, "bold"))
    style.configure("Subtitle.TLabel", background=BACK, foreground=MUTED)
    style.configure("Title.TLabel", font=(FONT, 13, "bold"))
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Gold.TLabel", foreground=GOLD, font=(FONT, 13, "bold"))
    style.configure("TButton", padding=(12, 7), background="#343e36")
    style.configure("Level.TButton", padding=(8, 2), font=(FONT, 11, "bold"))
    style.map("TButton", background=[("active", "#435146")],
              foreground=[("disabled", "#8f9a90")])
    style.configure("Search.TButton", background=GOLD, foreground=BACK,
                    font=(FONT, 11, "bold"), padding=(15, 9))
    style.map("Search.TButton", background=[("disabled", "#4d554b"), ("active", "#eac686")],
              foreground=[("disabled", MUTED), ("!disabled", BACK)])
    style.configure("TCombobox", fieldbackground=FIELD, selectbackground=FIELD,
                    selectforeground=INK, padding=4)
    style.map("TCombobox", fieldbackground=[("readonly", FIELD)],
              selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", INK)])
    for name in ("TEntry", "TSpinbox"):
        style.configure(name, fieldbackground=FIELD, insertcolor=INK, padding=4)
    style.configure("TNotebook", background=BACK, borderwidth=0)
    style.configure("TNotebook.Tab", padding=(18, 8), background=BACK, foreground=MUTED)
    style.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", INK)])
    style.configure("Treeview", fieldbackground=FIELD, background=FIELD, rowheight=28)
    style.configure("Treeview.Heading", background="#2f3831", padding=(6, 4),
                    font=(FONT, 9, "bold"))
    style.map("Treeview", background=[("selected", "#425544")], foreground=[("selected", INK)])


def table(parent, columns, *, height, selectmode="browse"):
    wrapper = ttk.Frame(parent)
    view = ttk.Treeview(wrapper, columns=[key for key, *_ in columns], show="headings",
                        height=height, selectmode=selectmode)
    scrollbar = ttk.Scrollbar(wrapper, orient="vertical", command=view.yview)
    view.configure(yscrollcommand=scrollbar.set)
    for key, label, width, stretch in columns:
        view.heading(key, text=label, anchor="w")
        view.column(key, width=width, minwidth=min(54, width), stretch=stretch, anchor="w")
    view.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    return wrapper, view


def replace_rows(view, rows):
    view.delete(*view.get_children())
    for values in rows:
        view.insert("", "end", values=values)


def display_slots(slots):
    return " / ".join(f"Lv{slot}" for slot in slots) or "—"


def display_skills(skills):
    return ", ".join(f"{skill} Lv{level}" for skill, level in skills.items()) or "—"


PART_NAMES = {
    "head": "머리", "chest": "몸통", "arms": "팔", "waist": "허리",
    "legs": "다리", "weapon": "무기", "talisman": "호석",
}

