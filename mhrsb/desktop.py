from __future__ import annotations

import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import perf_counter, time_ns
from uuid import uuid4
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .desktop_inventory import InventoryPanel
from .inventory_import import make_augment_copy
from .desktop_widgets import (
    PART_NAMES, configure_theme, display_skills, display_slots, replace_rows, table,
)
from .domain import OptionalSkill, PARTS, parse_problem, read_problem_data
from .pruning import prune_search_candidates
from .solver import Result, find_alternative_builds, solve
from .theory import Prepared, TheoryOptions, prepare
from .validation import levels_with_free_slots


TITLE = "몬헌 선브레이크 · 스킬 시뮬레이터"
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "inventory.json"
CATALOG = Path(__file__).resolve().parents[1] / "data" / "steam_inventory.json"
DEMO_ID = "synthetic-fixture-v1"
DEMO_NAMES = {
    "head-base": "예제 기본 투구", "head-augmented-copy": "예제 연성 투구",
    "chest-base": "예제 몸통", "arms-base": "예제 팔", "waist-base": "예제 허리",
    "legs-base": "예제 다리", "talisman-owned": "예제 보유 호석",
    "attack-2": "공격주", "attack-plus-4": "공격주Ⅱ",
}
STATUS = {
    "optimal": "최적해 확인", "feasible": "가능한 조합 · 최적성 미확인",
    "infeasible": "조건을 충족하는 조합 없음", "unknown": "제한 시간 내 판정하지 못함",
    "cancelled": "탐색 중지됨",
}
THEORY_STATUS = STATUS | {
    "optimal": "이론 표본 범위 최적해",
    "infeasible": "이론 표본 범위에서 조합 없음",
}
DEFAULT_SEARCH_SECONDS = 15
MAX_COMBINATIONS = 5


def search_seconds(text):
    try:
        seconds = float(text)
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("탐색 시간은 0 이상의 숫자로 입력하세요. 0초는 무제한입니다.")
    return seconds


def search_with_options(problem, method, deadline, options, locked_parts, stop=None, progress=None,
                        *, on_build=None, multiple=False, shared_inventory=None, solver_workers=1,
                        on_preview=None):
    try:
        if shared_inventory is None:
            if progress:
                progress("검색 후보 준비")
            prepared = prepare(problem, options, locked_parts=locked_parts, deadline=deadline,
                               stop=stop, progress=progress)
        else:
            shared = shared_inventory.problem
            prepared = replace(shared_inventory, problem=replace(
                problem, armor=shared.armor, talismans=shared.talismans,
            ))
        if progress:
            progress("장비 후보 정리")
        search_problem = prune_search_candidates(prepared.problem, deadline=deadline,
                                                 stop=stop, locked_parts=locked_parts)
    except InterruptedError:
        return Result("cancelled", None, problem.objective_ceiling), Prepared(problem, {})
    except TimeoutError:
        return Result("unknown", None, problem.objective_ceiling), Prepared(problem, {})
    remaining = deadline - perf_counter()
    if remaining <= 0:
        return Result("unknown", None, problem.objective_ceiling), prepared
    builds = {}
    stage = "최적성 확인 중"

    def collect(build):
        key = (tuple(sorted(build.armor.items())), build.talisman)
        previous = builds.get(key)
        if previous is None or combination_order(build) > combination_order(previous):
            builds[key] = build
            if previous is None and progress:
                progress(f"{stage} · 유효 장비 조합 {len(builds)}개 발견")
            if on_preview is not None:
                preview = Result("feasible", build, problem.objective_ceiling)
                on_preview(displayed_combinations(preview, builds.values()), prepared)

    result = solve(search_problem, method, None if math.isinf(remaining) else remaining,
                   stop=stop, progress=progress, on_build=collect if multiple else on_build,
                   workers=solver_workers)
    if not multiple:
        return result, prepared
    if result.build is None:
        if builds and result.status in ("unknown", "cancelled"):
            status = "feasible" if result.status == "unknown" else result.status
            return displayed_combinations(replace(result, status=status), builds.values()), prepared
        return result, prepared
    collect(result.build)
    missing = MAX_COMBINATIONS - len(builds)
    if method == "cp-sat" and missing > 0 and perf_counter() < deadline and (stop is None or not stop.is_set()):
        stage = "대안 조합 탐색 중"
        if progress:
            progress(stage)
        for build in find_alternative_builds(prepared.problem, tuple(builds.values()), deadline=deadline,
                                             stop=stop, limit=missing, workers=solver_workers):
            collect(build)
    return displayed_combinations(result, builds.values()), prepared


def displayed_combinations(result, builds):
    ordered = sorted(builds, key=combination_order, reverse=True)
    displayed = ordered[:MAX_COMBINATIONS]
    roomy = max(ordered, key=lambda build: combination_order(build)[2:])
    if roomy not in displayed:
        displayed[-1] = roomy
    return replace(result, build=displayed[0], alternatives=tuple(displayed[1:]))


def combination_order(build):
    return (build.score, build.gear_extra_levels, len(build.empty_slots),
            tuple(sorted((slot.size for slot in build.empty_slots), reverse=True)))


def extra_worker_choices():
    cpu_count = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    automatic = min(8, cpu_count)
    choices = {f"자동 · {automatic}개": automatic}
    if cpu_count > automatic:
        choices[f"최대 · {cpu_count}개"] = cpu_count
    return choices


class _ExtraProbeStop:
    def __init__(self, user_stop, batch_stop, skill_stop):
        self.user_stop = user_stop
        self.batch_stop = batch_stop
        self.skill_stop = skill_stop

    def is_set(self):
        return (self.batch_stop.is_set() or self.skill_stop.is_set()
                or self.user_stop is not None and self.user_stop.is_set())


def find_extra_skills(problem, method, seconds, options=TheoryOptions(), locked_parts=(), stop=None,
                      progress=None, *, known_build=None, workers=None):
    """Search distinct skills in parallel and share verified builds."""
    deadline = perf_counter() + (seconds or math.inf)
    candidates = {skill: cap for skill, cap in sorted(problem.caps.items())
                  if problem.required.get(skill, 0) < cap}
    if not candidates:
        return [], "추가로 올릴 수 있는 대상 스킬 없음"

    labels = THEORY_STATUS if options.enabled else STATUS
    levels = {skill: problem.required.get(skill, 0) for skill in candidates}
    confirmed = set()
    seen_builds = set()
    lock = Lock()
    batch_stop = Event()
    active = {}

    def reuse_build(build):
        key = (tuple(sorted(build.armor.items())), build.talisman, build.decorations)
        with lock:
            if key in seen_builds:
                return
            seen_builds.add(key)
            unresolved = {skill: cap for skill, cap in candidates.items() if skill not in confirmed}
            for skill, level in levels_with_free_slots(problem, build, unresolved).items():
                levels[skill] = max(levels[skill], level)
                if levels[skill] == candidates[skill]:
                    confirmed.add(skill)
                    if skill in active:
                        active[skill][0].set()

    if known_build is not None:
        if progress:
            progress("빈 슬롯과 보유 장식주 확인")
        reuse_build(known_build)
    shared_inventory = None
    prepared_ok = True
    if options.enabled and len(confirmed) < len(candidates):
        if progress:
            progress("전체 추가 스킬에 쓸 이론 후보 준비")
        try:
            # Keep the profiles relevant to every target that a later probe may request.
            shared_inventory = prepare(replace(problem, rank_extra_gear=True), options,
                                       locked_parts=locked_parts, deadline=deadline, stop=stop)
        except (InterruptedError, TimeoutError):
            prepared_ok = False

    if known_build is None and prepared_ok and (stop is None or not stop.is_set()):
        if progress:
            progress("빈 슬롯을 확인할 기본 조합 검색")
        started = perf_counter()
        seed_deadline = min(deadline, started + min(2.0, (deadline - started) / 4))
        base, _ = search_with_options(replace(problem, optional={}), method, seed_deadline,
                                      options, locked_parts, stop, on_build=reuse_build,
                                      shared_inventory=shared_inventory)
        if base.status == "infeasible":
            return [], labels["infeasible"]
        if base.build is not None:
            reuse_build(base.build)

    pending = deque(skill for skill in candidates if skill not in confirmed)
    cpu_budget = workers if workers is not None else max(extra_worker_choices().values())
    cpu_budget = max(1, cpu_budget) if method == "cp-sat" else 1
    # Keep enough independent searches moving while giving CP-SAT several strategies per task.
    usual_per_probe = 4 if cpu_budget >= 8 else 1
    worker_count = min(cpu_budget // usual_per_probe, len(pending)) if prepared_ok else 0

    def run_worker():
        while perf_counter() < deadline and not batch_stop.is_set() and (stop is None or not stop.is_set()):
            with lock:
                while pending and pending[0] in confirmed:
                    pending.popleft()
                if not pending:
                    return
                skill = pending.popleft()
                higher_only = bool(seen_builds)
                required = problem.required | {skill: levels[skill] + 1} if higher_only else problem.required
                unfinished = 1 + len(active) + sum(item not in confirmed for item in pending)
                parallel_probes = min(worker_count, unfinished)
                busy_cpus = sum(count for _, count in active.values())
                solver_workers = min(cpu_budget - busy_cpus, cpu_budget // parallel_probes)
                skill_stop = Event()
                active[skill] = (skill_stop, solver_workers)
            probe = replace(problem, required=required, optional={skill: OptionalSkill(candidates[skill], 1)})

            def show_phase(phase):
                with lock:
                    checked = len(confirmed)
                progress(f"CPU 한도 {cpu_budget}개 · {skill} 워커 {solver_workers}개 · "
                         f"최대 레벨 확인 {checked}/{len(candidates)}개 · {phase}")

            try:
                result, _ = search_with_options(
                    probe, method, deadline, options, locked_parts,
                    stop if method == "milp" else _ExtraProbeStop(stop, batch_stop, skill_stop),
                    show_phase if progress else None, on_build=reuse_build,
                    shared_inventory=shared_inventory, solver_workers=solver_workers,
                )
                if result.build is not None:
                    reuse_build(result.build)
            except Exception:
                batch_stop.set()
                raise

            with lock:
                active.pop(skill)
                if result.status == "infeasible" and not higher_only:
                    batch_stop.set()
                    return
                if (result.status in ("optimal", "infeasible")
                        or result.upper_bound is not None and result.upper_bound <= levels[skill]):
                    confirmed.add(skill)

    if worker_count == 1:
        run_worker()
    elif worker_count > 1:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [executor.submit(run_worker) for _ in range(worker_count)]
            for future in futures:
                future.result()

    if batch_stop.is_set():
        return [], labels["infeasible"]
    rows = [(skill, levels[skill], labels["optimal" if skill in confirmed else "feasible"])
            for skill in candidates if levels[skill] > problem.required.get(skill, 0)]
    return rows, f"최대 레벨 확인 {len(confirmed)}/{len(candidates)}개"


class Desktop:
    def __init__(self, root, saved_directory=None, inventory_path=CATALOG):
        self.root = root
        self.root.title(TITLE)
        self.root.geometry("1120x760")
        self.root.minsize(960, 700)
        configure_theme(root)

        self.method = "cp-sat" if find_spec("ortools") is not None else "exhaustive"
        self.raw = {}
        self.display_names = {}
        self.filename = None
        self.dirty = False
        self.busy = False
        self.search_stop = None
        self.search_started = 0.0
        self.search_limit = DEFAULT_SEARCH_SECONDS
        self.revision = 0
        self.last_result = None
        self.theory_items = {}
        self.last_theory = False
        self.saved_directory = saved_directory
        self.saved = []
        self.results = Queue()
        self.combination_previews = Queue()
        self.combination_previewed = False
        self.progress_events = Queue()
        self.query = tk.StringVar()
        self.level = tk.StringVar()
        self.level_hint = tk.StringVar(value="스킬을 선택하세요.")
        self.goal_kind = tk.StringVar(value="필수")
        self.slot_vars = [tk.StringVar(value="없음") for _ in range(3)]
        self.reserve_vars = [tk.StringVar(value="0") for _ in range(4)]
        self.theory_talisman = tk.BooleanVar(value=False)
        self.theory_armor = tk.BooleanVar(value=False)
        self.source = tk.StringVar()
        self.status = tk.StringVar(value="검색 대기")
        self.metrics = tk.StringVar()
        self.goal_count = tk.StringVar()
        self.search_stats = tk.StringVar()
        self.time_limit = tk.StringVar(value=str(DEFAULT_SEARCH_SECONDS))
        self.extra_worker_options = extra_worker_choices()
        self.extra_worker_mode = tk.StringVar(value=next(reversed(self.extra_worker_options)))
        self.activity_text = tk.StringVar()

        shell = ttk.Frame(root, style="Back.TFrame", padding=(20, 16))
        shell.pack(fill="both", expand=True)
        self.make_header(shell)
        self.pages = ttk.Notebook(shell)
        self.pages.pack(fill="both", expand=True)
        search_page = ttk.Frame(self.pages, padding=14)
        self.pages.add(search_page, text="스킬 검색")
        self.inventory = InventoryPanel(self.pages, lambda: self.raw, self.update_inventory, self.name_for)
        self.pages.add(self.inventory, text="보유 장비")
        self.make_saved_page()
        self.make_search_page(search_page)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.load_data(read_problem_data(inventory_path))
        self.load_saved_builds()
        self.root.after(60, self.poll_results)

    def make_header(self, parent):
        header = ttk.Frame(parent, style="Back.TFrame")
        header.pack(fill="x", pady=(0, 12))
        heading = ttk.Frame(header, style="Back.TFrame")
        heading.pack(side="left")
        ttk.Label(heading, text="선브레이크 스킬 시뮬레이터", style="Hero.TLabel").pack(anchor="w")
        ttk.Label(heading, textvariable=self.source, style="Subtitle.TLabel").pack(anchor="w")
        actions = ttk.Frame(header, style="Back.TFrame")
        actions.pack(side="right", anchor="n", pady=4)
        for label, command in (
            ("예제", self.open_example), ("기본 목록", self.new_inventory),
            ("불러오기", self.open_file), ("저장", self.save_file),
        ):
            ttk.Button(actions, text=label, command=command).pack(side="left", padx=(6, 0))

    def make_search_page(self, parent):
        parent.columnconfigure(0, weight=5, uniform="pane")
        parent.columnconfigure(1, weight=6, uniform="pane")
        parent.rowconfigure(2, weight=1)

        options = ttk.Frame(parent)
        options.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        ttk.Label(options, text="무기 슬롯").pack(side="left", padx=(0, 8))
        for choice in self.slot_vars:
            combo = ttk.Combobox(options, textvariable=choice, values=("없음", "1", "2", "3", "4"),
                                 state="readonly", width=4)
            combo.pack(side="left", padx=(0, 5))
            combo.bind("<<ComboboxSelected>>", self.on_slots)
        ttk.Label(options, text="빈 슬롯 확보").pack(side="left", padx=(13, 7))
        for size, choice in enumerate(self.reserve_vars, start=1):
            ttk.Label(options, text=f"Lv{size}", style="Muted.TLabel").pack(side="left", padx=(4, 2))
            combo = ttk.Combobox(options, textvariable=choice, values=tuple(range(22)),
                                 state="readonly", width=3)
            combo.pack(side="left")
            combo.bind("<<ComboboxSelected>>", self.on_slots)
        duration = ttk.Frame(options)
        duration.pack(side="right")
        ttk.Label(duration, text="탐색 시간").pack(side="left", padx=(0, 5))
        self.time_picker = ttk.Combobox(duration, textvariable=self.time_limit,
                                       values=("0", "5", "15", "30", "60", "120"), width=5)
        self.time_picker.pack(side="left")
        ttk.Label(duration, text="초 · 0은 무제한", style="Muted.TLabel").pack(side="left", padx=(5, 0))

        theory = ttk.Frame(parent)
        theory.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 11))
        ttk.Label(theory, text="후보 추가").pack(side="left", padx=(0, 8))
        self.theory_buttons = []
        for name, choice in (("이론 괴이호석", self.theory_talisman), ("이론 괴이연성", self.theory_armor)):
            button = ttk.Checkbutton(theory, text=name, variable=choice, command=self.invalidate)
            button.pack(side="left", padx=(0, 12))
            self.theory_buttons.append(button)
        ttk.Label(theory, text="표본 범위에서 검색", style="Muted.TLabel").pack(side="left")
        worker_options = ttk.Frame(theory)
        worker_options.pack(side="right")
        ttk.Label(worker_options, text="CPU 워커").pack(side="left", padx=(0, 5))
        ttk.Combobox(worker_options, textvariable=self.extra_worker_mode,
                     values=tuple(self.extra_worker_options), state="readonly", width=11).pack(side="left")

        left = ttk.Frame(parent)
        left.grid(row=2, column=0, sticky="nsew", padx=(0, 7))
        ttk.Label(left, text="스킬 선택", style="Title.TLabel").pack(anchor="w")
        query_row = ttk.Frame(left)
        query_row.pack(fill="x", pady=(7, 4))
        ttk.Label(query_row, text="이름 검색").pack(side="left", padx=(0, 6))
        ttk.Entry(query_row, textvariable=self.query).pack(side="left", fill="x", expand=True)
        self.query.trace_add("write", lambda *_: self.refresh_skills())
        host, self.skill_table = table(left, [
            ("skill", "스킬", 150, True), ("cap", "최대", 54, False),
            ("required", "필수", 82, False), ("optional", "선택", 82, False),
        ], height=5)
        host.pack(fill="both", expand=True)
        for key in ("required", "optional"):
            self.skill_table.column(key, anchor="center")
            self.skill_table.heading(key, anchor="center")
        self.skill_table.bind("<<TreeviewSelect>>", self.on_skill)
        self.skill_table.bind("<minus>", lambda _: self.step_level(-1))
        self.skill_table.bind("<plus>", lambda _: self.step_level(1))

        action = ttk.Frame(left)
        action.pack(fill="x", pady=8)
        self.kind_picker = ttk.Combobox(action, textvariable=self.goal_kind,
                                        values=("필수", "선택"), state="readonly", width=5)
        self.kind_picker.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.kind_picker.bind("<<ComboboxSelected>>", self.on_skill)
        controls = ttk.Frame(action)
        controls.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        action.columnconfigure(1, weight=1)
        self.level_up = ttk.Button(controls, text="▲", style="Level.TButton",
                                   command=lambda: self.step_level(1))
        self.level_up.pack(fill="x")
        self.level_picker = ttk.Entry(controls, textvariable=self.level, justify="center", width=12)
        self.level_picker.pack(fill="x", pady=2)
        self.level_picker.bind("<Return>", lambda _: self.add_goal())
        self.level_down = ttk.Button(controls, text="▼", style="Level.TButton",
                                     command=lambda: self.step_level(-1))
        self.level_down.pack(fill="x")
        self.add_button = ttk.Button(action, text="조건 적용", command=self.add_goal)
        self.add_button.grid(row=0, column=2, sticky="e")
        ttk.Label(action, textvariable=self.level_hint, style="Muted.TLabel").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(3, 0),
        )
        self.enable_level_editor(False)

        goals_head = ttk.Frame(left)
        goals_head.pack(fill="x", pady=(2, 4))
        ttk.Label(goals_head, textvariable=self.goal_count, style="Title.TLabel").pack(side="left")
        ttk.Button(goals_head, text="선택 삭제", command=self.remove_goal).pack(side="right")
        host, self.goal_table = table(left, [
            ("skill", "스킬", 155, True), ("kind", "구분", 75, False), ("lv", "목표", 72, False),
        ], height=4, selectmode="extended")
        host.pack(fill="both", expand=True)
        self.goal_table.bind("<Delete>", lambda _: self.remove_goal())

        footer = ttk.Frame(left)
        footer.pack(fill="x", pady=(10, 0))
        self.search_button = ttk.Button(footer, text="조합 검색", command=self.start_search,
                                        style="Search.TButton")
        self.search_button.pack(side="left")
        self.extra_button = ttk.Button(footer, text="추가 스킬 검색",
                                       command=lambda: self.start_search(extra=True))
        self.extra_button.pack(side="left", padx=6)
        ttk.Button(footer, text="초기화", command=self.reset_goals).pack(side="right")

        right = ttk.Frame(parent)
        right.grid(row=2, column=1, sticky="nsew", padx=(9, 0))
        ttk.Label(right, textvariable=self.status, style="Gold.TLabel").pack(anchor="w")
        ttk.Label(right, textvariable=self.metrics, style="Muted.TLabel").pack(anchor="w", pady=(2, 6))
        self.activity = ttk.Frame(right)
        ttk.Label(self.activity, textvariable=self.activity_text, style="Muted.TLabel").pack(side="left")
        self.stop_button = ttk.Button(self.activity, text="탐색 중지", command=self.stop_search)
        self.stop_button.pack(side="right", padx=(8, 0))
        self.search_progress = ttk.Progressbar(self.activity, mode="indeterminate", length=85)
        self.search_progress.pack(side="right")
        self.result_tabs = ttk.Notebook(right)
        self.result_tabs.pack(fill="both", expand=True)
        gear_tab = ttk.Frame(self.result_tabs, padding=(4, 7, 4, 4))
        skill_tab = ttk.Frame(self.result_tabs, padding=(4, 7, 4, 4))
        extra_tab = ttk.Frame(self.result_tabs, padding=(4, 7, 4, 4))
        theory_tab = ttk.Frame(self.result_tabs, padding=(4, 7, 4, 4))
        for tab, label in ((gear_tab, "장비·장식주"), (skill_tab, "최종 스킬"), (extra_tab, "추가 가능 스킬")):
            self.result_tabs.add(tab, text=label)
        self.result_tabs.add(theory_tab, text="이론 내역")
        self.combination_results = []
        self.combination_context = None
        self.combination_bar = ttk.Frame(gear_tab)
        self.combination_count = tk.StringVar()
        ttk.Label(self.combination_bar, textvariable=self.combination_count).pack(anchor="w", pady=(0, 3))
        self.combination_picker = ttk.Combobox(self.combination_bar, state="readonly")
        self.combination_picker.pack(fill="x")
        self.combination_picker.bind("<<ComboboxSelected>>", self.select_combination)
        self.equipped_extra_label = ttk.Label(gear_tab, style="Muted.TLabel", wraplength=390,
                                              justify="left")
        host, self.gear_table = table(gear_tab, [
            ("part", "부위", 52, False), ("item", "장비", 133, True),
            ("slots", "슬롯", 92, False), ("deco", "장식주 / 빈 슬롯", 190, True),
        ], height=8)
        host.pack(fill="both", expand=True)
        host, self.final_table = table(skill_tab, [
            ("skill", "스킬", 150, True), ("source", "장비 / 장식주", 110, False),
            ("total", "유효 레벨", 105, False), ("goal", "조건", 75, True),
        ], height=8)
        host.pack(fill="both", expand=True)
        ttk.Label(extra_tab, text="필수 조건 유지 · 더블 클릭으로 조건 추가",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 8))
        host, self.extra_table = table(extra_tab, [
            ("skill", "스킬", 145, True), ("level", "도달", 58, False),
            ("status", "검증 상태", 182, True),
        ], height=8)
        host.pack(fill="both", expand=True)
        self.extra_table.bind("<Double-1>", self.use_extra_skill)
        self.extra_table.bind("<Return>", self.use_extra_skill)
        host, self.theory_table = table(theory_tab, [
            ("part", "부위·방식", 150, True),
            ("skills", "요구 스킬 / 연성 변화", 162, True),
            ("slots", "슬롯", 136, True),
        ], height=8)
        host.pack(fill="both", expand=True)

        actions = ttk.Frame(right)
        actions.pack(fill="x", pady=(10, 0))
        for label, command in (
            ("선택 장비 고정", lambda: self.set_armor("fixed")),
            ("선택 장비 제외", lambda: self.set_armor("excluded")),
            ("고정·제외 해제", self.clear_armor_filters), ("마이 세트에 저장", self.save_build),
        ):
            ttk.Button(actions, text=label, command=command).pack(side="left", padx=(0, 4))
        ttk.Label(right, textvariable=self.search_stats, style="Muted.TLabel").pack(anchor="w", pady=(6, 0))

    def make_saved_page(self):
        page = ttk.Frame(self.pages, padding=16)
        self.pages.add(page, text="마이 세트")
        toolbar = ttk.Frame(page)
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Label(toolbar, text="저장한 세트", style="Title.TLabel").pack(side="left")
        ttk.Button(toolbar, text="텍스트로 내보내기", command=self.export_build).pack(side="right")
        host, self.saved_table = table(page, [
            ("name", "세트", 130, False), ("skills", "최종 스킬", 350, True),
            ("score", "점수", 75, False), ("status", "검색 상태", 135, False),
        ], height=6)
        host.pack(fill="x")
        self.saved_table.bind("<<TreeviewSelect>>", self.preview_build)
        host, self.saved_gear = table(page, [
            ("part", "부위", 70, False), ("item", "장비", 200, True),
            ("slots", "슬롯", 140, False), ("deco", "장식주 / 빈 슬롯", 240, True),
        ], height=8)
        host.pack(fill="both", expand=True, pady=(9, 0))
        ttk.Label(page, text="저장한 세트는 다음 실행에서도 열 수 있습니다.",
                  style="Muted.TLabel").pack(anchor="w", pady=(8, 0))

    def name_for(self, item_id):
        return self.display_names.get(item_id, item_id)

    def refresh_display_names(self):
        if self.raw["dataset"] == DEMO_ID:
            self.display_names = DEMO_NAMES
            return
        equipment = [item for pieces in self.raw["armor"].values() for item in pieces]
        equipment += self.raw.get("talismans", []) + self.raw.get("decorations", [])
        names = [(item["id"], item.get("name", item["id"]), item.get("sex", "both"))
                 for item in equipment]
        counters = Counter((name, sex) for _, name, sex in names)
        self.display_names = {}
        for identifier, name, sex in names:
            label = {"male": "남성", "female": "여성"}.get(sex)
            suffix = [label] if label else []
            if counters[name, sex] > 1:
                suffix.append(identifier.rsplit("-", 1)[-1])
            self.display_names[identifier] = f"{name} ({' · '.join(suffix)})" if suffix else name

    def load_data(self, raw, filename=None):
        problem = parse_problem(raw)
        self.raw = raw
        self.refresh_display_names()
        supported = problem.skill_model == "steam_v16"
        if not supported:
            self.theory_talisman.set(False)
            self.theory_armor.set(False)
        for button in self.theory_buttons:
            button.state(["!disabled" if supported else "disabled"])
        self.filename = filename
        self.dirty = False
        self.query.set("")
        for index, choice in enumerate(self.slot_vars):
            choice.set(str(problem.weapon_slots[index]) if index < len(problem.weapon_slots) else "없음")
        for size, choice in enumerate(self.reserve_vars, start=1):
            choice.set(str(problem.reserved_slots.count(size)))
        self.inventory.refresh()
        self.refresh_goals()
        self.update_source()
        self.invalidate()

    def maybe_discard(self):
        return not self.dirty or messagebox.askyesno(
            "보유 목록 변경", "저장하지 않은 변경을 버릴까요?", parent=self.root,
        )

    def open_example(self):
        if self.maybe_discard():
            self.load_data(read_problem_data(EXAMPLE))

    def new_inventory(self):
        if self.maybe_discard():
            self.load_data(read_problem_data(CATALOG))
            self.pages.select(self.inventory)
            self.inventory.category.set("방어구")
            self.inventory.on_category()

    def open_file(self):
        if not self.maybe_discard():
            return
        path = filedialog.askopenfilename(parent=self.root, title="보유 장비 불러오기",
                                          filetypes=[("JSON", "*.json"), ("모든 파일", "*.*")])
        if not path:
            return
        try:
            self.load_data(read_problem_data(Path(path)), Path(path))
        except (OSError, ValueError) as exc:
            messagebox.showerror("불러오기 실패", str(exc), parent=self.root)

    def save_file(self):
        path = filedialog.asksaveasfilename(parent=self.root, title="보유 장비 저장",
                                           initialfile=self.filename.name if self.filename else "inventory.json",
                                           defaultextension=".json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            parse_problem(self.raw)
            Path(path).write_text(json.dumps(self.raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, ValueError) as exc:
            messagebox.showerror("저장 실패", str(exc), parent=self.root)
            return
        self.filename = Path(path)
        self.dirty = False
        self.update_source()

    def update_source(self):
        source = "가상 장비 예제" if self.raw["dataset"] == DEMO_ID else self.raw["dataset"]
        filename = f" · {self.filename.name}" if self.filename else ""
        solver = "CP-SAT" if self.method == "cp-sat" else (
            "CP-SAT 설치 필요" if self.raw["skill_model"] == "steam_v16" else "완전 탐색"
        )
        dirty = " · 수정됨" if self.dirty else ""
        self.source.set(f"Steam판 · {source}{filename}{dirty} · {solver}")

    def update_inventory(self, raw):
        parse_problem(raw)
        self.raw = raw
        self.refresh_display_names()
        self.refresh_goals()
        self.on_edit()

    def on_edit(self):
        self.dirty = True
        self.update_source()
        self.invalidate()

    def invalidate(self):
        self.revision += 1
        self.last_result = None
        self.theory_items = {}
        self.equipped_extra_label.pack_forget()
        self.combination_bar.pack_forget()
        self.combination_picker.set("")
        self.combination_results = []
        self.combination_context = None
        for view in (self.gear_table, self.final_table, self.extra_table, self.theory_table):
            replace_rows(view, [])
        if self.busy:
            self.stop_search()
        else:
            self.status.set("검색 대기")
        self.metrics.set("")
        fixed = len(self.raw.get("fixed_armor", {}))
        excluded = len(self.raw.get("excluded_armor", []))
        self.search_stats.set(f"고정 방어구 {fixed}개 · 제외 방어구 {excluded}개")

    def on_slots(self, _event=None):
        self.raw["weapon_slots"] = [int(value.get()) for value in self.slot_vars if value.get() != "없음"]
        self.raw["reserved_slots"] = [
            size for size, value in enumerate(self.reserve_vars, start=1) for _ in range(int(value.get()))
        ]
        self.on_edit()

    def refresh_skills(self):
        if not hasattr(self, "skill_table"):
            return
        query = "".join(self.query.get().casefold().split())
        required = self.raw.get("required_skills", {})
        optional = self.raw.get("optional_skills", {})
        selected = self.skill_table.selection()
        scroll = self.skill_table.yview()[0]
        self.skill_table.delete(*self.skill_table.get_children())
        for skill, cap in sorted(self.raw.get("skill_caps", {}).items()):
            if query in "".join(skill.casefold().split()):
                required_level = required.get(skill, 0)
                optional_level = optional.get(skill, {}).get("target", 0)
                self.skill_table.insert("", "end", iid=f"skill:{skill}", values=(
                    skill, f"Lv{cap}", f"Lv{required_level}" if required_level else "—",
                    f"Lv{optional_level}" if optional_level else "—",
                ))
        self.skill_table.yview_moveto(scroll)
        if selected and self.skill_table.exists(selected[0]):
            self.skill_table.selection_set(selected[0])
        else:
            self.enable_level_editor(False)

    def enable_level_editor(self, enabled):
        for widget in (self.level_picker, self.level_up, self.level_down, self.add_button):
            widget.state(["!disabled" if enabled else "disabled"])
        if not enabled:
            self.level.set("")
            self.level_hint.set("스킬을 선택하세요.")

    def stored_level(self, skill):
        if self.goal_kind.get() == "필수":
            return self.raw.get("required_skills", {}).get(skill, 0)
        return self.raw.get("optional_skills", {}).get(skill, {}).get("target", 0)

    def on_skill(self, _event=None):
        selected = self.skill_table.selection()
        if not selected:
            self.enable_level_editor(False)
            return
        skill = selected[0].removeprefix("skill:")
        self.level.set(str(self.stored_level(skill)))
        self.level_hint.set(f"{skill} · 최대 Lv{self.raw['skill_caps'][skill]} · Enter로 적용")
        self.enable_level_editor(True)

    def add_goal(self):
        selected = self.skill_table.selection()
        if not selected:
            return
        skill = selected[0].removeprefix("skill:")
        cap = self.raw["skill_caps"][skill]
        try:
            level = int(self.level.get())
        except ValueError:
            level = -1
        if not 0 <= level <= cap:
            self.level_hint.set(f"0~{cap} 사이의 정수를 입력하세요.")
            return
        self.set_goal(skill, self.goal_kind.get(), level)

    def step_level(self, step):
        selected = self.skill_table.selection()
        if not selected:
            return
        skill = selected[0].removeprefix("skill:")
        try:
            level = int(self.level.get())
        except ValueError:
            level = self.stored_level(skill)
        adjusted = min(self.raw["skill_caps"][skill], max(0, level + step))
        self.set_goal(skill, self.goal_kind.get(), adjusted)

    def set_goal(self, skill, kind, level):
        if kind == "필수":
            goals = self.raw.setdefault("required_skills", {})
            value = level
        else:
            goals = self.raw.setdefault("optional_skills", {})
            value = {"target": level, "weight": goals.get(skill, {}).get("weight", 1)}
        if level:
            goals[skill] = value
        else:
            goals.pop(skill, None)
        self.level.set(str(level))
        self.level_hint.set(f"{skill} · 최대 Lv{self.raw['skill_caps'][skill]} · Enter로 적용")
        self.refresh_goals()
        self.on_edit()

    def use_extra_skill(self, _event=None):
        selected = self.extra_table.selection()
        if not selected:
            return
        skill, level, _ = self.extra_table.item(selected[0], "values")
        self.raw.setdefault("required_skills", {})[skill] = int(level[2:])
        self.refresh_goals()
        self.on_edit()
        self.result_tabs.select(0)

    def remove_goal(self):
        selected = self.goal_table.selection()
        if not selected:
            return
        for item in selected:
            skill, kind, _ = self.goal_table.item(item, "values")
            self.raw["required_skills" if kind == "필수" else "optional_skills"].pop(skill)
        self.refresh_goals()
        self.on_edit()

    def reset_goals(self):
        self.raw["required_skills"] = {}
        self.raw["optional_skills"] = {}
        for choice in self.slot_vars:
            choice.set("없음")
        for choice in self.reserve_vars:
            choice.set("0")
        self.refresh_goals()
        self.on_slots()

    def refresh_goals(self):
        required = self.raw.get("required_skills", {})
        optional = self.raw.get("optional_skills", {})
        rows = [(skill, "필수", f"Lv{level}") for skill, level in sorted(required.items())]
        rows.extend((skill, "선택", f"Lv{item['target']}") for skill, item in sorted(optional.items()))
        replace_rows(self.goal_table, rows)
        self.goal_count.set(f"선택한 조건 ({len(rows)})")
        self.refresh_skills()

    def start_search(self, extra=False):
        if self.busy:
            return
        try:
            seconds = search_seconds(self.time_limit.get())
            problem = parse_problem(deepcopy(self.raw))
        except ValueError as exc:
            self.status.set("입력 확인")
            self.metrics.set(str(exc))
            return
        if problem.skill_model == "steam_v16" and self.method != "cp-sat":
            self.status.set("CP-SAT 설치 필요")
            self.metrics.set("Windows 실행 파일을 사용하거나 현재 Python에 OR-Tools를 설치하세요.")
            return
        self.busy = True
        self.combination_previewed = False
        stop = self.search_stop = Event()
        self.search_started = perf_counter()
        self.search_limit = seconds
        revision = self.revision
        for button in (self.search_button, self.extra_button):
            button.state(["disabled"])
        self.stop_button.state(["!disabled"])
        self.activity.pack(fill="x", before=self.result_tabs, pady=(0, 6))
        self.search_progress.start(55)
        self.update_search_clock()
        self.status.set("추가 스킬 탐색 중" if extra else "조합 탐색 중")
        self.metrics.set("검색 조건 확인")
        options = TheoryOptions(self.theory_talisman.get(), self.theory_armor.get())
        locked_parts = tuple(self.raw.get("fixed_armor", {}))
        known_build = self.last_result.build if extra and self.last_result else None
        workers = self.extra_worker_options[self.extra_worker_mode.get()]

        def progress(phase):
            self.progress_events.put((revision, phase))

        def work():
            start = self.search_started
            try:
                if extra:
                    result = find_extra_skills(problem, self.method, seconds, options, locked_parts, stop,
                                               progress, known_build=known_build, workers=workers)
                else:
                    ranked = replace(problem, rank_extra_gear=True)
                    def preview(result, prepared):
                        self.combination_previews.put((revision, result, perf_counter() - start, prepared, options))

                    result = search_with_options(ranked, self.method, start + (seconds or math.inf),
                                                 options, locked_parts, stop, progress, multiple=True,
                                                 solver_workers=workers, on_preview=preview)
                self.results.put((revision, extra, result, perf_counter() - start, None, options))
            except Exception as exc:
                self.results.put((revision, extra, None, perf_counter() - start, str(exc), options))

        Thread(target=work, daemon=True).start()

    def stop_search(self):
        if self.search_stop is not None:
            self.search_stop.set()
            self.stop_button.state(["disabled"])
            self.status.set("탐색 중지 중")

    def update_search_clock(self):
        elapsed = perf_counter() - self.search_started
        limit = f"{self.search_limit:g}초" if self.search_limit else "무제한"
        self.activity_text.set(f"{elapsed:.1f}초 경과 / {limit}")

    def poll_results(self):
        if self.busy:
            self.update_search_clock()
        while True:
            try:
                revision, phase = self.progress_events.get_nowait()
            except Empty:
                break
            if revision == self.revision and self.busy and not self.search_stop.is_set():
                self.metrics.set(phase)
        preview = None
        while True:
            try:
                event = self.combination_previews.get_nowait()
            except Empty:
                break
            if event[0] == self.revision:
                preview = event[1:]
        if preview is not None and self.busy and not self.search_stop.is_set():
            phase = self.metrics.get()
            selected_tab = self.result_tabs.select() if self.combination_previewed else None
            self.show_result(*preview)
            self.combination_previewed = True
            if selected_tab:
                self.result_tabs.select(selected_tab)
            self.status.set("조합 미리보기 · 탐색 중")
            self.metrics.set(phase)
        try:
            revision, extra, result, elapsed, error, options = self.results.get_nowait()
        except Empty:
            pass
        else:
            stopped = self.search_stop is not None and self.search_stop.is_set()
            self.busy = False
            self.search_stop = None
            self.search_progress.stop()
            self.activity.pack_forget()
            for button in (self.search_button, self.extra_button):
                button.state(["!disabled"])
            if revision == self.revision:
                if error is not None:
                    self.status.set("검색 오류")
                    self.metrics.set(error)
                elif extra:
                    rows, summary = result
                    replace_rows(self.extra_table, [(skill, f"Lv{level}", status) for skill, level, status in rows])
                    self.status.set("추가 스킬 탐색 중지됨" if stopped else "추가 스킬 검색")
                    scope = "이론 표본 · " if options.enabled else ""
                    self.metrics.set(f"{scope}{summary} · {elapsed:.2f}초")
                    self.result_tabs.select(2)
                else:
                    solution, prepared = result
                    self.show_result(solution, elapsed, prepared, options)
            else:
                self.status.set("검색 대기")
        self.root.after(60, self.poll_results)

    def show_result(self, result, elapsed, prepared, options):
        self.combination_results = [result]
        for build in result.alternatives:
            same_rank = (build.score, build.gear_extra_levels) == (
                result.build.score, result.build.gear_extra_levels,
            )
            status = "optimal" if result.status == "optimal" and same_rank else "feasible"
            self.combination_results.append(Result(status, build, result.upper_bound))
        self.combination_context = (elapsed, prepared, options)
        if result.build is not None:
            values = [
                f"{index}번  ·  선택 {item.build.score}  ·  조건 외 {item.build.gear_extra_levels}레벨"
                f"  ·  {self.empty_slot_summary(item.build)}"
                for index, item in enumerate(self.combination_results, start=1)
            ]
            self.combination_count.set(f"조합 {len(values)}개 표시")
            self.combination_picker.configure(values=values)
            self.combination_picker.current(0)
            self.combination_bar.pack(fill="x", before=self.gear_table.master, pady=(0, 7))
        else:
            self.combination_bar.pack_forget()
        self.render_combination(result, elapsed, prepared, options)

    def select_combination(self, _event=None):
        index = self.combination_picker.current()
        if 0 <= index < len(self.combination_results):
            self.render_combination(self.combination_results[index], *self.combination_context, alternative=index > 0)

    @staticmethod
    def empty_slot_summary(build):
        slots = Counter(slot.size for slot in build.empty_slots)
        sizes = " / ".join(f"Lv{size} ×{slots[size]}" for size in sorted(slots, reverse=True))
        return f"빈 슬롯 {sizes}" if sizes else "빈 슬롯 없음"

    def render_combination(self, result, elapsed, prepared, options, *, alternative=False):
        self.last_result = result
        self.theory_items = prepared.items
        self.last_theory = options.enabled
        labels = THEORY_STATUS if options.enabled else STATUS
        self.status.set(labels[result.status])
        if alternative:
            self.status.set("동점 최적해" if result.status == "optimal" else "대안 조합")
        if result.status == "cancelled" and result.build is not None:
            self.status.set("탐색 중지됨 · 현재까지 찾은 조합")
        scope = (f" · 호석 +{prepared.talisman_count:,} / 연성 +{prepared.armor_count:,}"
                 if options.enabled else "")
        self.search_stats.set(f"준비·검색 {elapsed:.2f}초{scope}")
        if result.build is None:
            self.equipped_extra_label.pack_forget()
            replace_rows(self.gear_table, [])
            replace_rows(self.final_table, [])
            replace_rows(self.theory_table, [])
            self.metrics.set(f"{elapsed:.2f}초")
            return
        build = result.build
        rows = self.gear_rows(build)
        replace_rows(self.gear_table, rows)
        replace_rows(self.theory_table, self.theory_rows(build))
        self.result_tabs.select(0)

        equipment = {}
        decorations = {}
        for part, pieces in prepared.problem.armor.items():
            piece = next(row for row in pieces if row.id == build.armor[part])
            self.add_levels(equipment, piece.skills)
        if build.talisman:
            item = next(row for row in prepared.problem.talismans if row.id == build.talisman)
            self.add_levels(equipment, item.skills)
        deco_rows = {row["id"]: row for row in self.raw.get("decorations", [])}
        for placed in build.decorations:
            self.add_levels(decorations, deco_rows[placed.decoration_id]["skills"])
        required = self.raw.get("required_skills", {})
        optional = self.raw.get("optional_skills", {})
        extra = {skill: level for skill, level in build.skill_levels.items()
                 if skill not in required and skill not in optional}
        summary = f"조건 외 스킬  {display_skills(extra)}" if extra else "조건 외 스킬 없음"
        self.equipped_extra_label.configure(text=f"{self.empty_slot_summary(build)}\n{summary}")
        self.equipped_extra_label.pack(fill="x", before=self.gear_table.master, pady=(0, 7))
        skills = []
        for skill, level in build.skill_levels.items():
            labels = ([f"필수 Lv{required[skill]}"] if skill in required else [])
            if skill in optional:
                labels.append(f"선택 Lv{optional[skill]['target']}")
            if skill in extra:
                labels.append("조건 외")
            else:
                target = max(required.get(skill, 0), optional.get(skill, {}).get("target", 0))
                if level > target:
                    labels.append(f"목표 초과 +{level - target}")
            equipment_level = equipment.get(skill, 0) + build.armor_bonuses.get(skill, 0)
            skills.append((skill, f"{equipment_level} / {decorations.get(skill, 0)}",
                           f"Lv{level}", " · ".join(labels)))
        replace_rows(self.final_table, skills)
        detail = f" · 조건 외 장비 스킬 {build.gear_extra_levels}레벨" if prepared.problem.rank_extra_gear else ""
        self.metrics.set(f"선택 점수 {build.score} / 상계 {result.upper_bound}{detail} · {elapsed:.2f}초")

    @staticmethod
    def add_levels(total, levels):
        for skill, level in levels.items():
            total[skill] = total.get(skill, 0) + level

    def gear_rows(self, build):
        used = {(item.slot.owner, item.slot.index): self.name_for(item.decoration_id)
                for item in build.decorations}
        groups = {part: {} for part in PART_NAMES}
        for slot in [item.slot for item in build.decorations] + list(build.empty_slots):
            groups[slot.owner][slot.index] = (slot.size, used.get((slot.owner, slot.index), "빈 슬롯"))
        names = build.armor | {"talisman": build.talisman, "weapon": None}
        rows = []
        for part in (*PARTS, "talisman", "weapon"):
            slots = [groups[part][index] for index in sorted(groups[part])]
            label = self.name_for(names[part]) if names[part] else "—"
            theory = self.theory_items.get(names[part])
            if theory:
                label = f"{self.name_for(theory.base_id)} · 연성" if theory.base_id else theory.title
            details = " · ".join(f"[{size}] {name}" for size, name in slots)
            rows.append((PART_NAMES[part], label, display_slots(size for size, name in slots), details or "—"))
        return rows

    def theory_rows(self, build):
        rows = []
        for part, identifier in (build.armor | {"talisman": build.talisman}).items():
            item = self.theory_items.get(identifier)
            if not item:
                continue
            if item.base_id:
                skills = ", ".join(f"{skill} {delta:+d}" for skill, delta in item.skills.items())
                slots = f"{display_slots(item.previous_slots)} → {display_slots(item.slots)}"
            else:
                skills = ", ".join(f"{skill} Lv{level}" for skill, level in item.skills.items())
                slots = display_slots(item.slots)
            rows.append((f"{PART_NAMES[part]} · {item.method}", skills or "—", slots))
        return rows

    def set_armor(self, mode):
        selected = self.gear_table.selection()
        if not selected or self.last_result is None or self.last_result.build is None:
            return
        index = self.gear_table.index(selected[0])
        if index >= len(PARTS):
            return
        part = PARTS[index]
        gear_id = self.last_result.build.armor[part]
        if gear_id in self.theory_items:
            messagebox.showinfo("이론 장비", "고정·제외는 기본 장비나 등록한 연성본에서 지정하세요.",
                                parent=self.root)
            return
        fixed = self.raw.setdefault("fixed_armor", {})
        exclusions = self.raw.setdefault("excluded_armor", [])
        if mode == "fixed":
            fixed[part] = gear_id
        else:
            if fixed.get(part) == gear_id:
                del fixed[part]
            if gear_id not in exclusions:
                exclusions.append(gear_id)
        self.on_edit()

    def clear_armor_filters(self):
        self.raw.pop("fixed_armor", None)
        self.raw.pop("excluded_armor", None)
        self.on_edit()

    def load_saved_builds(self):
        if self.saved_directory is None:
            return
        errors = 0
        for path in sorted(self.saved_directory.glob("*.json")):
            try:
                stored = json.loads(path.read_text(encoding="utf-8"))
                summary, score, status = stored["summary"], stored["score"], stored["status"]
                gear = stored["gear"]
                if not isinstance(summary, str) or type(score) is not int or status not in STATUS:
                    raise ValueError("invalid saved set")
                if not isinstance(gear, list) or any(
                    not isinstance(row, list) or len(row) != 4 or
                    any(not isinstance(cell, str) for cell in row) for row in gear
                ):
                    raise ValueError("invalid saved gear")
                theory = stored.get("theory", False)
                details = stored.get("details", [])
                if type(theory) is not bool or not isinstance(details, list) or any(
                    not isinstance(row, list) or len(row) != 3 or
                    any(not isinstance(cell, str) for cell in row) for row in details
                ):
                    raise ValueError("invalid theory details")
                self.append_saved(summary, score, status, gear, details, theory)
            except (OSError, ValueError, KeyError, TypeError):
                errors += 1
        if errors:
            self.search_stats.set(f"불러오지 못한 마이 세트 {errors}개")

    def append_saved(self, summary, score, status, gear, details, theory):
        labels = THEORY_STATUS if theory else STATUS
        record = (f"세트 {len(self.saved) + 1}", summary, score, labels[status])
        self.saved.append((record, gear, details))
        return self.saved_table.insert("", "end", values=record)

    def save_build(self):
        if self.last_result is None or self.last_result.build is None:
            return
        build = self.last_result.build
        summary = ", ".join(f"{skill} Lv{level}" for skill, level in build.skill_levels.items())
        status = self.last_result.status
        gear = self.gear_rows(build)
        details = self.theory_rows(build)
        if self.saved_directory is not None:
            try:
                self.saved_directory.mkdir(parents=True, exist_ok=True)
                path = self.saved_directory / f"{time_ns()}-{uuid4().hex}.json"
                data = {"summary": summary, "score": build.score, "status": status, "gear": gear,
                        "theory": self.last_theory, "details": details}
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            except OSError as exc:
                messagebox.showerror("세트 저장 실패", str(exc), parent=self.root)
                return
        item = self.append_saved(summary, build.score, status, gear, details, self.last_theory)
        self.pages.select(2)
        self.saved_table.selection_set(item)
        self.preview_build()

    def selected_build(self):
        selection = self.saved_table.selection()
        return self.saved[self.saved_table.index(selection[0])] if selection else None

    def preview_build(self, _event=None):
        selected = self.selected_build()
        replace_rows(self.saved_gear, selected[1] if selected else [])

    def export_build(self):
        selected = self.selected_build()
        if selected is None:
            return
        info, gear, details = selected
        path = filedialog.asksaveasfilename(parent=self.root, title="마이 세트 내보내기",
                                           defaultextension=".txt", filetypes=[("텍스트", "*.txt")])
        if path:
            try:
                lines = [f"{info[0]} · {info[3]} · 점수 {info[2]}", info[1], ""]
                lines.extend(" | ".join(row) for row in gear)
                if details:
                    lines.extend(("", "이론 내역"))
                    lines.extend(" | ".join(row) for row in details)
                Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
            except OSError as exc:
                messagebox.showerror("내보내기 실패", str(exc), parent=self.root)

    def close(self):
        if self.maybe_discard():
            self.stop_search()
            self.root.destroy()


def smoke_test(root, app, output, catalog=False, theory=False):
    deadline = perf_counter() + 25

    def write_result(data):
        output.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        root.destroy()

    if theory:
        raw = deepcopy(app.raw)
        original = next(piece for piece in raw["armor"]["arms"] if piece["id"] == "armor-arms-430")
        raw["armor"] = {part: [{"id": f"check-{part}"}] for part in PARTS}
        raw["armor"]["arms"] = [original]
        raw["decorations"] = []
        raw["required_skills"] = {"냉기 연성": 1, "복마향명": 1}
        app.load_data(raw)
        app.theory_buttons[0].invoke()
        app.theory_buttons[1].invoke()
        app.search_button.invoke()

        def check_theory():
            if app.busy and perf_counter() < deadline:
                root.after(50, check_theory)
                return
            result = app.last_result
            details = [app.theory_table.item(row, "values") for row in app.theory_table.get_children()]
            if result and result.build:
                app.save_build()
            write_result({
                "solver": app.method, "status": result.status if result else app.status.get(),
                "scope": app.status.get(), "details": details,
                "final": result.build.skill_levels if result and result.build else {},
                "saved_theory_details": len(app.saved[0][2]) if app.saved else 0,
            })

        root.after(50, check_theory)
        return

    if catalog:
        app.inventory.query.set("프라이멀메일")
        base = app.inventory.rows[0]
        app.inventory.set_checks([base], False)
        disabled = parse_problem(app.raw)
        variant = make_augment_copy(base[1])
        variant["skills"]["공격"] = 1
        app.inventory.change(None, ("chest", variant))
        problem = parse_problem(app.raw)
        hidden = base[1]["id"] not in {piece.id for piece in disabled.armor["chest"]}
        found_variant = any(piece.id == variant["id"] for piece in problem.armor["chest"])
        app.inventory.category.set("장식주")
        app.inventory.on_category()
        jewels = len(app.inventory.rows)
        app.inventory.set_checks(app.inventory.rows, False)
        no_jewel = all(item.owned == 0 for item in parse_problem(app.raw).decorations)
        app.inventory.set_checks(app.inventory.rows, True)
        app.raw["fixed_armor"] = {"chest": variant["id"]}
        app.raw["required_skills"] = {"혈기각성": 3}
        app.raw["optional_skills"] = {"공격": {"target": 7}}
        app.start_search()

        def check_catalog():
            if app.busy and perf_counter() < deadline:
                root.after(50, check_catalog)
                return
            result = app.last_result
            write_result({
                "solver": app.method, "armor": sum(map(len, problem.armor.values())),
                "skills": len(problem.caps), "jewels": jewels,
                "unchecked_armor_excluded": hidden, "unchecked_jewels_excluded": no_jewel,
                "augmented_added": found_variant,
                "augmented_selected": bool(result and result.build and result.build.armor["chest"] == variant["id"]),
                "status": result.status if result else app.status.get(),
                "score": result.build.score if result and result.build else None,
            })

        root.after(50, check_catalog)
        return

    app.search_button.invoke()
    def check_extra():
        if app.busy and perf_counter() < deadline:
            root.after(50, check_extra)
            return
        rows = [app.extra_table.item(item, "values") for item in app.extra_table.get_children()]
        extra = next((item for item, row in zip(app.extra_table.get_children(), rows)
                      if row[:2] == ("간파", "Lv2")), None)
        if extra is None:
            write_result({"error": f"추가 스킬 검색 {app.status.get()} {app.metrics.get()}"})
            return
        app.extra_table.selection_set(extra)
        app.use_extra_skill()
        data["extra_skill_applied"] = app.raw["required_skills"].get("간파")
        app.inventory.category.set("장식주")
        app.inventory.refresh()
        jewel = app.inventory.rows[1]
        amended = jewel[1] | {"owned": 0}
        data["inventory_changed"] = app.inventory.change(jewel, (None, amended))
        app.start_search()
        root.after(50, check_infeasible)

    def check_infeasible():
        if app.busy and perf_counter() < deadline:
            root.after(50, check_infeasible)
            return
        data["stock_limited_status"] = app.last_result.status if app.last_result else None
        write_result(data)

    data = {}

    def check():
        if app.busy and perf_counter() < deadline:
            root.after(50, check)
            return
        result = app.last_result
        if result is None or result.build is None or app.status.get() != STATUS["optimal"]:
            write_result({"error": f"{app.status.get()} {app.metrics.get()}"})
            return
        app.save_build()
        data.update({
            "solver": app.method, "status": result.status, "score": result.build.score,
            "gear_rows": len(app.gear_table.get_children()),
            "skill_rows": len(app.final_table.get_children()),
            "saved_rows": len(app.saved_table.get_children()),
            "decoration": result.build.decorations[0].decoration_id,
        })
        app.extra_button.invoke()
        root.after(50, check_extra)

    root.after(50, check)


def main():
    parser = argparse.ArgumentParser(description=TITLE)
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--smoke-test", type=Path, help=argparse.SUPPRESS)
    checks.add_argument("--catalog-smoke-test", type=Path, help=argparse.SUPPRESS)
    checks.add_argument("--theory-smoke-test", type=Path, help=argparse.SUPPRESS)
    checks.add_argument("--controls-smoke-test", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = tk.Tk()
    output = args.smoke_test or args.catalog_smoke_test or args.theory_smoke_test or args.controls_smoke_test
    if output:
        root.withdraw()
    saved_directory = None if output else (
        Path(os.environ.get("LOCALAPPDATA", Path.home())) / "MHRSB_Skill_Simulator" / "sets"
    )
    app = Desktop(root, saved_directory, EXAMPLE if args.smoke_test else CATALOG)
    if args.controls_smoke_test:
        root.after_idle(lambda: controls_smoke_test(root, app, output))
    elif output:
        smoke_test(root, app, output, catalog=args.catalog_smoke_test is not None,
                   theory=args.theory_smoke_test is not None)
    root.mainloop()


def controls_smoke_test(root, app, output):
    app.query.set("공격")
    app.skill_table.selection_set("skill:공격")
    app.on_skill()
    app.level_up.invoke()
    required_up = app.raw["required_skills"].get("공격") == 1
    app.level_down.invoke()
    required_removed = "공격" not in app.raw["required_skills"]
    app.goal_kind.set("선택")
    app.on_skill()
    app.level_picker.delete(0, "end")
    app.level_picker.insert(0, "5")
    app.add_button.invoke()
    typed_level = app.raw["optional_skills"]["공격"]["target"] == 5
    app.theory_armor.set(True)
    app.time_limit.set("0")
    app.search_button.invoke()
    activity_shown = app.busy and app.activity.winfo_manager() == "pack" and "무제한" in app.activity_text.get()
    phase_shown = app.metrics.get() == "검색 조건 확인"
    app.stop_button.invoke()
    deadline = perf_counter() + 5

    def check():
        if app.busy and perf_counter() < deadline:
            root.after(50, check)
            return
        data = {
            "required_up": required_up, "required_removed": required_removed,
            "typed_level": typed_level, "phase_shown": phase_shown, "unlimited_activity": activity_shown,
            "status": app.last_result.status if app.last_result else app.status.get(),
            "ready_again": not app.busy and not app.search_button.instate(["disabled"]),
        }
        output.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        root.destroy()

    root.after(50, check)


if __name__ == "__main__":
    main()

