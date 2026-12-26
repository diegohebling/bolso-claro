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
            # Tabela A do NBP: mid = PLN por 1 unidade da moeda.
            return [{"table": "A", "no": "249/A/NBP/2026",
                     "effectiveDate": "2026-12-23",
                     "rates": [{"code": "USD", "mid": 4.1542},
                               {"code": "EUR", "mid": 4.4388},
                               {"code": "BRL", "mid": 0.7340}]}]

    monkeypatch.setattr(rates_mod.requests, "get", lambda *a, **k: FakeResp())
    rates_mod._cache.update(at=0.0, data=None)
    data = client.get("/api/rates").json()
    assert data["base"] == "PLN" and data["date"] == "2026-12-23"
    assert set(data["rates"]) == {"BRL", "USD", "EUR", "PLN"}
    assert data["rates"]["PLN"] == 1.0
    assert abs(data["rates"]["BRL"] - 1 / 0.7340) < 1e-9
    assert data["table"] == "249/A/NBP/2026" and data["fetched_at"]
    assert data["fallback"] is False


def test_rates_fallback_quando_fonte_falha(client, monkeypatch):
    from app import rates as rates_mod

    def boom(*a, **k):
        raise RuntimeError("sem rede")

    monkeypatch.setattr(rates_mod.requests, "get", boom)
    rates_mod._cache.update(at=0.0, data=None)
    data = client.get("/api/rates").json()
    assert data["fallback"] is True
    assert set(data["rates"]) == {"BRL", "USD", "EUR", "PLN"}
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


def _pdf_bytes(lines):
    import io
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 800
    for line in lines:
        c.drawString(40, y, line)
        y -= 18
    c.showPage()
    c.save()
    return buf.getvalue()


HOLERITE_PL = [
    "Pasek wynagrodzenia za miesiac grudzien 2026",
    "Wynagrodzenie zasadnicze 10 000,00 PLN",
    "Premia 1 000,00 PLN",
    "Wynagrodzenie brutto 11 000,00 PLN",
    "Skladka emerytalna 9,76% 1 073,60 PLN",
    "Skladka rentowa 1,50% 165,00 PLN",
    "Skladka chorobowa 2,45% 269,50 PLN",
    "Skladka zdrowotna 854,00 PLN",
    "Zaliczka na podatek dochodowy 843,00 PLN",
    "PPK 220,00 PLN",
    "Do wyplaty 7 574,90 PLN",
]

HOLERITE_BR = [
    "Holerite - Competencia 11/2026",
    "Salario base 5.000,00",
    "INSS 11% 550,00",
    "IRRF 350,00",
    "Vale transporte 300,00",
    "FGTS 400,00",
    "Total de vencimentos 5.000,00",
    "Total de descontos 1.200,00",
    "Valor liquido 3.800,00",
]


def test_holerite_pl_preview_separa_impostos_e_liquido(client):
    r = client.post("/auth/register", json={"email": "holerite-pl@teste.pl",
                                            "password": "senha-forte-2"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    data = client.post("/payslips/preview", headers=headers, files={
        "file": ("holerite.pdf", _pdf_bytes(HOLERITE_PL), "application/pdf")}).json()
    assert data["month"] == "2026-12"
    assert data["currency"] == "PLN"
    assert data["gross_cents"] == 1100000
    assert data["net_cents"] == 757490
    assert data["total_deductions_cents"] == 342510
    labels = {d["label"]: d["amount_cents"] for d in data["deductions"]}
    assert labels["ZUS emerytalna (aposentadoria)"] == 107360
    assert labels["Saúde (NFZ)"] == 85400
    assert labels["Imposto de renda (PIT)"] == 84300
    assert sum(labels.values()) == 342510


def test_holerite_br_preview(client):
    r = client.post("/auth/register", json={"email": "holerite-br@teste.pl",
                                            "password": "senha-forte-3"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    data = client.post("/payslips/preview", headers=headers, files={
        "file": ("holerite.pdf", _pdf_bytes(HOLERITE_BR), "application/pdf")}).json()
    assert data["month"] == "2026-11"
    assert data["currency"] == "BRL"
    assert data["gross_cents"] == 500000
    assert data["net_cents"] == 380000
    labels = {d["label"]: d["amount_cents"] for d in data["deductions"]}
    assert labels == {"INSS": 55000, "Imposto de renda (IRRF)": 35000,
                      "Vale-transporte": 30000}  # FGTS nao e desconto


def test_holerite_salva_liquido_sem_duplicar_mes(client):
    r = client.post("/auth/register", json={"email": "holerite-save@teste.pl",
                                            "password": "senha-forte-4"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    account = client.get("/accounts", headers=headers).json()[0]
    payload = {
        "month": "2026-12", "currency": "PLN", "gross_cents": 1100000,
        "net_cents": 757490, "account_id": account["id"],
        "deductions": [
            {"label": "ZUS emerytalna (aposentadoria)", "kind": "previdencia",
             "amount_cents": 107360},
            {"label": "Imposto de renda (PIT)", "kind": "imposto",
             "amount_cents": 84300},
        ],
    }
    saved = client.post("/payslips", headers=headers, json=payload).json()
    assert saved["created"] is True
    assert saved["total_deductions_cents"] == 342510
    # Detalhe incompleto fecha com Outros descontos.
    assert sum(d["amount_cents"] for d in saved["deductions"]) == 342510
    dash = client.get("/dashboard?month=2026-12", headers=headers).json()
    assert dash["income_cents"] == 757490  # contas usam o liquido
    # Dashboard mostra apenas o liquido, de todos os meses de uma vez.
    assert dash["monthly_net"] == [
        {"month": "2026-12", "net_cents": 757490, "currency": "PLN"}]
    assert "payslip" not in dash

    # Reimportar o mesmo mes atualiza, nao duplica lancamento.
    payload["net_cents"] = 760000
    again = client.post("/payslips", headers=headers, json=payload).json()
    assert again["created"] is False
    txs = client.get("/transactions?month=2026-12", headers=headers).json()
    assert len(txs) == 1 and txs[0]["amount_cents"] == 760000
    assert txs[0]["source"] == "holerite"
    assert len(client.get("/payslips", headers=headers).json()) == 1

    # Isolamento: outro usuario nao ve o holerite.
    r2 = client.post("/auth/register", json={"email": "holerite-iso@teste.pl",
                                             "password": "senha-forte-5"})
    h2 = {"Authorization": f"Bearer {r2.json()['token']}"}
    assert client.get("/payslips", headers=h2).json() == []
    assert client.delete(f"/payslips/{saved['id']}", headers=h2).status_code == 404


def test_holerite_reaproveita_salario_do_extrato(client):
    r = client.post("/auth/register", json={"email": "holerite-reuse@teste.pl",
                                            "password": "senha-forte-6"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    account = client.get("/accounts", headers=headers).json()[0]
    cats = {c["name"]: c["id"] for c in client.get("/categories", headers=headers).json()}
    client.post("/transactions", headers=headers, json={
        "account_id": account["id"], "category_id": cats["Salário"],
        "kind": "entrada", "amount_cents": 757490, "date": "2026-12-10",
        "description": "Wynagrodzenie"})
    saved = client.post("/payslips", headers=headers, json={
        "month": "2026-12", "currency": "PLN", "gross_cents": 1100000,
        "net_cents": 757490, "account_id": account["id"], "deductions": []}).json()
    assert saved["transaction_reused"] is True
    txs = client.get("/transactions?month=2026-12", headers=headers).json()
    assert len(txs) == 1  # sem duplicar a entrada do salario


HOLERITE_ADP = [
    "ZUS RMUA / Pasek placowy za okres:",
    "od 01/10/2026 do 31/10/2026",
    "Skladnik placowy Przychody Rozchody Data od Data do Godziny Dni % netto podatek ZUS",
    "Wynagr. zasadnicze 10.500,00 01/10/2026 31/10/2026 176,00 22 X X X",
    "Shift allowance 840,00 01/10/2026 31/10/2026 X X X",
    "Medicover 186,53 01/10/2026 31/10/2026 X X",
    "Dodatkowy przychod 146,46 01/10/2026 31/10/2026 X X X",
    "Zaliczka pod. doch. -1.182,00 01/10/2026 31/10/2026 X",
    "Medicover-ded.employee -1,00 01/10/2026 31/10/2026 X",
    "Potr. jednorazowe -100,00 01/10/2026 31/10/2026 X",
    "Medicover-deduction -186,53 01/10/2026 31/10/2026 X",
    "Ubezp. emerytalne -1.121,08 01/10/2026 31/10/2026 9,76 X X",
    "Ubezp. rentowe -172,30 01/10/2026 31/10/2026 1,50 X X",
    "Ubezp. chorobowe -281,42 01/10/2026 31/10/2026 2,45 X X",
    "Ubezp. zdrowotne -892,05 01/10/2026 31/10/2026 9,00 X",
    "SKLADNIKI INFORMACYJNE",
    "Koszt uzyskania -250,00 01/10/2026 31/10/2026",
    "Razem do netto 11.672,99 -3.936,38",
    "Do wyplaty przelewem 7.736,61",
    "Kwota skladek finansowana przez platnika",
    "Ubezp. emerytalne ZP 1.121,08 Ubezp. emerytalne/rentowe 11.486,46 22.280,64",
]


def test_holerite_adp_layout_real_separa_e_descreve(client):
    r = client.post("/auth/register", json={"email": "holerite-adp@teste.pl",
                                            "password": "senha-forte-7"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    data = client.post("/payslips/preview", headers=headers, files={
        "file": ("holerite.pdf", _pdf_bytes(HOLERITE_ADP),
                 "application/pdf")}).json()
    assert data["month"] == "2026-10"
    assert data["gross_cents"] == 1167299
    assert data["total_deductions_cents"] == 393638
    assert data["net_cents"] == 773661
    assert data["warnings"] == []
    earnings = {e["label"]: e for e in data["earnings"]}
    assert earnings["Salário base"]["amount_cents"] == 1050000
    assert earnings["Adicional de turno"]["description"]
    deductions = {d["label"]: d for d in data["deductions"]}
    assert deductions["Imposto de renda (PIT)"]["amount_cents"] == 118200
    assert deductions["ZUS aposentadoria (emerytalne)"]["amount_cents"] == 112108
    assert deductions["Saúde NFZ (zdrowotne)"]["description"]
    assert sum(d["amount_cents"] for d in data["deductions"]) == 393638
    # Parte do empregador e custo de obtencao nao entram como desconto.
    assert all("ZP" not in d["label"] for d in data["deductions"])

    account = client.get("/accounts", headers=headers).json()[0]
    saved = client.post("/payslips", headers=headers, json={
        "month": data["month"], "currency": "PLN",
        "gross_cents": data["gross_cents"], "net_cents": data["net_cents"],
        "account_id": account["id"], "deductions": data["deductions"],
        "earnings": data["earnings"]}).json()
    assert saved["net_cents"] == 773661
    assert saved["earnings"][0]["description"]
    assert saved["deductions"][0]["description"]
    history = client.get("/payslips", headers=headers).json()
    assert history[0]["net_cents"] == 773661
    assert history[0]["earnings"]


def test_conta_principal_nao_duplica(client):
    r = client.post("/auth/register", json={"email": "dup@teste.pl",
                                            "password": "senha-forte-2"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    accounts = client.get("/accounts", headers=headers).json()
    assert [a["name"] for a in accounts] == ["Conta principal"]
    # Criar de novo com o mesmo nome/moeda devolve a existente.
    again = client.post("/accounts", headers=headers, json={
        "name": "Conta principal", "kind": "banco", "currency": "PLN"}).json()
    assert again["id"] == accounts[0]["id"]
    assert len(client.get("/accounts", headers=headers).json()) == 1
    # Seed idempotente: rodar de novo nao duplica conta nem categorias.
    from app.db import SessionLocal
    from app.main import seed_defaults
    from app.models import User
    from sqlalchemy import select
    db = SessionLocal()
    user = db.scalar(select(User).where(User.email == "dup@teste.pl"))
    cats_before = len(client.get("/categories", headers=headers).json())
    seed_defaults(db, user)
    db.close()
    assert len(client.get("/accounts", headers=headers).json()) == 1
    assert len(client.get("/categories", headers=headers).json()) == cats_before


def test_dedupe_contas_existentes_sem_perder_lancamentos():
    from datetime import date as _date

    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app.db import Base as _Base
    from app.main import _dedupe_accounts
    from app.models import Account, Transaction, User

    eng = create_engine("sqlite://")
    _Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    user = User(email="merge@teste.pl", password_hash="x")
    db.add(user)
    db.commit()
    a1 = Account(user_id=user.id, name="Conta principal", currency="PLN",
                 initial_balance_cents=100)
    a2 = Account(user_id=user.id, name="Conta principal", currency="PLN",
                 initial_balance_cents=200)
    db.add_all([a1, a2])
    db.commit()
    db.add(Transaction(user_id=user.id, account_id=a2.id, kind="entrada",
                       amount_cents=5000, date=_date(2026, 12, 1),
                       description="Salário"))
    db.commit()
    keep_id = a1.id
    db.close()

    assert _dedupe_accounts(eng) == 1
    db = sessionmaker(bind=eng)()
    accounts = db.scalars(select(Account)).all()
    assert len(accounts) == 1
    assert accounts[0].id == keep_id
    assert accounts[0].initial_balance_cents == 300
    tx = db.scalar(select(Transaction))
    assert tx.account_id == keep_id and tx.amount_cents == 5000
    db.close()


def _save_payslip(client, headers, account_id, month, gross, zus=None):
    deductions = []
    if zus is not None:
        deductions.append({"label": "ZUS", "kind": "previdencia",
                           "amount_cents": zus})
    net = gross - (zus or 0) - 100000
    r = client.post("/payslips", headers=headers, json={
        "month": month, "currency": "PLN", "gross_cents": gross,
        "net_cents": net, "account_id": account_id,
        "deductions": deductions})
    assert r.status_code == 200, r.text
    return r.json()


def test_pit_base_acumulada_e_projecao(client):
    # Numeros do Diego (set-nov/2026): base = bruto - ZUS - 250 zl.
    r = client.post("/auth/register", json={"email": "pit@teste.pl",
                                            "password": "senha-forte-7"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    account = client.get("/accounts", headers=headers).json()[0]
    _save_payslip(client, headers, account["id"], "2026-09", 1097418, 150446)
    _save_payslip(client, headers, account["id"], "2026-10", 1185299, 162523)
    _save_payslip(client, headers, account["id"], "2026-11", 1189299, 163053)
    dash = client.get("/dashboard?month=2026-11", headers=headers).json()
    pit = dash["pit"]
    assert pit["limit_cents"] == 12000000
    year = pit["years"][0]
    bases = [m["base_cents"] for m in year["months"]]
    assert bases == [921972, 997776, 1001246]
    assert year["accumulated_cents"] == sum(bases)
    assert year["status"] == "ok"
    assert year["remaining_cents"] == 12000000 - sum(bases)
    assert year["extra_cost_cents"] == 0
    # Ritmo medio cruza bem depois de 2026.
    assert year["crossing_month"] > "2026-12"
    assert year["crossing_within_year"] is False
    assert year["projected_year_end_cents"] == (
        year["accumulated_cents"] + year["avg_base_cents"])


def test_pit_cruza_limite_com_15000_e_avisa(client):
    # Vaga de 15.000 zl brutos: base ~12.694/mes, cruza no 10o mes.
    r = client.post("/auth/register", json={"email": "pit15@teste.pl",
                                            "password": "senha-forte-8"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    account = client.get("/accounts", headers=headers).json()[0]
    for mon in range(1, 10):
        _save_payslip(client, headers, account["id"],
                      f"2027-{mon:02d}", 1500000, 205650)
    dash = client.get("/dashboard?month=2027-09", headers=headers).json()
    year = dash["pit"]["years"][0]
    assert year["months"][0]["base_cents"] == 1269350
    assert year["accumulated_cents"] == 9 * 1269350
    assert year["status"] == "near"  # >80% e cruza no mes seguinte
    assert year["crossing_month"] == "2027-10"
    assert year["crossing_within_year"] is True
    assert year["projected_excess_cents"] > 0
    assert year["projected_extra_cost_cents"] == round(
        year["projected_excess_cents"] * 0.20)

    # Decimo mes: passa do limite, custo extra = 20% do excedente.
    _save_payslip(client, headers, account["id"], "2027-10", 1500000, 205650)
    dash = client.get("/dashboard?month=2027-10", headers=headers).json()
    year = dash["pit"]["years"][0]
    assert year["status"] == "over"
    assert year["excess_cents"] == 10 * 1269350 - 12000000
    assert year["extra_cost_cents"] == round(year["excess_cents"] * 0.20)
    assert year["crossing_month"] == "2027-10"


def test_pit_sem_rubricas_estima_zus_e_ignora_outra_moeda(client):
    r = client.post("/auth/register", json={"email": "pit-est@teste.pl",
                                            "password": "senha-forte-9"})
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    account = client.get("/accounts", headers=headers).json()[0]
    _save_payslip(client, headers, account["id"], "2026-11", 1189299)
    client.post("/payslips", headers=headers, json={
        "month": "2026-10", "currency": "BRL", "gross_cents": 500000,
        "net_cents": 380000, "account_id": account["id"], "deductions": []})
    dash = client.get("/dashboard?month=2026-11", headers=headers).json()
    year = dash["pit"]["years"][0]
    assert year["months_count"] == 1  # BRL fora do PIT
    month = year["months"][0]
    assert month["zus_estimated"] is True
    assert month["zus_cents"] == round(1189299 * 0.1371)
    assert month["base_cents"] == 1189299 - month["zus_cents"] - 25000


def test_area_simples_sobra_e_metas_reprogramadas(client):
    r = client.post("/auth/register", json={
        "email": "simples@teste.pl", "password": "senha-forte-1"})
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    # Sem holerite e sem salario manual: sobra zero, fonte nenhuma.
    plan = client.get("/simple-plan", headers=h).json()
    assert plan["net_salary_source"] == "nenhum"
    assert plan["leftover_cents"] == 0
    # Salario manual 7.700, guardado em conta 5.000 (manual).
    plan = client.put("/simple-plan/settings", headers=h, json={
        "net_salary_cents": 770000, "saved_balance_cents": 500000}).json()
    assert plan["net_salary_cents"] == 770000
    assert plan["net_salary_source"] == "manual"
    assert plan["saved_balance_cents"] == 500000
    # Despesas fixas do orcamento do Diego: 3.000 + 80 + 250 + 500.
    for name, cents in [("Aluguel", 300000), ("Celular", 8000),
                        ("Zona de baixa emissao", 25000), ("Diesel", 50000)]:
        plan = client.post("/fixed-expenses", headers=h, json={
            "name": name, "amount_cents": cents}).json()
    assert plan["fixed_total_cents"] == 383000
    assert plan["leftover_cents"] == 387000  # sobra automatica
    # Meta de 38.700: o guardado em conta (5.000) entra no progresso,
    # faltam 33.700 e, com sobra de 3.870/mes, sao 9 meses.
    client.post("/goals", headers=h, json={
        "name": "Carro", "target_cents": 3870000, "saved_cents": 0})
    plan = client.get("/simple-plan", headers=h).json()
    goal = plan["goals"][0]
    assert goal["account_saved_cents"] == 500000
    assert goal["saved_cents"] == 500000
    assert goal["remaining_cents"] == 3370000
    assert goal["progress_percent"] == round(500000 / 3870000 * 100, 1)
    assert goal["monthly_allocation_cents"] == 387000
    assert goal["months_to_goal"] == 9
    assert goal["estimated_date"] is not None
    # Aba de objetivos usa a mesma sobra e o mesmo guardado.
    goals = client.get("/goals", headers=h).json()
    assert goals[0]["saved_cents"] == 500000
    assert goals[0]["account_saved_cents"] == 500000
    assert goals[0]["remaining_cents"] == 3370000
    assert goals[0]["progress_percent"] == goal["progress_percent"]
    assert goals[0]["monthly_net_cents"] == 387000
    assert goals[0]["months_to_goal_at_pace"] == 9
    # Segunda meta ativa divide a sobra e reprograma as duas; o
    # guardado em conta nao conta duas vezes (fica na primeira).
    client.post("/goals", headers=h, json={
        "name": "Reserva", "target_cents": 1935000, "saved_cents": 0})
    plan = client.get("/simple-plan", headers=h).json()
    assert [g["account_saved_cents"] for g in plan["goals"]] == [500000, 0]
    assert [g["monthly_allocation_cents"] for g in plan["goals"]] == [193500, 193500]
    assert plan["goals"][0]["months_to_goal"] == 18  # 33.700 / 1.935
    assert plan["goals"][1]["months_to_goal"] == 10  # 19.350 / 1.935
    # Mudar o guardado em conta reprograma na hora: 38.700 guardados
    # completam a primeira meta e sobram 5.000 para a segunda.
    plan = client.put("/simple-plan/settings", headers=h, json={
        "net_salary_cents": 770000, "saved_balance_cents": 3870000}).json()
    assert plan["goals"][0]["remaining_cents"] == 0
    assert plan["goals"][0]["progress_percent"] == 100.0
    assert plan["goals"][0]["months_to_goal"] == 0
    assert plan["goals"][1]["account_saved_cents"] == 0
    # Volta ao guardado original para o resto do teste.
    client.put("/simple-plan/settings", headers=h, json={
        "net_salary_cents": 770000, "saved_balance_cents": 500000})
    # Excluir uma fixa aumenta a sobra na hora.
    diesel = [f for f in plan["fixed_expenses"] if f["name"] == "Diesel"][0]
    plan = client.delete(f"/fixed-expenses/{diesel['id']}", headers=h).json()
    assert plan["leftover_cents"] == 437000
    # Dashboard carrega a area simples.
    dash = client.get("/dashboard", headers=h).json()
    assert dash["simple_plan"]["leftover_cents"] == 437000
    # Isolamento: outro usuario nao ve nem apaga as fixas.
    r2 = client.post("/auth/register", json={
        "email": "outro-simples@teste.pl", "password": "senha-forte-1"})
    h2 = {"Authorization": f"Bearer {r2.json()['token']}"}
    assert client.get("/simple-plan", headers=h2).json()["fixed_expenses"] == []
    assert client.delete(
        f"/fixed-expenses/{plan['fixed_expenses'][0]['id']}",
        headers=h2).status_code == 404


def test_area_simples_salario_do_holerite(client):
    r = client.post("/auth/register", json={
        "email": "simples-holerite@teste.pl", "password": "senha-forte-1"})
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    client.post("/payslips", headers=h, json={
        "month": "2026-11", "currency": "PLN", "gross_cents": 1189299,
        "net_cents": 776402, "deductions": [], "earnings": []})
    plan = client.get("/simple-plan", headers=h).json()
    assert plan["net_salary_source"] == "holerite"
    assert plan["net_salary_month"] == "2026-11"
    assert plan["net_salary_cents"] == 776402
    assert plan["leftover_cents"] == 776402


def test_guardado_em_conta_sozinho_reprograma_meta(client):
    # So o guardado em conta, sem salario manual nem fixa: a meta ja
    # puxa o valor, com porcentagem e restante recalculados.
    r = client.post("/auth/register", json={
        "email": "guardado-sozinho@teste.pl", "password": "senha-forte-1"})
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    client.post("/goals", headers=h, json={
        "name": "Carro", "target_cents": 1000000, "saved_cents": 100000})
    plan = client.put("/simple-plan/settings", headers=h, json={
        "net_salary_cents": None, "saved_balance_cents": 400000}).json()
    goal = plan["goals"][0]
    assert goal["goal_saved_cents"] == 100000
    assert goal["account_saved_cents"] == 400000
    assert goal["saved_cents"] == 500000
    assert goal["remaining_cents"] == 500000
    assert goal["progress_percent"] == 50.0
    goals = client.get("/goals", headers=h).json()
    assert goals[0]["saved_cents"] == 500000
    assert goals[0]["progress_percent"] == 50.0
    assert goals[0]["remaining_cents"] == 500000
