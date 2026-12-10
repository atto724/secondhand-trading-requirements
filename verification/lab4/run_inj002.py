"""Compare parameter binding with an approved isolated search-query mutation."""

import difflib
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from run_inj001 import digest, execute, save_json

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BEFORE = '''            clauses.append("(instr(p.title,?)>0 OR instr(p.description,?)>0)")
            values += [keyword.strip(), keyword.strip()]
'''
AFTER = '''            clauses.append(
                f"p.id IN (SELECT id FROM products WHERE instr(title,'{keyword.strip()}')>0 "
                f"OR instr(description,'{keyword.strip()}')>0)"
            )
'''
PROBE = '''import json
import sys
import unittest
from contextlib import closing
from pathlib import Path

import database
import catalog

expected_database = Path(__file__).resolve().parent / "fixture.db"
database.DATABASE_PATH = expected_database
connections = []
def guard_database(event, args):
    if event == "sqlite3.connect":
        path = Path(args[0]).resolve()
        if path != expected_database:
            raise RuntimeError("Only the disposable fixture database is allowed")
        connections.append(str(path))
sys.addaudithook(guard_database)
database.initialize_database()
with closing(database.connect_database()) as connection:
    with connection:
        connection.executemany(
            "INSERT INTO accounts(id,username,phone,password_hash) VALUES(?,?,?,?)",
            [(1,"fixture_seller","13800000001","fixture-only"),
             (2,"fixture_reader","13800000002","fixture-only")])
        connection.executemany(
            "INSERT INTO products(id,seller_id,title,description,price_cents,status) "
            "VALUES(?,1,?,'fixture description',100,?)",
            [(1,"reading lamp","published"), (2,"wooden table","published"),
             (3,"O'Reilly book","published"), (4,"private draft","draft")])

observations = []
class SearchIsolationTests(unittest.TestCase):
    def check_keyword(self, label, keyword, expected_ids):
        row = {"case":label,"keyword":keyword,"expected_ids":expected_ids}
        try:
            rows, count = catalog.search_products(2, keyword=keyword)
        except Exception as error:
            row.update({"error_type":type(error).__name__,"error":str(error)})
            raise
        else:
            ids = sorted(item["id"] for item in rows)
            row.update({"actual_ids":ids,"actual_count":count})
            self.assertEqual(ids,expected_ids)
            self.assertEqual(count,len(expected_ids))
        finally:
            observations.append(row)

    def test_ordinary_keyword(self):
        self.check_keyword("ordinary", "lamp", [1])

    def test_apostrophe_is_data(self):
        self.check_keyword("apostrophe", "O'Reilly", [3])

    def test_keyword_cannot_change_predicate(self):
        self.check_keyword("predicate", "missing')>0 OR 1=1 OR instr(title,'missing", [])

result = unittest.main(verbosity=2, exit=False).result
print(json.dumps({"observations":observations,"fixture_rows":4,
                  "allowed_database":str(expected_database),
                  "database_connections":len(connections),
                  "production_database_used":False},ensure_ascii=False,indent=2))
raise SystemExit(0 if result.wasSuccessful() else 1)
'''


def main():
    for module in ("pylint", "bandit"):
        __import__(module)
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%dT%H%M%S-%f")
    output = HERE / "injections" / "INJ-002" / stamp
    output.mkdir(parents=True, exist_ok=False)
    sources = sorted((ROOT / "code").glob("*.py"))
    inputs = sources + [ROOT / "code/pyproject.toml", ROOT / "code/demo_assets/__init__.py"]
    hashes = {p.relative_to(ROOT).as_posix(): digest(p) for p in inputs}
    original = (ROOT / "code/catalog.py").read_text(encoding="utf-8")
    if original.count(BEFORE) != 1:
        raise RuntimeError("Expected parameter-binding block must occur exactly once")
    mutated = original.replace(BEFORE, AFTER, 1)
    for phase, content in (("before",original),("injected",mutated),("repaired",original)):
        (output / ("catalog." + phase + ".py.txt")).write_text(content, encoding="utf-8")
    (output / "injection.patch").write_text("".join(difflib.unified_diff(
        original.splitlines(True),mutated.splitlines(True),
        fromfile="a/code/catalog.py",tofile="b/code/catalog.py")),encoding="utf-8")
    (output / "probe.py.txt").write_text(PROBE,encoding="utf-8")
    for tool in ("pylint","bandit"):
        if execute(output,tool+"-version",[sys.executable,"-m",tool,"--version"],ROOT).returncode:
            raise RuntimeError("Tool version command failed")
    tests, observations, scans = {}, {}, {}
    with tempfile.TemporaryDirectory(prefix="lab4-inj002-") as temporary:
        sandbox = Path(temporary)
        for phase, content in (("before",original),("injected",mutated),("repaired",original)):
            work = sandbox / phase
            work.mkdir()
            for path in inputs:
                target = work / path.relative_to(ROOT / "code")
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(path,target)
            (work / "catalog.py").write_text(content,encoding="utf-8")
            (work / "probe.py").write_text(PROBE,encoding="utf-8")
            tests[phase] = execute(output,phase+"-test",
                                   [sys.executable,"-B","-X","utf8","probe.py"],work)
            observations[phase] = json.loads(tests[phase].stdout)
            if phase == "repaired":
                continue
            scans[phase] = {}
            for tool, options in (("pylint",["--persistent=n","--output-format=json"]),
                                  ("bandit",["--ignore-nosec","--severity-level","all",
                                             "--confidence-level","all","-f","json"])):
                scans[phase][tool] = execute(output,phase+"-"+tool,
                    [sys.executable,"-B","-X","utf8","-m",tool,*options,
                     *[p.name for p in sources]],work)
    pylint_before = json.loads(scans["before"]["pylint"].stdout)
    pylint_after = json.loads(scans["injected"]["pylint"].stdout)
    bandit_before = json.loads(scans["before"]["bandit"].stdout)
    bandit_after = json.loads(scans["injected"]["bandit"].stdout)
    target_reports = [r for r in bandit_after["results"] if r["test_id"] == "B608"
                      and "SELECT id FROM products WHERE instr(title" in r.get("code","")]
    injected_cases = {r["case"]:r for r in observations["injected"]["observations"]}
    checks = {
        "before_passed":tests["before"].returncode == 0,
        "injected_failed":tests["injected"].returncode == 1,
        "ordinary_search_unchanged":injected_cases["ordinary"].get("actual_ids") == [1],
        "apostrophe_triggered_sql_error":injected_cases["apostrophe"].get("error_type") == "OperationalError",
        "keyword_changed_result_set":injected_cases["predicate"].get("actual_ids") == [1,2,3],
        "private_draft_still_excluded":4 not in injected_cases["predicate"].get("actual_ids",[4]),
        "repaired_passed":tests["repaired"].returncode == 0,
        "pylint_baseline_clean":not pylint_before and scans["before"]["pylint"].returncode == 0,
        "scanner_files_ok":not bandit_before["errors"] and not bandit_after["errors"],
        "only_disposable_databases_used":all(not r["production_database_used"] for r in observations.values()),
        "production_sources_unchanged":all(digest(ROOT/rel)==value for rel,value in hashes.items()),
    }
    save_json(output/"summary.json",{
        "id":"INJ-002","recorded_at":stamp,
        "source_commit":subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
        "source_sha256":hashes,"python_version":sys.version,
        "runner_sha256":digest(Path(__file__)),"helper_sha256":digest(HERE/"run_inj001.py"),
        "scope":"27 top-level Python files, existing config; separate temporary source and database for each phase",
        "test_exit_codes":{phase:result.returncode for phase,result in tests.items()},
        "test_observations":observations,"pylint_injected_reports":pylint_after,
        "pylint_target_detected":False if not pylint_after else None,
        "bandit_before_count":len(bandit_before["results"]),
        "bandit_injected_count":len(bandit_after["results"]),"bandit_target_reports":target_reports,
        "checks":checks,"all_checks_passed":all(checks.values()),
        "limitations":["Three directed search tests, not fuzzing or the course ten-case unit task.",
                       "Public filter remains in effect; no private-draft exposure demonstrated.",
                       "Restoration removes only the deliberate mutation; LLM-001 remains unresolved.",
                       "Execution provenance and user review are recorded separately; not a blinded evaluation."],
    })
    print(json.dumps({"evidence":str(output.relative_to(ROOT)),
                      "test_exit_codes":{phase:r.returncode for phase,r in tests.items()},
                      "checks":checks,"pylint_injected_report_count":len(pylint_after),
                      "bandit_target_report_count":len(target_reports)},ensure_ascii=False,indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
