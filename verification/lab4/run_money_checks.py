"""Capture current money tests or full regression in a new evidence directory."""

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True, choices=("before", "after", "regression", "user"))
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S-%fZ")
    output = ROOT / "verification/lab4/money" / (stamp + "-" + args.phase)
    output.mkdir(parents=True, exist_ok=False)
    sources = [ROOT / "code/core.py", ROOT / "code/tests/test_money.py"]
    for source in sources:
        (output / (source.name + ".txt")).write_bytes(source.read_bytes())
    argv = [sys.executable, "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", "tests"]
    if args.phase != "regression":
        argv += ["-p", "test_money.py"]
    argv += ["-v"]
    with tempfile.TemporaryDirectory(prefix="lab4-money-") as temporary:
        environment = dict(os.environ, TEMP=temporary, TMP=temporary, PYTHONDONTWRITEBYTECODE="1")
        started = datetime.now(timezone.utc)
        result = subprocess.run(
            argv, cwd=ROOT / "code", env=environment, capture_output=True,
            text=True, encoding="utf-8", timeout=600,
        )
    (output / "stdout.txt").write_text(result.stdout, encoding="utf-8")
    (output / "stderr.txt").write_text(result.stderr, encoding="utf-8")
    record = {
        "phase": args.phase,
        "started_at": started.isoformat(),
        "duration_seconds": (datetime.now(timezone.utc) - started).total_seconds(),
        "argv": argv,
        "cwd": str(ROOT / "code"),
        "python_version": sys.version,
        "source_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "source_sha256": {
            str(source.relative_to(ROOT)): hashlib.sha256(source.read_bytes()).hexdigest()
            for source in sources
        },
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "exit_code": result.returncode,
        "evidence": str(output.relative_to(ROOT)),
        "note": "Tests run against the current checkout. The before phase does not restore old code. "
        "Unit tests forbid SQLite connections; regression uses existing temporary-database fixtures.",
    }
    (output / "run.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(result.stderr, end="")
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
