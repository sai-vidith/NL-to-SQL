import asyncio

import pytest

from nexus.engine import Settings, ask
from nexus.explain import describe, differences
from nexus.llm import ModelError
from nexus.prompt import extract_sql
from nexus.schema import Column, ForeignKey, Schema, Table, pick_tables, render


class Scripted:
    """Stands in for a model: gives the listed replies in order and remembers what it was sent."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    async def chat(self, messages, temperature):
        self.seen.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return f"```sql\n{reply}\n```"


ALL = "SELECT count(*) FROM orders"
DELIVERED = "SELECT count(*) FROM orders WHERE status = 'Delivered'"
PAID = "SELECT count(DISTINCT order_id) FROM payments WHERE status = 'Completed'"
CUSTOMERS = "SELECT count(*) FROM customers"
PRODUCTS = "SELECT count(*) FROM products"


def run(model, shop, schema, **kw):
    return asyncio.run(ask(model, shop, schema, "How many orders?", **kw))


def test_full_agreement_stops_after_the_first_round(shop, schema):
    out = run(Scripted(ALL, "SELECT count(id) AS n FROM orders", "SELECT sum(1) FROM orders"), shop, schema)
    assert out.status == "agreed" and out.readings[0].votes == 3 and out.readings[0].result.rows == [(2400,)]


def test_disagreement_asks_for_more_and_takes_the_majority(shop, schema):
    out = run(Scripted(DELIVERED, ALL, ALL, ALL, DELIVERED), shop, schema)
    assert out.status == "agreed" and [r.votes for r in out.readings] == [3, 2]


def test_no_majority_is_reported_as_unsure(shop, schema):
    out = run(Scripted(ALL, DELIVERED, CUSTOMERS, ALL, PRODUCTS), shop, schema)
    assert out.status == "unsure" and out.readings[0].votes == 2 and len(out.readings) == 4


def test_a_failed_query_is_sent_back_once_with_the_reason(shop, schema):
    model = Scripted("SELECT count(*) FROM purchases", ALL, ALL, ALL)
    out = run(model, shop, schema, settings=Settings(first_round=1, second_round=0))
    assert out.status == "agreed"
    assert "no table called purchases" in model.seen[1][-1]["content"]


def test_a_write_never_runs(shop, schema):
    out = run(Scripted(*["DELETE FROM orders"] * 10), shop, schema)
    assert out.status == "failed" and "SELECT" in out.message
    assert shop.run(ALL, 1, 5).rows == [(2400,)]


def test_versions_that_fail_count_against_agreement(shop, schema):
    bad = "SELECT nope FROM orders"
    # Each bad version uses two replies: the query and the failed correction.
    out = run(Scripted(ALL, bad, bad, bad, bad, bad, bad, bad, bad), shop, schema)
    assert out.status == "unsure" and out.readings[0].votes == 1 and len(out.attempts) == 5


def test_model_down_is_a_failure_with_the_reason(shop, schema):
    model = Scripted(*[ModelError("The model is rate limited.")] * 3)
    out = run(model, shop, schema)
    assert out.status == "failed" and "rate limited" in out.message and not model.replies


def test_confirmed_examples_reach_the_prompt(shop, schema):
    model = Scripted(ALL, ALL, ALL)
    run(model, shop, schema, examples=[("How many shipped?", DELIVERED)])
    assert DELIVERED in model.seen[0][1]["content"]


@pytest.mark.parametrize(
    "text", ["```sql\nSELECT 1;\n```", "First\n```sql\nSELECT 2\n```\nBetter:\n```\nSELECT 1\n```", "Sure: SELECT 1;"]
)
def test_extract_sql(text):
    assert extract_sql(text) == "SELECT 1"


def test_descriptions_show_what_separates_two_readings():
    a, b = describe(ALL, "sqlite"), describe(DELIVERED, "sqlite")
    assert b["Only where"] == ["status = 'Delivered'"]
    assert differences(a, b) == ["Only where"]


def wide() -> Schema:
    noise = [Table(f"audit_log_{i}", [Column("id", "INT"), Column("payload", "TEXT")]) for i in range(30)]
    return Schema(
        "sqlite",
        noise
        + [
            Table("customers", [Column("id", "INT", pk=True), Column("city", "TEXT", values=["Pune", "Delhi"])]),
            Table("orders", [Column("id", "INT", pk=True), Column("customer_id", "INT")], [ForeignKey("customer_id", "customers", "id")]),
            Table(
                "order_items",
                [Column("order_id", "INT"), Column("product_id", "INT")],
                [ForeignKey("order_id", "orders", "id"), ForeignKey("product_id", "products", "id")],
            ),
            Table("products", [Column("id", "INT", pk=True), Column("category", "TEXT")]),
        ],
    )


def test_table_picking_follows_keys_through_join_tables():
    names = {t.name for t in pick_tables(wide(), "Which product categories sell best in Pune?", 6)}
    assert {"customers", "orders", "order_items", "products"} <= names


def test_small_schemas_are_sent_whole(schema):
    assert pick_tables(schema, "anything", 12) == schema.tables


def test_render_lists_the_allowed_values(schema):
    text = render(schema)
    assert "'Delivered'" in text and "REFERENCES customers(id)" in text and "2400 rows" in text
