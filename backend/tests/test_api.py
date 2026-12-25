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


def test_objetivo_projecao_fim_de_ano_e_data_compra(client, auth):
    # Ritmo ja lancado nos testes acima (dez/2026): entradas 770000,
    # saidas 300000 + 12345 importados = 312345 -> sobram 457655/mes.
    goals = client.get("/goals", headers=auth).json()
    carro = [g for g in goals if g["name"] == "Carro"][0]
    assert carro["pace_months_sampled"] >= 1
    assert carro["monthly_net_cents"] == 457655
    assert carro["avg_income_cents"] == 770000
    assert carro["avg_expense_cents"] == 312345
    # Faltam 2400000; a 457655/mes sao ceil(2400000/457655)=6 meses.
    assert carro["months_to_goal_at_pace"] == 6
    assert carro["estimated_purchase_date"] is not None
    # Projecao fim de ano: guardado + ritmo * meses ate dezembro (incl. atual)
    expected = 600000 + 457655 * carro["months_to_year_end"]
    assert carro["projected_saved_year_end_cents"] == expected
    assert carro["monthly_needed_cents"] > 0


def test_objetivo_sem_ritmo_sem_data(client):
    r = client.post("/auth/register", json={"email": "semritmo@teste.pl",
                                            "password": "senha-forte-3"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    goal = client.post("/goals", headers=headers, json={
        "name": "Computador", "target_cents": 500000, "saved_cents": 0}).json()
    assert goal["monthly_net_cents"] is None
    assert goal["estimated_purchase_date"] is None
    assert goal["projected_saved_year_end_cents"] is None


def test_objetivo_atingido_e_api_prefix(client, auth):
    goal = client.post("/api/goals", headers=auth, json={
        "name": "Reserva", "target_cents": 100000, "saved_cents": 100000}).json()
    assert goal["remaining_cents"] == 0
    assert goal["months_to_goal_at_pace"] == 0
    assert goal["estimated_purchase_date"] is not None
    assert client.get("/api/health").json()["ok"] is True


def test_isolamento_completo_e_logout(client, auth):
    # Usuario B nao ve nada do usuario A e nao apaga dados dele.
    r = client.post("/auth/register", json={"email": "b@teste.pl",
                                            "password": "senha-forte-9"})
    b = {"Authorization": f"Bearer {r.json()['token']}"}
    assert client.get("/me", headers=b).json()["email"] == "b@teste.pl"
    assert client.get("/transactions", headers=b).json() == []
    assert client.get("/goals", headers=b).json() == []
    assert client.get("/budgets", headers=b).json() == []
    dash_b = client.get("/dashboard", headers=b).json()
    assert dash_b["income_cents"] == 0 and dash_b["expense_cents"] == 0
    assert len(client.get("/accounts", headers=b).json()) == 1  # so a dele
    tx_a = client.get("/transactions", headers=auth).json()[0]
    goal_a = client.get("/goals", headers=auth).json()[0]
    assert client.delete(f"/transactions/{tx_a['id']}", headers=b).status_code == 404
    assert client.delete(f"/goals/{goal_a['id']}", headers=b).status_code == 404
    assert "Aluguel" not in client.get("/export/csv", headers=b).text
    # Logout invalida a sessao no servidor.
    assert client.post("/auth/logout", headers=b).json() == {"ok": True}
    assert client.get("/me", headers=b).status_code == 401


def test_export_excel_e_pdf_por_categoria_e_dia(client, auth):
    import io as _io
    from openpyxl import load_workbook
    from pypdf import PdfReader

    r = client.get("/export/xlsx?month=2026-12", headers=auth)
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["content-type"]
    wb = load_workbook(_io.BytesIO(r.content))
    assert {"Resumo", "Gastos por categoria", "Soma por dia",
            "Lançamentos"} <= set(wb.sheetnames)
    cats = {row[0].value: row[1].value
            for row in wb["Gastos por categoria"].iter_rows(min_row=2)}
    assert cats["Moradia"] == 3000.00
    assert cats["TOTAL"] == 3123.45
    days = {row[0].value: (row[1].value, row[2].value)
            for row in wb["Soma por dia"].iter_rows(min_row=2)}
    assert days["2026-12-01"] == (7700.00, 0)
    assert days["2026-12-02"] == (0, 3000.00)

    r = client.get("/export/pdf?month=2026-12", headers=auth)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    text = "".join(page.extract_text() or ""
                   for page in PdfReader(_io.BytesIO(r.content)).pages)
    assert "Gastos por categoria" in text and "Moradia" in text
    assert "Soma por dia" in text and "2026-12-02" in text

    # Exportacao exige login e nao vaza dados de outro usuario.
    assert client.get("/export/xlsx?month=2026-12").status_code == 401


def _fake_google(monkeypatch, claims):
    import app.main as main
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "teste.apps.googleusercontent.com")
    monkeypatch.setattr(main, "verify_google_id_token",
                        lambda credential: claims)


def test_google_config_desligado_sem_client_id(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    cfg = client.get("/auth/config").json()
    assert cfg == {"google_enabled": False, "google_client_id": None}
    r = client.post("/auth/google", json={"credential": "x"})
    assert r.status_code == 503


def test_google_cria_conta_vinculada_ao_gmail(client, monkeypatch):
    _fake_google(monkeypatch, {"email": "NovoGmail@Gmail.com",
                               "email_verified": True, "sub": "google-sub-1"})
    r = client.post("/auth/google", json={"credential": "token"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["email"] == "novogmail@gmail.com"
    assert data["created"] is True and data["google_linked"] is True
    headers = {"Authorization": f"Bearer {data['token']}"}
    me = client.get("/me", headers=headers).json()
    assert me["email"] == "novogmail@gmail.com" and me["google_linked"] is True
    # Conta nova ja nasce com categorias e conta principal, isolada.
    assert len(client.get("/accounts", headers=headers).json()) == 1
    assert client.get("/transactions", headers=headers).json() == []
    # Sem senha: login por senha orienta a usar o Google.
    r2 = client.post("/auth/login", json={"email": "novogmail@gmail.com",
                                           "password": "qualquer-123"})
    assert r2.status_code == 401 and "Google" in r2.json()["detail"]
    # Segundo login com Google entra na mesma conta, sem duplicar.
    r3 = client.post("/auth/google", json={"credential": "token"}).json()
    assert r3["created"] is False
    h3 = {"Authorization": f"Bearer {r3['token']}"}
    assert client.get("/me", headers=h3).json()["id"] == me["id"]


def test_google_vincula_conta_existente_pelo_email(client, auth, monkeypatch):
    # diego@teste.pl ja existe com senha (fixture auth) e tem dados.
    antes = client.get("/me", headers=auth).json()
    assert antes["google_linked"] is False
    _fake_google(monkeypatch, {"email": "diego@teste.pl",
                               "email_verified": True, "sub": "google-sub-diego"})
    r = client.post("/auth/google", json={"credential": "token"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["created"] is False and data["google_linked"] is True
    headers = {"Authorization": f"Bearer {data['token']}"}
    me = client.get("/me", headers=headers).json()
    assert me["id"] == antes["id"]  # mesma conta, mesmos dados
    assert client.get("/transactions", headers=headers).json()
    # Senha antiga continua funcionando depois do vinculo.
    r2 = client.post("/auth/login", json={"email": "diego@teste.pl",
                                           "password": "senha-forte-1"})
    assert r2.status_code == 200


def test_google_email_nao_verificado_e_token_invalido(client, monkeypatch):
    _fake_google(monkeypatch, {"email": "x@gmail.com",
                               "email_verified": False, "sub": "sub-x"})
    assert client.post("/auth/google",
                       json={"credential": "token"}).status_code == 401
    import app.main as main
    def boom(credential):
        raise ValueError("invalido")
    monkeypatch.setattr(main, "verify_google_id_token", boom)
    assert client.post("/auth/google",
                       json={"credential": "token"}).status_code == 401


def test_google_isolamento_entre_usuarios(client, monkeypatch):
    _fake_google(monkeypatch, {"email": "isolado@gmail.com",
                               "email_verified": True, "sub": "google-sub-iso"})
    data = client.post("/auth/google", json={"credential": "token"}).json()
    headers = {"Authorization": f"Bearer {data['token']}"}
    # Nao ve lancamentos/objetivos de diego@teste.pl nem exporta dados dele.
    assert client.get("/transactions", headers=headers).json() == []
    assert client.get("/goals", headers=headers).json() == []
    assert "Aluguel" not in client.get("/export/csv", headers=headers).text


def test_rates_cotacao_atual(client, monkeypatch):
    from app import rates as rates_mod

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"base": "PLN", "date": "2026-12-24",
                    "rates": {"BRL": 1.3656, "USD": 0.24173, "EUR": 0.22602}}

    monkeypatch.setattr(rates_mod.requests, "get", lambda *a, **k: FakeResp())
    rates_mod._cache.update(at=0.0, data=None)
    data = client.get("/api/rates").json()
    assert data["base"] == "PLN" and data["date"] == "2026-12-24"
    assert set(data["rates"]) == {"BRL", "USD", "EUR"}
    assert data["fallback"] is False


def test_rates_fallback_quando_fonte_falha(client, monkeypatch):
    from app import rates as rates_mod

    def boom(*a, **k):
        raise RuntimeError("sem rede")

    monkeypatch.setattr(rates_mod.requests, "get", boom)
    rates_mod._cache.update(at=0.0, data=None)
    data = client.get("/api/rates").json()
    assert data["fallback"] is True
    assert set(data["rates"]) == {"BRL", "USD", "EUR"}
    assert all(v > 0 for v in data["rates"].values())


def test_regua_objetivo_aporte_considera_reserva(client):
    # Regua do frontend: aporte = ceil((alvo - ja guardado) / meses).
    # O backend entrega remaining ja descontando a reserva; conferir a conta
    # para 1, 6, 12 e 60 meses e que o ritmo atual alcanca ou nao.
    import math
    r = client.post("/auth/register", json={"email": "regua@teste.pl",
                                            "password": "senha-forte-9"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    goal = client.post("/goals", headers=headers, json={
        "name": "Carro", "target_cents": 3000000, "saved_cents": 600000}).json()
    assert goal["remaining_cents"] == 2400000
    for months, expected in [(1, 2400000), (6, 400000), (12, 200000), (60, 40000)]:
        assert math.ceil(goal["remaining_cents"] / months) == expected
