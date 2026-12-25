import pytest

from nexus.guard import Refused, check
from nexus.schema import Column, Schema, Table

PG = Schema("postgres", [Table("users", [Column("id", "INTEGER"), Column("name", "TEXT")])])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT name FROM customers",
        "SELECT count(*) FROM orders o JOIN customers c ON c.id = o.customer_id WHERE c.city = 'Pune'",
        "WITH t AS (SELECT customer_id AS who, count(*) AS n FROM orders GROUP BY 1) SELECT max(n) FROM t",
        "SELECT city FROM customers UNION SELECT brand FROM products ORDER BY 1",
        "SELECT status, count(*) AS n FROM orders GROUP BY status HAVING n > 5 ORDER BY n DESC",
        "SELECT name, (SELECT count(*) FROM orders WHERE customer_id = customers.id) AS n FROM customers",
        "SELECT strftime('%Y-%m', ordered_on) AS month, count(*) FROM orders GROUP BY month",
        "SELECT name, rank() OVER (ORDER BY list_price DESC) AS r FROM products",
        "SELECT 'please DROP TABLE orders' AS note FROM orders",
        "SELECT replace(name, 'a', 'b') FROM customers",
    ],
)
def test_ordinary_queries_pass_and_run(sql, schema, shop):
    assert shop.run(check(sql, schema, 100), 100, 5).columns


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders",
        "UPDATE orders SET status = 'x'",
        "INSERT INTO orders VALUES (1)",
        "CREATE TABLE x AS SELECT * FROM orders",
        "ALTER TABLE orders ADD COLUMN x",
        "PRAGMA table_info(orders)",
        "ATTACH DATABASE '/etc/passwd' AS x",
        "VACUUM",
        "SELECT 1; DROP TABLE orders",
        "SELECT load_extension('x')",
        "SELECT * FROM sqlite_master",
        "SELECT nickname FROM customers",
        "SELECT * FROM invoices",
        "not sql at all",
        "",
    ],
)
def test_sqlite_attacks_and_mistakes_are_refused(sql, schema):
    with pytest.raises(Refused):
        check(sql, schema, 100)


@pytest.mark.parametrize(
    "sql",
    [
        "WITH gone AS (DELETE FROM users RETURNING *) SELECT * FROM gone",
        "SELECT * INTO copy FROM users",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT pg_sleep(100)",
        "SELECT * FROM pg_catalog.pg_shadow",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM dblink('host=evil', 'SELECT 1') AS t(a int)",
        "SELECT lo_import('/etc/passwd')",
        "SELECT query_to_xml('DELETE FROM users', true, true, '')",
        "SELECT set_config('transaction_read_only', 'off', false)",
        "COPY users TO '/tmp/x'",
        "SELECT * FROM users FOR UPDATE",
        "SET statement_timeout = 0",
        "EXPLAIN ANALYZE DELETE FROM users",
        "DO $$ BEGIN DELETE FROM users; END $$",
    ],
)
def test_postgres_attacks_are_refused(sql):
    with pytest.raises(Refused):
        check(sql, PG, 100)


def test_a_missing_column_is_named_so_the_model_can_fix_it(schema):
    with pytest.raises(Refused, match="nickname"):
        check("SELECT nickname FROM customers", schema, 100)


def test_row_limit(schema):
    assert "LIMIT 101" in check("SELECT * FROM orders", schema, 100)
    assert "LIMIT 5" in check("SELECT * FROM orders LIMIT 5", schema, 100)
    assert "LIMIT 101" in check("SELECT * FROM orders LIMIT 99999", schema, 100)
