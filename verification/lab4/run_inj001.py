"""Reproduce the approved undefined-name mutation in disposable source copies."""

import difflib
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BEFORE = "        cents = amount * 100\n"
AFTER = "        cents = undefined_amount * 100\n"
PROBE = '''import sys
import unittest

def forbid_database(event, args):
    if event == "sqlite3.connect":
        raise RuntimeError("Database access forbidden in INJ-001")

sys.addaudithook(forbid_database)
from core import money

class MoneySmokeTest(unittest.TestCase):
    def test_normal_prices(self):
        for text, expected in [("19.90", 1990), ("0.01", 1), ("99999999.99", 9999999999)]:
            with self.subTest(price=text):
                self.assertEqual(money(text), expected)

unittest.main(verbosity=2)
'''


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def execute(folder, label, argv, cwd):
    result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", timeout=180)
    (folder / (label + ".stdout.txt")).write_text(result.stdout, encoding="utf-8")
    (folder / (label + ".stderr.txt")).write_text(result.stderr, encoding="utf-8")
    save_json(folder / (label + ".run.json"), {
        "argv": argv, "cwd": str(cwd), "exit_code": result.returncode,
    })
    return result


def main():
    for module in ("pylint", "bandit"):
        __import__(module)
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%dT%H%M%S-%f")
    output = HERE / "injections" / "INJ-001" / stamp
    output.mkdir(parents=True, exist_ok=False)
    sources = sorted((ROOT / "code").glob("*.py"))
    inputs = sources + [ROOT / "code" / "pyproject.toml",
                        ROOT / "code" / "demo_assets" / "__init__.py"]
    hashes = {p.relative_to(ROOT).as_posix(): digest(p) for p in inputs}
    original = (ROOT / "code" / "core.py").read_text(encoding="utf-8")
    if original.count(BEFORE) != 1:
        raise RuntimeError("Expected baseline statement must occur exactly once")
    mutated = original.replace(BEFORE, AFTER, 1)
    (output / "core.before.py.txt").write_text(original, encoding="utf-8")
    (output / "core.injected.py.txt").write_text(mutated, encoding="utf-8")
    (output / "core.repaired.py.txt").write_text(original, encoding="utf-8")
    (output / "injection.patch").write_text("".join(difflib.unified_diff(
        original.splitlines(True), mutated.splitlines(True),
        fromfile="a/code/core.py", tofile="b/code/core.py")), encoding="utf-8")
    (output / "probe.py.txt").write_text(PROBE, encoding="utf-8")
    for tool in ("pylint", "bandit"):
        version = execute(output, tool + "-version",
                          [sys.executable, "-m", tool, "--version"], ROOT)
        if version.returncode:
            raise RuntimeError("Tool version command failed")
    with tempfile.TemporaryDirectory(prefix="lab4-inj001-") as temporary:
        sandbox = Path(temporary)
        for path in inputs:
            target = sandbox / path.relative_to(ROOT / "code")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        (sandbox / "probe.py").write_text(PROBE, encoding="utf-8")
        tests = {}
        scans = {}
        names = [path.name for path in sources]
        for phase, content in (("before", original), ("injected", mutated), ("repaired", original)):
            (sandbox / "core.py").write_text(content, encoding="utf-8")
            tests[phase] = execute(output, phase + "-test",
                                  [sys.executable, "-B", "-X", "utf8", "probe.py"], sandbox)
            if phase == "repaired":
                continue
            scans[phase] = {}
            scans[phase]["pylint"] = execute(output, phase + "-pylint", [
                sys.executable, "-B", "-X", "utf8", "-m", "pylint",
                "--persistent=n", "--output-format=json", *names], sandbox)
            scans[phase]["bandit"] = execute(output, phase + "-bandit", [
                sys.executable, "-B", "-X", "utf8", "-m", "bandit", "--ignore-nosec",
                "--severity-level", "all", "--confidence-level", "all", "-f", "json", *names], sandbox)
        pylint_before = json.loads(scans["before"]["pylint"].stdout)
        pylint = json.loads(scans["injected"]["pylint"].stdout)
        reports = [row for row in pylint if row.get("message-id") == "E0602"
                   and "undefined_amount" in row.get("message", "")]
        bandit_before = json.loads(scans["before"]["bandit"].stdout)
        bandit_after = json.loads(scans["injected"]["bandit"].stdout)
        bandit_target = [row for row in bandit_after["results"]
                         if "undefined_amount" in row.get("code", "")]
        unchanged = all(digest(ROOT / rel) == value for rel, value in hashes.items())
        checks = {
            "before_passed": tests["before"].returncode == 0,
            "injected_failed_with_expected_name_error": tests["injected"].returncode != 0
                and "NameError: name 'undefined_amount' is not defined" in tests["injected"].stderr,
            "repaired_passed": tests["repaired"].returncode == 0,
            "pylint_detected_E0602": bool(reports),
            "pylint_baseline_clean": scans["before"]["pylint"].returncode == 0 and not pylint_before,
            "pylint_only_injected_diagnostic": len(pylint) == len(reports) == 1,
            "scanner_files_ok": not bandit_before["errors"] and not bandit_after["errors"],
            "production_sources_unchanged": unchanged,
        }
        save_json(output / "summary.json", {
            "id": "INJ-001", "recorded_at": stamp,
            "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "source_sha256": hashes, "python_version": sys.version,
            "runner_sha256": digest(Path(__file__)),
            "scope": "27 top-level modules, existing pyproject.toml; disposable source directory; no database operations",
            "change": {"before": BEFORE.strip(), "after": AFTER.strip()},
            "test_exit_codes": {key: value.returncode for key, value in tests.items()},
            "pylint_target_reports": reports,
            "bandit_before_count": len(bandit_before["results"]),
            "bandit_injected_count": len(bandit_after["results"]),
            "bandit_target_reports": bandit_target,
            "checks": checks, "all_checks_passed": all(checks.values()),
            "limitations": [
                "Three normal-price inputs in one test method; not the course ten-case unit test task.",
                "Restoration removes only INJ-001; original LLM-001 remains unresolved.",
                "LLM review is recorded separately; not an independent blinded evaluation.",
                "Assistant run; user reproduction and review are pending.",
            ],
        })
    print(json.dumps({"evidence": str(output.relative_to(ROOT)),
                      "test_exit_codes": {key: value.returncode for key, value in tests.items()},
                      "checks": checks,
                      "bandit_target_report_count": len(bandit_target)}, ensure_ascii=False, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
