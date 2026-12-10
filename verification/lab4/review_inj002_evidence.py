"""Read saved INJ-002 evidence without running the experiment or opening databases."""

import argparse
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "verification/lab4/injections/INJ-002/20261210T103854-997702"


def read_json(name):
    return json.loads((EVIDENCE / name).read_text(encoding="utf-8"))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    saved = read_json("summary.json")
    exits = {
        phase: read_json(f"{phase}-test.run.json")["exit_code"]
        for phase in ("before", "injected", "repaired")
    }
    before_bandit = read_json("before-bandit.stdout.txt")
    after_bandit = read_json("injected-bandit.stdout.txt")
    pylint = read_json("injected-pylint.stdout.txt")
    mismatches = [
        name for name, expected in saved["source_sha256"].items()
        if sha256(ROOT / name) != expected
    ]
    target = [
        report for report in after_bandit["results"]
        if report in saved["bandit_target_reports"]
    ]
    checks = {
        "source_hashes_match": not mismatches,
        "runner_hash_matches": sha256(ROOT / "verification/lab4/run_inj002.py")
        == saved["runner_sha256"],
        "helper_hash_matches": sha256(ROOT / "verification/lab4/run_inj001.py")
        == saved["helper_sha256"],
        "exit_codes_match": exits == saved["test_exit_codes"]
        == {"before": 0, "injected": 1, "repaired": 0},
        "saved_checks_passed": saved["all_checks_passed"]
        and all(saved["checks"].values()),
        "pylint_raw_matches": pylint == saved["pylint_injected_reports"] == [],
        "bandit_counts_match": len(before_bandit["results"])
        == saved["bandit_before_count"] == 12
        and len(after_bandit["results"]) == saved["bandit_injected_count"] == 13,
        "bandit_target_matches": len(target) == len(saved["bandit_target_reports"]) == 1,
        "restored_source_matches": (EVIDENCE / "catalog.before.py.txt").read_text(
            encoding="utf-8"
        ) == (EVIDENCE / "catalog.repaired.py.txt").read_text(encoding="utf-8")
        == (ROOT / "code/catalog.py").read_text(encoding="utf-8"),
    }
    report = {
        "kind": "read_only_review_of_previous_run",
        "evidence": str(EVIDENCE.relative_to(ROOT)),
        "test_exit_codes": exits,
        "pylint_target_report_count": len(pylint),
        "bandit_target_report_count": len(target),
        "source_hash_mismatches": mismatches,
        "checks": checks,
        "all_checks_passed": all(checks.values()),
        "note": "Reads saved files only; does not rerun tests/scanners, import project code, "
        "connect to databases, or establish student review. Original evidence is not overwritten.",
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(rendered)
    print(rendered, end="")
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
