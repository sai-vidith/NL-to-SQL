import os
import time

import pytest

from nexus.compare import answer_key, is_blank
from nexus.databases import QueryFailed, Result, connect

PG_URL = os.getenv("TEST_POSTGRES_URL")


def test_schema_is_read_from_the_database(schema):
    assert [t.name for t in schema.tables][:3] == ["customers", "products", "orders"]
    orders = schema.table("orders")
    assert orders.column("id").pk and orders.rows == 2400
    assert (orders.foreign_keys[0].column, orders.foreign_keys[0].ref_table) == ("customer_id", "customers")
    status = orders.column("status")
    assert status.values_complete and "Delivered" in status.values
    assert 0 < schema.table("customers").column("city").empty < 0.1
    assert not schema.table("customers").column("name").values_complete


@pytest.mark.parametrize("sql", ["DELETE FROM orders", "CREATE TABLE x (a)", "ATTACH ':memory:' AS x", "PRAGMA query_only = OFF"])
def test_the_connection_refuses_writes_even_without_the_guard(sql, shop):
    with pytest.raises(QueryFailed):
        shop.run(sql, 10, 5)
    assert shop.run("SELECT count(*) FROM orders", 1, 5).rows == [(2400,)]


def test_a_runaway_query_is_stopped(shop):
    start = time.time()
    with pytest.raises(QueryFailed, match="stopped"):
        shop.run("SELECT count(*) FROM order_items a, order_items b, order_items c, order_items d", 10, 0.3)
    assert time.time() - start < 2


def test_one_huge_value_is_stopped(shop):
    with pytest.raises(QueryFailed):
        shop.run("SELECT printf('%.*c', 900000000, 'x')", 10, 5)


def test_long_results_are_cut_and_say_so(shop):
    r = shop.run("SELECT id FROM orders", 10, 5)
    assert len(r.rows) == 10 and r.truncated


def test_same_answer_ignores_order_names_and_rounding():
    a = Result(["city", "n"], [("Pune", 2), ("Delhi", 1 / 3)])
    b = Result(["share", "town"], [(0.33333333, "Delhi"), (2.0, "Pune")])
    assert answer_key(a) == answer_key(b)


@pytest.mark.parametrize(
    "rows", [[("Pune", 2)], [("Pune", 2), ("Delhi", 3)], [("Pune", 1), ("Delhi", 2)], [("Pune", 2), ("Delhi", 1), ("Delhi", 1)]]
)
def test_different_answers_differ(rows):
    assert answer_key(Result(["a", "b"], [("Pune", 2), ("Delhi", 1)])) != answer_key(Result(["a", "b"], rows))


def test_blank():
    assert is_blank(Result(["a"], [])) and is_blank(Result(["a"], [(None,)]))
    assert not is_blank(Result(["a"], [(0,)]))


@pytest.mark.skipif(not PG_URL, reason="set TEST_POSTGRES_URL to run")
def test_postgres():
    import psycopg

    with psycopg.connect(PG_URL, autocommit=True) as con:
        con.execute("DROP TABLE IF EXISTS nx_orders, nx_people; DROP TYPE IF EXISTS nx_mood")
        con.execute("CREATE TYPE nx_mood AS ENUM ('happy', 'sad')")
        con.execute("CREATE TABLE nx_people (id int PRIMARY KEY, \"Full Name\" text, mood nx_mood)")
        con.execute("CREATE TABLE nx_orders (id int PRIMARY KEY, person_id int REFERENCES nx_people(id), amount numeric)")
        con.execute("COMMENT ON COLUMN nx_orders.amount IS 'in rupees'")
        con.execute("INSERT INTO nx_people VALUES (1, 'Asha Rao', 'happy'); INSERT INTO nx_orders VALUES (1, 1, 12.50)")
    db = connect(PG_URL)
    schema = db.read_schema()
    orders = schema.table("nx_orders")
    assert orders.column("id").pk and orders.column("amount").comment == "in rupees"
    assert orders.foreign_keys[0].ref_table == "nx_people" and orders.column("id").empty == 0
    assert schema.table("nx_people").column("mood").values == ["happy"]
    assert schema.table("nx_people").column("Full Name").values == ["Asha Rao"]
    assert db.run("SELECT \"Full Name\" FROM nx_people WHERE \"Full Name\" LIKE 'Asha%'", 10, 5).rows == [("Asha Rao",)]
    with pytest.raises(QueryFailed, match="read-only"):
        db.run("DELETE FROM nx_orders", 10, 5)
    with pytest.raises(QueryFailed, match="stopped"):
        db.run("SELECT pg_sleep(5)", 10, 0.3)
