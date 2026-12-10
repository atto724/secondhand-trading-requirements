"""Check five sampled Bandit reports using isolated data and real services."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "code"), str(ROOT / "code/tests")]

import catalog
import community
import database
import operations
import trades
from test_workflows import WorkflowTests
from ui_common import FIELD_LABELS, display_value


def rejected(call):
    try:
        call()
    except ValueError:
        return
    raise AssertionError("Expected ValueError was not raised")


def check_catalog(case):
    public = case.published()
    case.draft(title="private draft")
    rows, count = catalog.search_products(2)
    assert count == 1 and [row["id"] for row in rows] == [public]
    rows, count = catalog.search_products(2, keyword="' OR 1=1 --")
    assert rows == [] and count == 0
    rejected(lambda: catalog.search_products(2, sort="price_asc; DROP TABLE products;--"))
    assert case.query("SELECT COUNT(*) FROM products")[0][0] == 2
    return "Keyword treated as data; non-allowlisted sort rejected; private draft not returned."


def check_conversation(case):
    incoming = community.send_direct_message(1, 2, "' OR 1=1 --")
    outgoing = community.send_direct_message(2, 1, "reply")
    unrelated = community.send_direct_message(1, 3, "unrelated")
    data = community.conversation(2, 1)
    assert {row["id"] for row in data["rows"]} == {incoming, outgoing}
    state = {row["id"]: row["is_read"] for row in case.query("SELECT id,is_read FROM direct_messages")}
    assert state[incoming] == 1 and state[outgoing] == 0 and state[unrelated] == 0
    rejected(lambda: community.conversation(2, "1 OR 1=1"))
    return "IN placeholders bind database IDs; only loaded incoming messages marked read."


def check_bulk_read(case):
    incoming = community.send_direct_message(1, 2, "incoming")
    outgoing = community.send_direct_message(2, 1, "outgoing")
    for receiver in (1, 2):
        case.execute(
            "INSERT INTO messages(receiver_id,event_type,content,created_at) VALUES(?, 'test', 'test', '2026-12-10T00:00:00Z')",
            (receiver,),
        )
    operations.mark_all_messages_read(2)
    state = {row["receiver_id"]: row["is_read"] for row in case.query("SELECT receiver_id,is_read FROM messages")}
    direct = {row["id"]: row["is_read"] for row in case.query("SELECT id,is_read FROM direct_messages")}
    assert state == {1: 0, 2: 1}
    assert direct[incoming] == 1 and direct[outgoing] == 0
    rejected(lambda: operations.mark_all_messages_read("2 OR 1=1"))
    return "Two constant table names; actor bound as a value; other recipients unchanged."


def check_reservations(case):
    product = case.published()
    mine = trades.reserve(2, product)
    other = trades.reserve(3, product)
    assert [row["id"] for row in trades.list_reservations(2)] == [mine]
    assert {row["id"] for row in trades.list_reservations(1, "seller")} == {mine, other}
    rejected(lambda: trades.list_reservations(2, "buyer OR 1=1"))
    rejected(lambda: trades.list_reservations(2, "admin"))
    return "Scope selects constant WHERE fragments; invalid scope and non-admin access rejected."


def check_label(_case):
    assert FIELD_LABELS["password_hash"] == "密码信息"
    assert display_value("not-a-real-password", "password_hash") == "不展示密码信息"
    return "The flagged string is a display label, not a credential; password display is redacted."


def main():
    original = database.DATABASE_PATH
    WorkflowTests.setUpClass()
    results = []
    for ordinal, check in [(1, check_catalog), (2, check_conversation), (4, check_bulk_read), (11, check_reservations), (12, check_label)]:
        case = WorkflowTests()
        try:
            case.setUp()
            detail = check(case)
        except Exception as error:
            results.append({"report_ordinal": ordinal, "passed": False, "error": f"{type(error).__name__}: {error}"})
        else:
            results.append({"report_ordinal": ordinal, "passed": True, "observation": detail})
        finally:
            case.doCleanups()
    assert database.DATABASE_PATH == original
    print(json.dumps({"fixture": "Existing WorkflowTests setup; per-check TemporaryDirectory SQLite database", "original_database_path_restored": True, "production_database_used": False, "checks": results, "passed": sum(item["passed"] for item in results), "total": len(results), "limitation": "Targeted checks plus source data-flow review; not an exhaustive security proof or a full regression run."}, ensure_ascii=False, indent=2))
    return 0 if all(item["passed"] for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
