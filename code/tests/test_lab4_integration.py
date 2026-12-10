"""Lab 4: real account, product, trade, message and statistics integration."""

import json
import os
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import accounts
import catalog
import core
import database
import operations
import trades


class TradingIntegrationTests(unittest.TestCase):
    """Use real services; only the initial administrator role is fixture SQL."""

    def setUp(self):
        self.observations = []
        self.folder = TemporaryDirectory(dir=os.environ.get("LAB4_INTEGRATION_TEMP"))
        self.addCleanup(self.folder.cleanup)
        previous = database.DATABASE_PATH
        self.addCleanup(setattr, database, "DATABASE_PATH", previous)
        database.DATABASE_PATH = Path(self.folder.name) / "fixture.db"
        self.addCleanup(self.save_observations)
        database.initialize_database()
        self.ids = {}
        for index, name in enumerate(("seller", "buyer", "other", "admin"), 1):
            username = "integration_" + name
            key = accounts.create_account(username, f"1380000{index:04d}", "IntegrationPass123!")
            self.ids[name] = key
            self.check(f"login_{name}", accounts.authenticate(username, "IntegrationPass123!"), key)
            roles = self.rows(
                "SELECT r.name FROM account_roles ar JOIN roles r ON r.id=ar.role_id "
                "WHERE ar.account_id=? ORDER BY r.name",
                (key,),
            )
            self.check(f"default_roles_{name}", [row["name"] for row in roles], ["buyer", "seller"])
        with closing(database.connect_database()) as connection:
            with connection:
                connection.execute(
                    "INSERT INTO account_roles SELECT ?,id FROM roles WHERE name='admin'",
                    (self.ids["admin"],),
                )
        self.category = self.rows("SELECT id FROM categories ORDER BY id LIMIT 1")[0]["id"]
        local_day = datetime.now(timezone(timedelta(hours=8))).date()
        self.start = (local_day - timedelta(days=1)).isoformat()
        self.end = (local_day + timedelta(days=1)).isoformat()

    def check(self, label, actual, expected):
        self.observations.append({"step": label, "actual": actual, "expected": expected})
        self.assertEqual(actual, expected, label)

    def save_observations(self):
        destination = os.environ.get("LAB4_INTEGRATION_OUTPUT")
        if destination:
            report = {
                "test": self.id(),
                "database": str(database.DATABASE_PATH),
                "statistics_dates_utc8": [getattr(self, "start", None), getattr(self, "end", None)],
                "observations": self.observations,
            }
            path = Path(destination) / (self._testMethodName + ".json")
            with path.open("x", encoding="utf-8") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
                stream.write("\n")

    def rows(self, query, values=()):
        with closing(database.connect_database()) as connection:
            return [dict(row) for row in connection.execute(query, values)]

    def state(self, product, reservation=None):
        states = [self.rows("SELECT status FROM products WHERE id=?", (product,))[0]["status"]]
        if reservation is not None:
            states.append(
                self.rows("SELECT status FROM reservations WHERE id=?", (reservation,))[0]["status"]
            )
        return states

    def search_ids(self):
        rows, total = catalog.search_products(self.ids["buyer"], keyword="集成测试图书")
        self.check("search_count_matches_rows", total, len(rows))
        return [row["id"] for row in rows]

    def publish(self):
        cents = core.money("19.90")
        self.check("yuan_to_cents", cents, 1990)
        product = catalog.save_product(
            self.ids["seller"], "集成测试图书", "课程集成测试临时商品", self.category, cents
        )
        self.check("draft", self.state(product), ["draft"])
        self.check("draft_not_public", self.search_ids(), [])
        catalog.submit_review(self.ids["seller"], product, 1)
        self.check("submitted", self.state(product), ["pending_review"])
        self.check("pending_not_public", self.search_ids(), [])
        catalog.review_product(self.ids["admin"], product, 1, True)
        self.check("published", self.state(product), ["published"])
        self.check("public_search", self.search_ids(), [product])
        return product

    def events(self, actor, reservation):
        return [
            row["event_type"]
            for row in operations.messages(actor)
            if row["reservation_id"] == reservation
        ]

    def audit_rows(self):
        return operations.query_audit(self.ids["admin"], start=self.start, end=self.end)

    def completion_count(self):
        return sum(
            row["action"] == "complete" and row["result"] == "success" for row in self.audit_rows()
        )

    def sold_count(self):
        report = operations.seller_statistics(self.ids["seller"], self.start, self.end)
        self.check("statistics_timezone", report["时区"], "Asia/Shanghai（UTC+8）")
        return report["区间确认成交数"]

    def test_01_complete_trade_across_modules(self):
        product = self.publish()
        reservation = trades.reserve(self.ids["buyer"], product)
        self.check(
            "intent_does_not_lock", self.state(product, reservation), ["published", "waiting"]
        )
        original = self.rows("SELECT snapshot FROM reservations WHERE id=?", (reservation,))[0][
            "snapshot"
        ]
        snapshot = json.loads(original)
        self.check("snapshot_price", snapshot["price_cents"], 1990)
        self.check("snapshot_title", snapshot["title"], "集成测试图书")
        trades.confirm_reservation(self.ids["seller"], reservation)
        self.check("confirmed_pair", self.state(product, reservation), ["reserved", "confirmed"])
        self.check("reserved_not_in_public_search", self.search_ids(), [])
        trades.register_delivery(self.ids["seller"], reservation)
        self.check(
            "delivery_not_completion", self.state(product, reservation), ["reserved", "delivered"]
        )
        self.check("no_sale_before_buyer_confirmation", self.sold_count(), 0)
        trades.complete_trade(self.ids["buyer"], reservation)
        self.check("completed_pair", self.state(product, reservation), ["sold", "completed"])
        current = self.rows("SELECT snapshot FROM reservations WHERE id=?", (reservation,))[0][
            "snapshot"
        ]
        self.check("snapshot_unchanged", current, original)
        for name in ("seller", "buyer"):
            events = self.events(self.ids[name], reservation)
            for event in ("confirmed", "delivered", "completed"):
                self.check(f"{name}_received_{event}", events.count(event), 1)
        self.check("one_sale", self.sold_count(), 1)
        self.check("one_completion_audit", self.completion_count(), 1)
        successes = {row["action"] for row in self.audit_rows() if row["result"] == "success"}
        for action in (
            "register",
            "login",
            "save_product",
            "submit_review",
            "review_approved",
            "reserve",
            "confirm_reservation",
            "deliver",
            "complete",
        ):
            self.check(f"audit_{action}", action in successes, True)

    def test_02_multiple_intents_confirm_exactly_one(self):
        product = self.publish()
        first = trades.reserve(self.ids["buyer"], product)
        second = trades.reserve(self.ids["other"], product)
        self.check("distinct_intents", first != second, True)
        self.check("first_waiting", self.state(product, first), ["published", "waiting"])
        self.check("second_waiting", self.state(product, second), ["published", "waiting"])
        trades.confirm_reservation(self.ids["seller"], first)
        self.check("selected_confirmed", self.state(product, first), ["reserved", "confirmed"])
        self.check("other_expired", self.state(product, second), ["reserved", "expired"])
        self.check("other_notified", self.events(self.ids["other"], second), ["expired"])
        self.check("selected_notified", self.events(self.ids["buyer"], first), ["confirmed"])
        self.check("reserved_removed_from_public", self.search_ids(), [])
        for name, key, expected in (("buyer", first, "confirmed"), ("other", second, "expired")):
            rows = trades.list_reservations(self.ids[name])
            states = [row["status"] for row in rows if row["id"] == key]
            self.check(f"{name}_reservation_query", states, [expected])
        self.check("reservation_is_not_sale", self.sold_count(), 0)
        confirmations = [
            row
            for row in self.audit_rows()
            if row["action"] == "confirm_reservation" and row["result"] == "success"
        ]
        self.check("one_confirmation_audit", len(confirmations), 1)

    def test_03_early_completion_rejected_then_idempotent(self):
        product = self.publish()
        reservation = trades.reserve(self.ids["buyer"], product)
        trades.confirm_reservation(self.ids["seller"], reservation)
        with self.assertRaises(ValueError) as caught:
            trades.complete_trade(self.ids["buyer"], reservation)
        self.check("early_completion_exception", type(caught.exception).__name__, "ValueError")
        self.check(
            "early_completion_state_unchanged",
            self.state(product, reservation),
            ["reserved", "confirmed"],
        )
        self.check("no_sale_after_rejection", self.sold_count(), 0)
        failures = [
            row
            for row in self.audit_rows()
            if row["action"] == "complete" and row["result"] == "failure"
        ]
        self.check("failed_attempt_audited", len(failures), 1)
        trades.register_delivery(self.ids["seller"], reservation)
        trades.complete_trade(self.ids["buyer"], reservation)
        self.check("normal_completion", self.state(product, reservation), ["sold", "completed"])
        self.check("sale_after_normal_completion", self.sold_count(), 1)
        self.check("one_success_before_retry", self.completion_count(), 1)
        before = {name: operations.messages(self.ids[name]) for name in ("seller", "buyer")}
        trades.complete_trade(self.ids["buyer"], reservation)
        self.check("retry_state_unchanged", self.state(product, reservation), ["sold", "completed"])
        self.check("retry_no_extra_sale", self.sold_count(), 1)
        self.check("retry_no_extra_success_audit", self.completion_count(), 1)
        after = {name: operations.messages(self.ids[name]) for name in ("seller", "buyer")}
        self.check("retry_no_extra_notifications", after, before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
