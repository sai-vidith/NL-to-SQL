import asyncio

import pytest

from nexus.engine import Settings, ask
from nexus.explain import describe, differences
from nexus.llm import ModelError
from nexus.prompt import extract_sql, read_review
from nexus.schema import Column, ForeignKey, Schema, Table, pick_tables, render


class Scripted:
    """Stands in for a model: gives the listed replies in order and remembers what it was sent.

    A request for a review gets `review` instead, so tests can list only the queries.
    """

    def __init__(self, *replies, review="1\nIt matches the question."):
        self.replies, self.review, self.seen = list(replies), review, []

    async def chat(self, messages, temperature):
        self.seen.append(messages)
        if messages[-1]["content"].startswith("Check these queries"):
            return self.review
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


@pytest.mark.parametrize("review", ["0\nIt counts orders, not people.", "2\nDelivered is what was asked."])
def test_the_review_can_overrule_a_vote(review, shop, schema):
    out = run(Scripted(ALL, ALL, DELIVERED, ALL, ALL, review=review), shop, schema)
    assert out.readings[0].votes == 4 and out.status == "unsure"
    assert out.review == (int(review[0]), review[2:])


@pytest.mark.parametrize("review", ["Looks fine to me", "7\nno such query"])
def test_an_unreadable_review_is_ignored(review, shop, schema):
    out = run(Scripted(ALL, ALL, ALL, review=review), shop, schema)
    assert out.status == "agreed" and out.review is None


def test_result_rows_are_never_sent_to_the_model(shop, schema):
    names = "SELECT name FROM customers WHERE id = 1"
    model = Scripted(names, names, names)
    person = run(model, shop, schema).readings[0].result.rows[0][0]
    said = "\n".join(m["content"] for m in model.seen[-1][1:])
    assert "1 row with columns name" in said and person not in said


@pytest.mark.parametrize("text", ["1\nIt fits.", "Line 1: 1\nLine 2: It fits.", "**1**\n\nIt fits.", "Query 1\nIt fits."])
def test_review_formats(text):
    assert read_review(text, 3) == (1, "It fits.")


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


def test_render_warns_about_columns_that_are_mostly_empty():
    t = Table("t", [Column("a", "TEXT", empty=0.97), Column("b", "TEXT", empty=0.1), Column("c", "TEXT", empty=0.9999)])
    lines = render(Schema("sqlite", [t])).splitlines()
    assert "97% empty" in lines[1] and "empty" not in lines[2] and "99% empty" in lines[3]


def test_render_lists_the_allowed_values(schema):
    text = render(schema)
    assert "'Delivered'" in text and "REFERENCES customers(id)" in text and "2400 rows" in text
