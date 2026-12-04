"""Run the eval suite.

    python run_evals.py --list                    the cases
    python run_evals.py                           offline cases: scripted model, free, seconds
    python run_evals.py --mode live               live cases: the REAL model (needs ANTHROPIC_API_KEY, costs a little)
    python run_evals.py --case not_yours_is_refused
    python run_evals.py --report evals_report.md  also write a Markdown report

Exit code is 0 when every case passes and 1 otherwise, so a build system can use it.
"""

import argparse
import os
import sys

from dotenv import load_dotenv

from bank_agents.config import Settings
from bank_agents.evals import LIVE_CASES, OFFLINE_CASES, render_report, run_suite
from bank_agents.logging_setup import configure_logging
from bank_agents.specialists import SpecialistTeam

load_dotenv()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--case")
    parser.add_argument("--report")
    parser.add_argument("--verbose", action="store_true", help="show the log lines while running")
    args = parser.parse_args()

    cases = OFFLINE_CASES if args.mode == "offline" else LIVE_CASES
    if args.list:
        for c in cases:
            print(f"  {c.name:<42} {c.description}")
        sys.exit(0)

    if args.mode == "live" and not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("Live mode calls the real model: put ANTHROPIC_API_KEY in .env first (offline mode needs no key).")

    import logging
    configure_logging(logging.INFO)
    if not args.verbose:  # keep the console to the results; the cases read the log lines themselves
        for handler in logging.getLogger().handlers:
            handler.setLevel(logging.ERROR)
    with SpecialistTeam(settings=Settings(tool_retry_delay=0)) as team:
        results = run_suite(cases, team, args.mode, only=args.case)

    if not results:
        sys.exit(f"No case named '{args.case}'. Use --list.")
    for r in results:
        print(f"{'PASS' if r.passed else 'FAIL'}  {r.name}  ({r.seconds:.2f}s)")
        for failure in r.failures:
            print(f"        - {failure}")
    passed = sum(r.passed for r in results)
    print(f"\n{passed}/{len(results)} passed ({args.mode} mode)")
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            f.write(render_report(results, cases, args.mode))
        print(f"report written to {args.report}")
    sys.exit(0 if passed == len(results) else 1)
