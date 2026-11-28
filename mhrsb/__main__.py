from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
from time import perf_counter

from .domain import load_problem
from .solver import METHODS, solve


def main() -> int:
    parser = argparse.ArgumentParser(description="몬헌 선브레이크 Steam판 보유 장비 탐색")
    parser.add_argument("input", type=Path, help="보유 장비와 목표 스킬 JSON")
    parser.add_argument("--solver", choices=METHODS, default="exhaustive")
    parser.add_argument("--time-limit", type=float, metavar="SECONDS", help="0이면 시간 제한 없음")
    args = parser.parse_args()
    try:
        problem = load_problem(args.input)
        started = perf_counter()
        result = solve(problem, args.solver, args.time_limit)
    except (OSError, ValueError, ImportError, RuntimeError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 2
    output = {
        "dataset": problem.dataset,
        "solver": args.solver,
        "elapsed_seconds": round(perf_counter() - started, 6),
        **asdict(result),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

