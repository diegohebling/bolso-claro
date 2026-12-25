import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DATABASE_URL"] = "sqlite:///./test_bolso.db"

import pytest
from fastapi.testclient import TestClient

from app.db import Base, engine
from app.main import app
from app.parser import parse_statement_text


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    r = client.post("/auth/register", json={"email": "diego@teste.pl", "password": "senha-forte-1"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_login_errado(client):
    r = client.post("/auth/login", json={"email": "diego@teste.pl", "password": "errada-123"})
    assert r.status_code == 401


def test_categorias_e_conta_padrao(client, auth):
    cats = client.get("/categories", headers=auth).json()
    names = {c["name"] for c in cats}
    assert {"Salário", "Mercado", "Moradia", "Outros"} <= names
    accounts = client.get("/accounts", headers=auth).json()
    assert len(accounts) == 1 and accounts[0]["balance_cents"] == 0


def test_lancamento_e_dashboard(client, auth):
    account = client.get("/accounts", headers=auth).json()[0]
    cats = {c["name"]: c["id"] for c in client.get("/categories", headers=auth).json()}
    client.post("/transactions", headers=auth, json={
        "account_id": account["id"], "category_id": cats["Salário"], "kind": "entrada",
        "amount_cents": 770000, "date": "2026-12-01", "description": "Salário"})
    client.post("/transactions", headers=auth, json={
        "account_id": account["id"], "category_id": cats["Moradia"], "kind": "saida",
        "amount_cents": 300000, "date": "2026-12-02", "description": "Aluguel"})
    dash = client.get("/dashboard?month=2026-12", headers=auth).json()
    assert dash["income_cents"] == 770000
    assert dash["expense_cents"] == 300000
    assert dash["result_cents"] == 470000
    assert dash["by_category"][0]["category"] == "Moradia"
    assert dash["accounts"][0]["balance_cents"] == 470000


def test_transferencia_nao_conta_como_gasto(client, auth):
    a1 = client.get("/accounts", headers=auth).json()[0]
    a2 = client.post("/accounts", headers=auth, json={"name": "Wise", "kind": "wise"}).json()
    client.post("/transactions", headers=auth, json={
        "account_id": a1["id"], "to_account_id": a2["id"], "kind": "transferencia",
        "amount_cents": 100000, "date": "2026-12-03", "description": "Reserva"})
    dash = client.get("/dashboard?month=2026-12", headers=auth).json()
    assert dash["expense_cents"] == 300000
    balances = {a["name"]: a["balance_cents"] for a in dash["accounts"]}
    assert balances["Wise"] == 100000


def test_orcamento_e_objetivo(client, auth):
    cats = {c["name"]: c["id"] for c in client.get("/categories", headers=auth).json()}
    client.post("/budgets", headers=auth,
                json={"category_id": cats["Moradia"], "monthly_limit_cents": 320000})
    budgets = client.get("/budgets?month=2026-12", headers=auth).json()
    assert budgets[0]["spent_cents"] == 300000
    assert budgets[0]["percent"] == 93.8

    goal = client.post("/goals", headers=auth, json={
        "name": "Carro", "target_cents": 3000000, "saved_cents": 600000,
        "deadline": "2027-12-01"}).json()
    assert goal["progress_percent"] == 20.0
    assert goal["remaining_cents"] == 2400000
    assert goal["monthly_needed_cents"] > 0


def test_parser_extrato():
    text = """
    Wyciag z rachunku
    2026-12-01 Wynagrodzenie LTM 7 700,00
    02.12.2026 BIEDRONKA KRAKOW -123,45
    03/12/2026 ORLEN PALIWO -250.00
    linha sem transacao
    """
    items = parse_statement_text(text)
    assert len(items) == 3
    assert items[0]["kind"] == "entrada" and items[0]["amount_cents"] == 770000
    assert items[1]["kind"] == "saida" and items[1]["amount_cents"] == 12345
    assert items[2]["amount_cents"] == 25000


def test_importacao_confirma_e_aprende(client, auth):
    account = client.get("/accounts", headers=auth).json()[0]
    cats = {c["name"]: c["id"] for c in client.get("/categories", headers=auth).json()}
    payload = {"account_id": account["id"], "items": [
        {"date": "2026-12-05", "description": "BIEDRONKA 1234", "kind": "saida",
         "amount_cents": 12345, "category_id": cats["Mercado"]},
    ]}
    r = client.post("/import/confirm", headers=auth, json=payload).json()
    assert r == {"created": 1, "skipped": 0}
    # Reimportar o mesmo item: duplicado, nao cria de novo
    r2 = client.post("/import/confirm", headers=auth, json=payload).json()
    assert r2 == {"created": 0, "skipped": 1}


def test_export_csv(client, auth):
    r = client.get("/export/csv", headers=auth)
    assert r.status_code == 200
    assert "Aluguel" in r.text and "data;tipo" in r.text


def test_isolamento_entre_usuarios(client, auth):
    r = client.post("/auth/register", json={"email": "outra@teste.pl", "password": "senha-forte-2"})
    other = {"Authorization": f"Bearer {r.json()['token']}"}
    assert client.get("/transactions", headers=other).json() == []
