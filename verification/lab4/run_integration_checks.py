"""Run three real-service integration scenarios and preserve fresh evidence."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULES = ("accounts", "security", "catalog", "core", "trades", "database", "operations")


def save(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def drive(output, temporary):
    import unittest

    paths = set()
    connections = 0
    allowed = Path(temporary).resolve()

    def guard(event, args):
        nonlocal connections
        if event == "sqlite3.connect":
            target = Path(args[0]).resolve()
            if not target.is_relative_to(allowed):
                raise RuntimeError("Integration run may only connect to its temporary fixtures")
            paths.add(str(target))
            connections += 1

    sys.addaudithook(guard)
    sys.path.insert(0, str(ROOT / "code"))
    filenames = {os.path.normcase(str(ROOT / "code" / (name + ".py"))): name for name in MODULES}
    calls = {}
    current = {}
    outcomes = []

    def profile(frame, event, arg):
        if event == "call":
            module = filenames.get(os.path.normcase(frame.f_code.co_filename))
            if module:
                key = module + "." + frame.f_code.co_name
                current[key] = current.get(key, 0) + 1

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            current.clear()
            super().startTest(test)

        def stopTest(self, test):
            calls[test.id()] = dict(sorted(current.items()))
            super().stopTest(test)

        def addSuccess(self, test):
            outcomes.append({"test": test.id(), "outcome": "passed"})
            super().addSuccess(test)

        def addFailure(self, test, err):
            outcomes.append({"test": test.id(), "outcome": "failed"})
            super().addFailure(test, err)

        def addError(self, test, err):
            outcomes.append({"test": test.id(), "outcome": "error"})
            super().addError(test, err)

    suite = unittest.defaultTestLoader.discover(
        str(ROOT / "code/tests"), "test_lab4_integration.py"
    )
    sys.setprofile(profile)
    try:
        result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
    finally:
        sys.setprofile(None)
    module_checks = {
        test: all(any(key.startswith(module + ".") for key in counts) for module in MODULES)
        for test, counts in calls.items()
    }
    success = result.wasSuccessful() and result.testsRun == 3 and all(module_checks.values())
    save(
        Path(output) / "scenarios.json",
        {
            "tests_run": result.testsRun,
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": len(result.skipped),
            "outcomes": outcomes,
            "required_modules": list(MODULES),
            "each_test_executed_all_required_modules": module_checks,
            "function_call_counts_including_fixture_setup": calls,
            "sqlite_connection_count": connections,
            "sqlite_paths": sorted(paths),
            "temporary_root": str(allowed),
            "database_guard_enabled": True,
            "all_checks_passed": success,
            "note": "Function execution counts are runtime evidence, not line coverage. "
            "Account setup and initial administrator-role seeding are part of each fixture.",
        },
    )
    return 0 if success else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("assistant", "user"), default="assistant")
    parser.add_argument("--driver", nargs=2, metavar=("OUTPUT", "TEMP"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.driver:
        return drive(*args.driver)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S-%fZ")
    output = ROOT / "verification/lab4/integration" / (stamp + "-" + args.phase)
    output.mkdir(parents=True, exist_ok=False)
    sources = sorted((ROOT / "code").glob("*.py")) + [
        ROOT / "code/tests/test_lab4_integration.py",
        ROOT / "code/pyproject.toml",
        Path(__file__),
    ]
    hashes = {}
    for source in sources:
        content = source.read_bytes()
        relative = source.relative_to(ROOT)
        hashes[str(relative)] = hashlib.sha256(content).hexdigest()
        target = output / "sources" / (str(relative) + ".txt")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    with tempfile.TemporaryDirectory(prefix="lab4-integration-") as temporary:
        environment = dict(
            os.environ,
            TEMP=temporary,
            TMP=temporary,
            PYTHONDONTWRITEBYTECODE="1",
            LAB4_INTEGRATION_TEMP=temporary,
            LAB4_INTEGRATION_OUTPUT=str(output),
        )
        argv = [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(Path(__file__).resolve()),
            "--driver",
            str(output),
            temporary,
        ]
        started = datetime.now(timezone.utc)
        completed = subprocess.run(
            argv,
            cwd=ROOT / "code",
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
        )
    (output / "stdout.txt").write_text(completed.stdout, encoding="utf-8")
    (output / "stderr.txt").write_text(completed.stderr, encoding="utf-8")
    source_unchanged = all(
        hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
        for name, digest in hashes.items()
    )
    record = {
        "phase": args.phase,
        "started_at": started.isoformat(),
        "duration_seconds": (datetime.now(timezone.utc) - started).total_seconds(),
        "python_version": sys.version,
        "argv": argv,
        "cwd": str(ROOT / "code"),
        "source_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "source_sha256": hashes,
        "source_unchanged": source_unchanged,
        "exit_code": completed.returncode,
        "evidence": str(output.relative_to(ROOT)),
        "temporary_directory_removed": not Path(temporary).exists(),
    }
    save(output / "run.json", record)
    print(completed.stderr, end="")
    scenarios = output / "scenarios.json"
    print(
        json.dumps(
            {
                key: record[key]
                for key in (
                    "phase",
                    "exit_code",
                    "source_unchanged",
                    "temporary_directory_removed",
                    "evidence",
                )
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if scenarios.exists():
        report = json.loads(scenarios.read_text(encoding="utf-8"))
        print(
            json.dumps(
                {
                    key: report[key]
                    for key in (
                        "tests_run",
                        "all_checks_passed",
                        "each_test_executed_all_required_modules",
                    )
                },
                indent=2,
            )
        )
    return 0 if completed.returncode == 0 and source_unchanged else 1


if __name__ == "__main__":
    raise SystemExit(main())
