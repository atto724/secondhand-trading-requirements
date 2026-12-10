"""Scan the same top-level Python files as Pylint and preserve raw evidence."""

import hashlib
import importlib.util
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = Path(__file__).resolve().parent


def main():
    if importlib.util.find_spec("bandit") is None:
        print("Bandit is not installed in this Python environment. Install it first.")
        return 2

    paths = {
        "report": OUTPUT / "bandit-baseline.json",
        "stderr": OUTPUT / "bandit-baseline.stderr.txt",
        "version": OUTPUT / "bandit-version.txt",
        "run": OUTPUT / "bandit-baseline-run.json",
    }
    if any(path.exists() for path in paths.values()):
        print("Baseline output already exists. Stop to preserve the original evidence.")
        return 2

    sources = sorted((ROOT / "code").glob("*.py"))
    if not sources:
        print("No source files found; scan was not started.")
        return 2
    source_hashes = {
        path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sources
    }
    version_command = [sys.executable, "-X", "utf8", "-m", "bandit", "--version"]
    version = subprocess.run(
        version_command, cwd=ROOT / "code", capture_output=True, text=True, encoding="utf-8"
    )
    paths["version"].write_bytes((version.stdout + version.stderr).encode("utf-8"))
    command = [
        sys.executable, "-X", "utf8", "-m", "bandit",
        "--ignore-nosec", "--severity-level", "all", "--confidence-level", "all",
        "-f", "json", *[path.name for path in sources],
    ]
    started = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    scan = subprocess.run(
        command, cwd=ROOT / "code", capture_output=True, text=True, encoding="utf-8"
    )
    paths["report"].write_bytes(scan.stdout.encode("utf-8"))
    paths["stderr"].write_bytes(scan.stderr.encode("utf-8"))
    try:
        report = json.loads(scan.stdout)
        issues = report["results"]
        errors = report.get("errors", [])
        if not isinstance(issues, list) or not isinstance(errors, list):
            raise ValueError("Unexpected report structure")
        summary = {
            "selected_files": len(sources),
            "reported_files": len([key for key in report.get("metrics", {}) if key != "_totals"]),
            "issues": len(issues),
            "by_rule": dict(Counter(item["test_id"] for item in issues)),
            "by_severity": dict(Counter(item["issue_severity"] for item in issues)),
            "file_errors": errors,
        }
        parse_error = None
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        summary = None
        parse_error = str(error)
    changed_sources = [
        rel for rel, digest in source_hashes.items()
        if hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() != digest
    ]
    record = {
        "started_at": started,
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "working_directory": "code",
        "command_argv": command,
        "python_version": sys.version,
        "version_command_exit_code": version.returncode,
        "scan_exit_code": scan.returncode,
        "source_sha256": source_hashes,
        "sources_changed_during_scan": changed_sources,
        "configuration": {
            "selection": "Explicit code/*.py list, matching the Pylint top-level scope; not recursive.",
            "rules": "Default Bandit plugins; no test IDs skipped; all severity/confidence levels.",
            "ignore_nosec": True,
            "note": "Pylint configuration is not a Bandit rule configuration.",
        },
        "summary": summary,
        "report_parse_error": parse_error,
        "classification": "Raw tool reports only; true/false positive evaluation is pending.",
    }
    paths["run"].write_bytes((json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print("Bandit raw evidence saved in verification/lab4/.")
    print("Scanner exit code:", scan.returncode)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if parse_error:
        print("Report parse error:", parse_error)
    if changed_sources:
        print("Source changes detected; results need review.")
    if summary is None or errors or changed_sources or version.returncode != 0:
        return 2
    return scan.returncode


if __name__ == "__main__":
    raise SystemExit(main())
