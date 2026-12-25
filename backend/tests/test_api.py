import json

import pytest
from fastapi.testclient import TestClient

from nexus.api import SAMPLE, STARTERS, create_app
from nexus.config import Config, load

from .test_engine import ALL, CUSTOMERS, DELIVERED, PRODUCTS, Scripted


@pytest.fixture
def start(tmp_path):
    clients = []

    def make(model=None, **kw):
        c = TestClient(create_app(Config(data=tmp_path, model=model, frontend=tmp_path / "none", **kw)))
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def ask(client, question, db=SAMPLE, **kw):
    r = client.post(f"/api/databases/{db}/ask", json={"question": question, **kw})
    assert r.status_code == 200, r.text
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def test_starters_work_without_a_model(start):
    c = start()
    for q in STARTERS:
        final = ask(c, q)[-1]
        assert final["status"] == "confirmed" and final["readings"][0]["result"]["rows"]
    assert "GROQ_API_KEY" in ask(c, "Something new entirely?")[-1]["message"]


def test_agreed_answer(start):
    c = start(Scripted(ALL, ALL, ALL))
    steps = ask(c, "How many orders are there?")
    assert [s.get("step") for s in steps[:-1]] == ["tables", "attempt", "attempt", "attempt", "review"]
    assert steps[-1]["status"] == "agreed" and steps[-1]["readings"][0]["result"]["rows"] == [[2400]]
    assert c.get(f"/api/databases/{SAMPLE}/history").json()[0]["votes"] == 3


def test_unsure_answer_shows_the_readings_and_confirming_one_settles_it(start):
    c = start(Scripted(ALL, DELIVERED, CUSTOMERS, ALL, PRODUCTS))
    final = ask(c, "How many orders did we get?")[-1]
    assert final["status"] == "unsure" and len(final["readings"]) == 3
    assert final["readings"][1]["differs_in"] == ["Only where"]
    body = {"question": "How many orders did we get?", "sql": DELIVERED}
    assert c.post(f"/api/databases/{SAMPLE}/confirm", json=body).status_code == 204
    again = ask(c, "how many orders did we get")[-1]  # the model has no replies left, so this must be the saved query
    assert again["status"] == "confirmed" and again["readings"][0]["sql"] == DELIVERED
    assert c.post(f"/api/databases/{SAMPLE}/unconfirm", json={"question": "How many orders did we get?"}).status_code == 204
    assert ask(c, "how many orders did we get")[-1].get("status") != "confirmed"


def test_follow_up_carries_the_last_query(start):
    model = Scripted(ALL, ALL, ALL)
    ask(start(model), "Only the delivered ones", previous={"question": "How many orders?", "sql": ALL})
    assert ALL in model.seen[0][1]["content"]


def test_hand_edited_sql_goes_through_the_same_guard(start):
    c = start()
    assert c.post(f"/api/databases/{SAMPLE}/run", json={"sql": ALL}).json()["result"]["rows"] == [[2400]]
    r = c.post(f"/api/databases/{SAMPLE}/run", json={"sql": "DROP TABLE orders"})
    assert r.status_code == 400 and "SELECT" in r.json()["detail"]
    assert c.post(f"/api/databases/{SAMPLE}/confirm", json={"question": "abc", "sql": "DROP TABLE orders"}).status_code == 400


def test_csv_upload(start):
    c = start(Scripted(*["SELECT sum(amount) FROM my_sales"] * 3))
    csv = "Date,Amount,Pin Code,City\n2026-01-01,10.5,00501,Pune\n2026-01-02,20,50007,\n"
    r = c.post("/api/databases", files={"file": ("My Sales.csv", csv.encode())})
    assert r.json() == {"name": "my_sales"}
    cols = {x["name"]: x["type"] for x in c.get("/api/databases/my_sales").json()["tables"][0]["columns"]}
    assert cols == {"date": "TEXT", "amount": "REAL", "pin_code": "TEXT", "city": "TEXT"}
    assert ask(c, "Total amount?", db="my_sales")[-1]["readings"][0]["result"]["rows"] == [[30.5]]


@pytest.mark.parametrize("name,raw", [("a.sqlite", b"SQLite format 3\x00 broken"), ("a.exe", b"MZ"), ("a.csv", b"only,header\n")])
def test_bad_uploads_leave_nothing_behind(name, raw, start, tmp_path):
    r = start().post("/api/databases", files={"file": (name, raw)})
    assert r.status_code == 400 and not list((tmp_path / "uploads").glob("*"))


def test_password(start):
    c = start(password="secret")
    assert c.get("/api/databases").status_code == 401
    assert c.get("/api/databases", headers={"Authorization": "Bearer secret"}).status_code == 200


def test_a_database_that_cannot_open_does_not_stop_the_app(start):
    c = start(databases={"Gone": "sqlite:////nowhere/x.sqlite"})
    body = c.get("/api/databases").json()
    assert [d["name"] for d in body["databases"]] == [SAMPLE] and "Gone" in body["problems"]


def test_settings_from_the_environment():
    c = load({"NEXUS_DATABASES": "Sales=postgresql://u:p@h/db?a=b;Old=sqlite:///x.db", "GROQ_API_KEY": "k", "LLM_EXTRA": '{"a": 1}'})
    assert c.databases == {"Sales": "postgresql://u:p@h/db?a=b", "Old": "sqlite:///x.db"}
    assert c.model.extra == {"a": 1}
    assert "groq.com" in c.model.base_url and load({}).model is None
