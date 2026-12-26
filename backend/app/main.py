import calendar
import csv
import hashlib
import io
import json
import logging
import math
import os
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from .google_auth import google_client_id, verify_google_id_token
from .categorize import DEFAULT_CATEGORIES, learned_pattern, normalize, suggest_category_name
from .db import Base, engine, get_db
from .models import (Account, Budget, Category, CategoryRule, FixedExpense,
                     Goal, Payslip, Session, SimpleSettings, Transaction, User)
from .parser import dedupe_hash, parse_pdf
from .payslip import parse_payslip_pdf
from .pit import pit_tracking
from .rates import get_rates
from .reports import build_pdf, build_xlsx
from .security import hash_password, hash_token, new_token, verify_password

from contextlib import asynccontextmanager


def _migrate_users_table():
    """Migracao leve para bancos ja existentes (Neon): adiciona google_sub
    e permite password_hash nulo (contas so com Google)."""
    from sqlalchemy import inspect, text
    inspector = inspect(engine)
    if "users" not in inspector.get_table_names():
        return
    columns = {c["name"]: c for c in inspector.get_columns("users")}
    with engine.begin() as conn:
        if "google_sub" not in columns:
            conn.execute(text(
                "ALTER TABLE users ADD COLUMN google_sub VARCHAR(255)"))
            conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub "
                "ON users (google_sub)"))
        if engine.dialect.name == "postgresql" and not columns["password_hash"]["nullable"]:
            conn.execute(text(
                "ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL"))


def _migrate_payslips_table():
    from sqlalchemy import inspect, text
    inspector = inspect(engine)
    if "payslips" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("payslips")}
    if "earnings_json" not in columns:
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE payslips ADD COLUMN earnings_json TEXT "
                "DEFAULT '[]'"))


def _dedupe_accounts(bind=None):
    """Limpa contas duplicadas do mesmo usuario (mesmo nome e moeda),
    sem perder lancamentos: move transacoes e holerites para a conta
    mais antiga, soma o saldo inicial e apaga as copias. Depois cria
    indice unico para nao duplicar de novo."""
    from sqlalchemy import inspect, text
    bind = bind or engine
    inspector = inspect(bind)
    if "accounts" not in inspector.get_table_names():
        return 0
    removed = 0
    with bind.begin() as conn:
        rows = conn.execute(text(
            "SELECT id, user_id, name, currency, initial_balance_cents "
            "FROM accounts ORDER BY id")).fetchall()
        keep: dict[tuple, tuple] = {}
        for acc_id, user_id, name, currency, initial in rows:
            key = (user_id, (name or "").strip().lower(), currency)
            if key not in keep:
                keep[key] = (acc_id, initial or 0)
                continue
            keep_id, keep_initial = keep[key]
            conn.execute(text(
                "UPDATE transactions SET account_id = :keep "
                "WHERE account_id = :dup"), {"keep": keep_id, "dup": acc_id})
            conn.execute(text(
                "UPDATE transactions SET to_account_id = :keep "
                "WHERE to_account_id = :dup"), {"keep": keep_id, "dup": acc_id})
            if "payslips" in inspector.get_table_names():
                conn.execute(text(
                    "UPDATE payslips SET account_id = :keep "
                    "WHERE account_id = :dup"), {"keep": keep_id, "dup": acc_id})
            keep_initial += initial or 0
            keep[key] = (keep_id, keep_initial)
            conn.execute(text(
                "UPDATE accounts SET initial_balance_cents = :bal "
                "WHERE id = :keep"), {"bal": keep_initial, "keep": keep_id})
            conn.execute(text("DELETE FROM accounts WHERE id = :dup"),
                         {"dup": acc_id})
            removed += 1
        # Trava no banco: mesmo usuario nao tem duas contas com o
        # mesmo nome e moeda.
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS "
            "ix_accounts_user_name_currency "
            "ON accounts (user_id, name, currency)"))
    return removed


@asynccontextmanager
async def lifespan(_app):
    Base.metadata.create_all(engine)
    _migrate_users_table()
    _migrate_payslips_table()
    _dedupe_accounts()
    yield


app = FastAPI(title="Bolso Claro API", version="0.2.0", lifespan=lifespan)

_DEFAULT_ORIGINS = [
    "https://bolsoclaro.top",
    "https://www.bolsoclaro.top",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
_env_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_DEFAULT_ORIGINS + _env_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ApiPrefixMiddleware:
    """Frontend chama /api/...; as rotas vivem na raiz. Reescreve o caminho."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            path = scope.get("path", "")
            if path == "/api" or path.startswith("/api/"):
                scope = dict(scope)
                scope["path"] = path[4:] or "/"
                if scope.get("raw_path"):
                    scope["raw_path"] = scope["path"].encode()
        await self.app(scope, receive, send)


app.add_middleware(ApiPrefixMiddleware)


@app.get("/health")
def health():
    return {"ok": True, "app": "bolso-claro"}


@app.get("/rates")
def rates():
    """Cotacao atual (por 1 PLN) para exibir em BRL, USD ou EUR."""
    return get_rates()


# ---------- schemas ----------
class AuthIn(BaseModel):
    email: str
    password: str = Field(min_length=8)


class GoogleAuthIn(BaseModel):
    credential: str


class AccountIn(BaseModel):
    name: str
    kind: str = "banco"
    currency: str = "PLN"
    initial_balance_cents: int = 0


class CategoryIn(BaseModel):
    name: str
    kind: str


class TransactionIn(BaseModel):
    account_id: int
    to_account_id: int | None = None
    category_id: int | None = None
    kind: str  # entrada | saida | transferencia
    amount_cents: int = Field(gt=0)
    date: date
    description: str = ""


class BudgetIn(BaseModel):
    category_id: int
    monthly_limit_cents: int = Field(ge=0)


class GoalIn(BaseModel):
    name: str
    target_cents: int = Field(gt=0)
    saved_cents: int = 0
    deadline: date | None = None
    currency: str = "PLN"


class FixedExpenseIn(BaseModel):
    name: str
    amount_cents: int = Field(gt=0)
    currency: str = "PLN"


class SimpleSettingsIn(BaseModel):
    # None = usar o liquido do holerite mais recente.
    net_salary_cents: int | None = Field(default=None, ge=0)
    saved_balance_cents: int = Field(default=0, ge=0)


class ImportItem(BaseModel):
    date: date
    description: str
    kind: str
    amount_cents: int = Field(gt=0)
    category_id: int | None = None
    ignore: bool = False


class ImportConfirmIn(BaseModel):
    account_id: int
    items: list[ImportItem]


class PayslipDeductionIn(BaseModel):
    label: str
    kind: str = "outros"  # imposto | previdencia | saude | poupanca | beneficio | outros
    amount_cents: int = Field(ge=0)
    original_label: str = ""
    description: str = ""


class PayslipEarningIn(BaseModel):
    label: str
    amount_cents: int = Field(ge=0)
    original_label: str = ""
    description: str = ""


class PayslipIn(BaseModel):
    month: str  # AAAA-MM
    currency: str = "PLN"
    gross_cents: int = Field(ge=0)
    net_cents: int = Field(gt=0)
    deductions: list[PayslipDeductionIn] = []
    earnings: list[PayslipEarningIn] = []
    account_id: int | None = None


# ---------- auth ----------
def current_user(authorization: str = Header(default=""), db: DBSession = Depends(get_db)) -> User:
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "Faça login para continuar")
    session = db.scalar(select(Session).where(Session.token_hash == hash_token(token)))
    if session is None:
        raise HTTPException(401, "Sessão inválida ou expirada")
    user = db.get(User, session.user_id)
    if user is None:
        raise HTTPException(401, "Sessão inválida ou expirada")
    return user


def seed_defaults(db: DBSession, user: User):
    """Idempotente: rodar de novo (cadastro, login Google, retry) nao
    duplica categorias nem a Conta principal."""
    existing_cats = {(c.name, c.kind) for c in db.scalars(
        select(Category).where(Category.user_id == user.id)).all()}
    for name, kind in DEFAULT_CATEGORIES:
        if (name, kind) not in existing_cats:
            db.add(Category(user_id=user.id, name=name, kind=kind))
    has_account = db.scalar(select(Account).where(
        Account.user_id == user.id, Account.name == "Conta principal",
        Account.currency == "PLN"))
    if has_account is None:
        db.add(Account(user_id=user.id, name="Conta principal",
                       kind="banco", currency="PLN"))
    db.commit()


@app.post("/auth/register")
def register(data: AuthIn, db: DBSession = Depends(get_db)):
    email = data.email.strip().lower()
    if "@" not in email:
        raise HTTPException(422, "Email inválido")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Este email já tem conta")
    user = User(email=email, password_hash=hash_password(data.password))
    db.add(user)
    db.commit()
    db.refresh(user)
    seed_defaults(db, user)
    return login(data, db)


@app.post("/auth/login")
def login(data: AuthIn, db: DBSession = Depends(get_db)):
    email = data.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        raise HTTPException(401, "Email ou senha incorretos")
    if not user.password_hash:
        raise HTTPException(401, "Esta conta entra com Google. Use o botão Entrar com Google.")
    if not verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Email ou senha incorretos")
    token = new_token()
    db.add(Session(user_id=user.id, token_hash=hash_token(token)))
    db.commit()
    return {"token": token, "email": user.email}


def _issue_session(db: DBSession, user: User) -> dict:
    token = new_token()
    db.add(Session(user_id=user.id, token_hash=hash_token(token)))
    db.commit()
    return {"token": token, "email": user.email,
            "google_linked": bool(user.google_sub)}


@app.get("/auth/config")
def auth_config():
    """O frontend usa isto para mostrar o botao do Google so quando
    o Client ID estiver configurado no servidor."""
    client_id = google_client_id()
    return {"google_enabled": bool(client_id),
            "google_client_id": client_id or None}


@app.post("/auth/google")
def google_login(data: GoogleAuthIn, db: DBSession = Depends(get_db)):
    """Entrar com Google: vincula pelo email verificado do Gmail.

    Se ja existe conta com esse email, entra nela e grava o vinculo
    (google_sub). Se nao existe, cria a conta ja vinculada, com as
    categorias e a conta principal padrao. Email/senha segue valendo
    para quem ja tinha senha."""
    if not google_client_id():
        raise HTTPException(503, "Login com Google ainda não configurado")
    try:
        claims = verify_google_id_token(data.credential)
    except Exception as exc:
        # Registra a causa real no log do servidor e mostra em
        # portugues simples, sem esconder erro de configuracao.
        logging.getLogger("bolso-claro").exception(
            "Falha ao verificar login Google: %s", exc)
        msg = str(exc).lower()
        if isinstance(exc, (ImportError, ModuleNotFoundError)):
            raise HTTPException(500, "O servidor está sem uma peça do "
                                "login do Google. Tente de novo em "
                                "instantes ou entre com email e senha.")
        if "expired" in msg or "too early" in msg or "clock" in msg:
            raise HTTPException(401, "O login do Google expirou. "
                                "Toque em Continuar com o Google de novo.")
        if "audience" in msg or "aud" in msg:
            raise HTTPException(500, "O login do Google está configurado "
                                "para outro endereço. Entre com email "
                                "e senha por enquanto.")
        raise HTTPException(401, "Não consegui confirmar seu login do "
                            "Google. Toque de novo ou entre com email "
                            "e senha.")
    email = str(claims.get("email") or "").strip().lower()
    sub = str(claims.get("sub") or "").strip()
    if not email or "@" not in email or not sub:
        raise HTTPException(401, "Conta Google sem email válido")
    if claims.get("email_verified") not in (True, "true", "True"):
        raise HTTPException(401, "Email do Google não verificado")

    user = db.scalar(select(User).where(User.google_sub == sub))
    created = False
    if user is None:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(email=email, password_hash=None, google_sub=sub)
            db.add(user)
            db.commit()
            db.refresh(user)
            seed_defaults(db, user)
            created = True
        elif user.google_sub and user.google_sub != sub:
            raise HTTPException(
                409, "Este email já está vinculado a outra conta Google")
        else:
            user.google_sub = sub  # vincula a conta existente ao Gmail
            db.commit()
    result = _issue_session(db, user)
    result["created"] = created
    return result


@app.get("/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "email": user.email,
            "google_linked": bool(user.google_sub)}


@app.post("/auth/logout")
def logout(authorization: str = Header(default=""),
           user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    token = authorization.removeprefix("Bearer ").strip()
    session = db.scalar(select(Session).where(
        Session.token_hash == hash_token(token), Session.user_id == user.id))
    if session is not None:
        db.delete(session)
        db.commit()
    return {"ok": True}


# ---------- helpers ----------
def own_account(db, user, account_id):
    account = db.get(Account, account_id)
    if account is None or account.user_id != user.id:
        raise HTTPException(404, "Conta não encontrada")
    return account


def own_category(db, user, category_id):
    if category_id is None:
        return None
    category = db.get(Category, category_id)
    if category is None or category.user_id != user.id:
        raise HTTPException(404, "Categoria não encontrada")
    return category


def account_balance(db, account) -> int:
    total = account.initial_balance_cents
    rows = db.execute(
        select(Transaction.kind, Transaction.account_id, Transaction.to_account_id,
               func.sum(Transaction.amount_cents))
        .where((Transaction.account_id == account.id) | (Transaction.to_account_id == account.id))
        .group_by(Transaction.kind, Transaction.account_id, Transaction.to_account_id)
    ).all()
    for kind, from_id, to_id, amount in rows:
        if kind == "entrada" and from_id == account.id:
            total += amount
        elif kind == "saida" and from_id == account.id:
            total -= amount
        elif kind == "transferencia":
            if from_id == account.id:
                total -= amount
            if to_id == account.id:
                total += amount
    return total


def month_range(month: str) -> tuple[date, date]:
    try:
        year, mon = (int(p) for p in month.split("-"))
        start = date(year, mon, 1)
        end = date(year + (mon == 12), mon % 12 + 1, 1)
    except (ValueError, TypeError):
        raise HTTPException(422, "Mês inválido, use AAAA-MM")
    return start, end


# ---------- area simples: salario, fixas, sobra, metas ----------
def _simple_settings(db: DBSession, user: User) -> SimpleSettings:
    settings = db.scalar(select(SimpleSettings).where(
        SimpleSettings.user_id == user.id))
    if settings is None:
        settings = SimpleSettings(user_id=user.id)
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings


def _account_shares(goals: list[Goal], saved_balance_cents: int) -> dict[int, int]:
    """Distribui o guardado em conta entre as metas, em ordem, sem
    contar o mesmo dinheiro duas vezes: cada meta recebe no maximo o
    que falta para ela (alvo menos o ja guardado nela), e o restante
    segue para a proxima meta."""
    shares: dict[int, int] = {}
    available = max(saved_balance_cents, 0)
    for goal in goals:
        need = max(goal.target_cents - goal.saved_cents, 0)
        share = min(need, available)
        shares[goal.id] = share
        available -= share
    return shares


def simple_plan(db: DBSession, user: User, today: date | None = None) -> dict:
    """Visao limpa do mes: salario liquido, despesas fixas, sobra
    automatica, guardado em conta (manual) e metas reprogramadas
    com base na sobra (dividida entre as metas ainda nao atingidas)."""
    today = today or date.today()
    settings = _simple_settings(db, user)
    fixed = db.scalars(select(FixedExpense).where(
        FixedExpense.user_id == user.id).order_by(FixedExpense.id)).all()
    fixed_total = sum(f.amount_cents for f in fixed)

    if settings.net_salary_cents is not None:
        net_salary, source, salary_month = settings.net_salary_cents, "manual", None
    else:
        latest = db.scalar(select(Payslip).where(
            Payslip.user_id == user.id, Payslip.currency == "PLN")
            .order_by(Payslip.month.desc()))
        if latest is not None:
            net_salary, source, salary_month = latest.net_cents, "holerite", latest.month
        else:
            net_salary, source, salary_month = 0, "nenhum", None
    leftover = net_salary - fixed_total

    goals = db.scalars(select(Goal).where(Goal.user_id == user.id)
                       .order_by(Goal.id)).all()
    # O guardado em conta entra no progresso da meta (sem duplicar
    # entre metas): efetivo = guardado na meta + parte da conta.
    shares = _account_shares(goals, settings.saved_balance_cents)
    effective = {g.id: g.saved_cents + shares.get(g.id, 0) for g in goals}
    active = [g for g in goals if g.target_cents > effective[g.id]]
    # Sobra dividida igualmente entre as metas ativas; com uma meta
    # so, ela recebe a sobra inteira.
    allocation = leftover // len(active) if active and leftover > 0 else 0
    goal_rows = []
    for goal in goals:
        saved = effective[goal.id]
        remaining = max(goal.target_cents - saved, 0)
        months = estimated = None
        if remaining == 0:
            months, estimated = 0, today
        elif allocation > 0:
            months = math.ceil(remaining / allocation)
            estimated = _add_months(today, months)
        goal_rows.append({
            "id": goal.id, "name": goal.name,
            "target_cents": goal.target_cents,
            "saved_cents": saved,
            "goal_saved_cents": goal.saved_cents,
            "account_saved_cents": shares.get(goal.id, 0),
            "remaining_cents": remaining,
            "currency": goal.currency,
            "progress_percent": min(round(saved / goal.target_cents * 100, 1), 100.0)
                                if goal.target_cents else 0,
            "monthly_allocation_cents": allocation if remaining else 0,
            "months_to_goal": months,
            "estimated_date": estimated.isoformat() if estimated else None,
        })
    return {
        "currency": "PLN",
        "net_salary_cents": net_salary,
        "net_salary_source": source,  # manual | holerite | nenhum
        "net_salary_month": salary_month,
        "manual_net_salary_cents": settings.net_salary_cents,
        "fixed_expenses": [{"id": f.id, "name": f.name,
                            "amount_cents": f.amount_cents,
                            "currency": f.currency} for f in fixed],
        "fixed_total_cents": fixed_total,
        "leftover_cents": leftover,
        "saved_balance_cents": settings.saved_balance_cents,
        "goals": goal_rows,
    }


@app.get("/simple-plan")
def get_simple_plan(user: User = Depends(current_user),
                    db: DBSession = Depends(get_db)):
    return simple_plan(db, user)


@app.put("/simple-plan/settings")
def put_simple_settings(data: SimpleSettingsIn,
                        user: User = Depends(current_user),
                        db: DBSession = Depends(get_db)):
    settings = _simple_settings(db, user)
    settings.net_salary_cents = data.net_salary_cents
    settings.saved_balance_cents = data.saved_balance_cents
    db.commit()
    return simple_plan(db, user)


@app.post("/fixed-expenses")
def create_fixed_expense(data: FixedExpenseIn,
                         user: User = Depends(current_user),
                         db: DBSession = Depends(get_db)):
    name = data.name.strip()
    if not name:
        raise HTTPException(422, "Dê um nome para a despesa fixa")
    expense = FixedExpense(user_id=user.id, name=name,
                           amount_cents=data.amount_cents,
                           currency=data.currency)
    db.add(expense)
    db.commit()
    return simple_plan(db, user)


@app.patch("/fixed-expenses/{expense_id}")
def update_fixed_expense(expense_id: int, data: FixedExpenseIn,
                         user: User = Depends(current_user),
                         db: DBSession = Depends(get_db)):
    expense = db.get(FixedExpense, expense_id)
    if expense is None or expense.user_id != user.id:
        raise HTTPException(404, "Despesa fixa não encontrada")
    expense.name = data.name.strip() or expense.name
    expense.amount_cents = data.amount_cents
    expense.currency = data.currency
    db.commit()
    return simple_plan(db, user)


@app.delete("/fixed-expenses/{expense_id}")
def delete_fixed_expense(expense_id: int,
                         user: User = Depends(current_user),
                         db: DBSession = Depends(get_db)):
    expense = db.get(FixedExpense, expense_id)
    if expense is None or expense.user_id != user.id:
        raise HTTPException(404, "Despesa fixa não encontrada")
    db.delete(expense)
    db.commit()
    return simple_plan(db, user)


# ---------- contas e categorias ----------
@app.get("/accounts")
def list_accounts(user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    accounts = db.scalars(select(Account).where(Account.user_id == user.id)).all()
    return [{"id": a.id, "name": a.name, "kind": a.kind, "currency": a.currency,
             "balance_cents": account_balance(db, a)} for a in accounts]


@app.post("/accounts")
def create_account(data: AccountIn, user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    # Idempotente: mesma conta (nome+moeda) nao duplica; devolve a existente.
    name = data.name.strip()
    existing = db.scalar(select(Account).where(
        Account.user_id == user.id, Account.currency == data.currency,
        func.lower(Account.name) == name.lower()))
    if existing is not None:
        return {"id": existing.id, "name": existing.name, "kind": existing.kind,
                "currency": existing.currency,
                "balance_cents": account_balance(db, existing)}
    account = Account(user_id=user.id, name=name, kind=data.kind,
                      currency=data.currency,
                      initial_balance_cents=data.initial_balance_cents)
    db.add(account)
    db.commit()
    db.refresh(account)
    return {"id": account.id, "name": account.name, "kind": account.kind,
            "currency": account.currency, "balance_cents": account.initial_balance_cents}


@app.get("/categories")
def list_categories(user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    cats = db.scalars(select(Category).where(Category.user_id == user.id)
                      .order_by(Category.kind, Category.name)).all()
    return [{"id": c.id, "name": c.name, "kind": c.kind} for c in cats]


@app.post("/categories")
def create_category(data: CategoryIn, user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    if data.kind not in ("entrada", "saida"):
        raise HTTPException(422, "Tipo deve ser entrada ou saida")
    category = Category(user_id=user.id, name=data.name.strip(), kind=data.kind)
    db.add(category)
    db.commit()
    db.refresh(category)
    return {"id": category.id, "name": category.name, "kind": category.kind}


# ---------- lancamentos ----------
def tx_out(tx: Transaction):
    return {"id": tx.id, "account_id": tx.account_id, "to_account_id": tx.to_account_id,
            "category_id": tx.category_id, "kind": tx.kind, "amount_cents": tx.amount_cents,
            "date": tx.date.isoformat(), "description": tx.description, "source": tx.source}


@app.get("/transactions")
def list_transactions(month: str | None = None, kind: str | None = None,
                      category_id: int | None = None, q: str | None = None,
                      user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    stmt = select(Transaction).where(Transaction.user_id == user.id)
    if month:
        start, end = month_range(month)
        stmt = stmt.where(Transaction.date >= start, Transaction.date < end)
    if kind:
        stmt = stmt.where(Transaction.kind == kind)
    if category_id:
        stmt = stmt.where(Transaction.category_id == category_id)
    if q:
        stmt = stmt.where(Transaction.description.ilike(f"%{q}%"))
    rows = db.scalars(stmt.order_by(Transaction.date.desc(), Transaction.id.desc())).all()
    return [tx_out(t) for t in rows]


@app.post("/transactions")
def create_transaction(data: TransactionIn, user: User = Depends(current_user),
                       db: DBSession = Depends(get_db)):
    if data.kind not in ("entrada", "saida", "transferencia"):
        raise HTTPException(422, "Tipo inválido")
    own_account(db, user, data.account_id)
    if data.kind == "transferencia":
        if not data.to_account_id or data.to_account_id == data.account_id:
            raise HTTPException(422, "Transferência precisa de conta de destino diferente")
        own_account(db, user, data.to_account_id)
    own_category(db, user, data.category_id)
    tx = Transaction(user_id=user.id, **data.model_dump())
    db.add(tx)
    db.commit()
    db.refresh(tx)
    return tx_out(tx)


@app.delete("/transactions/{tx_id}")
def delete_transaction(tx_id: int, user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    tx = db.get(Transaction, tx_id)
    if tx is None or tx.user_id != user.id:
        raise HTTPException(404, "Lançamento não encontrado")
    db.delete(tx)
    db.commit()
    return {"ok": True}


# ---------- dashboard ----------
@app.get("/dashboard")
def dashboard(month: str = Query(default_factory=lambda: date.today().strftime("%Y-%m")),
              user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    start, end = month_range(month)
    rows = db.execute(
        select(Transaction.kind, func.sum(Transaction.amount_cents))
        .where(Transaction.user_id == user.id, Transaction.date >= start, Transaction.date < end,
               Transaction.kind.in_(["entrada", "saida"]))
        .group_by(Transaction.kind)
    ).all()
    totals = {kind: amount or 0 for kind, amount in rows}
    income, expense = totals.get("entrada", 0), totals.get("saida", 0)

    by_category = db.execute(
        select(Category.name, func.sum(Transaction.amount_cents))
        .join(Category, Transaction.category_id == Category.id, isouter=True)
        .where(Transaction.user_id == user.id, Transaction.kind == "saida",
               Transaction.date >= start, Transaction.date < end)
        .group_by(Category.name)
        .order_by(func.sum(Transaction.amount_cents).desc())
    ).all()

    daily = db.execute(
        select(Transaction.date, func.sum(Transaction.amount_cents))
        .where(Transaction.user_id == user.id, Transaction.kind == "saida",
               Transaction.date >= start, Transaction.date < end)
        .group_by(Transaction.date).order_by(Transaction.date)
    ).all()

    days_in_month = (end - start).days
    today = date.today()
    elapsed = min(max((today - start).days + 1, 1), days_in_month) if start <= today < end else days_in_month
    projected_expense = round(expense / elapsed * days_in_month) if expense else 0

    accounts = db.scalars(select(Account).where(Account.user_id == user.id)).all()
    # Dashboard: apenas o liquido mensal, de todos os meses de uma vez
    # (sem escolher mes em dropdown e sem bruto/impostos aqui; o detalhe
    # completo continua na aba Holerite).
    payslips = db.scalars(select(Payslip).where(Payslip.user_id == user.id)
                          .order_by(Payslip.month)).all()
    return {
        "month": month,
        "monthly_net": [{"month": p.month, "net_cents": p.net_cents,
                         "currency": p.currency} for p in payslips],
        # Base do PIT acumulada no ano vs limite de 120.000 zl (faixa 32%).
        "pit": pit_tracking(payslips),
        # Area simples: salario liquido, fixas, sobra, guardado, metas.
        "simple_plan": simple_plan(db, user),
        "income_cents": income,
        "expense_cents": expense,
        "result_cents": income - expense,
        "projected_expense_cents": projected_expense,
        "projected_result_cents": income - projected_expense,
        "daily_average_expense_cents": round(expense / elapsed) if expense else 0,
        "savings_rate_percent": round((income - expense) / income * 100, 1) if income else None,
        "by_category": [{"category": name or "Sem categoria", "amount_cents": amount}
                        for name, amount in by_category],
        "daily_expense": [{"date": d.isoformat(), "amount_cents": amount} for d, amount in daily],
        "accounts": [{"id": a.id, "name": a.name, "currency": a.currency,
                      "balance_cents": account_balance(db, a)} for a in accounts],
    }


# ---------- orcamentos ----------
@app.get("/budgets")
def list_budgets(month: str = Query(default_factory=lambda: date.today().strftime("%Y-%m")),
                 user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    start, end = month_range(month)
    budgets = db.scalars(select(Budget).where(Budget.user_id == user.id)).all()
    result = []
    for budget in budgets:
        category = db.get(Category, budget.category_id)
        spent = db.scalar(
            select(func.sum(Transaction.amount_cents)).where(
                Transaction.user_id == user.id, Transaction.kind == "saida",
                Transaction.category_id == budget.category_id,
                Transaction.date >= start, Transaction.date < end)) or 0
        result.append({
            "id": budget.id, "category_id": budget.category_id,
            "category": category.name if category else "?",
            "monthly_limit_cents": budget.monthly_limit_cents,
            "spent_cents": spent,
            "percent": round(spent / budget.monthly_limit_cents * 100, 1)
                       if budget.monthly_limit_cents else None,
        })
    return result


@app.post("/budgets")
def upsert_budget(data: BudgetIn, user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    own_category(db, user, data.category_id)
    budget = db.scalar(select(Budget).where(Budget.user_id == user.id,
                                            Budget.category_id == data.category_id))
    if budget is None:
        budget = Budget(user_id=user.id, category_id=data.category_id)
        db.add(budget)
    budget.monthly_limit_cents = data.monthly_limit_cents
    db.commit()
    db.refresh(budget)
    return {"id": budget.id, "category_id": budget.category_id,
            "monthly_limit_cents": budget.monthly_limit_cents}


# ---------- objetivos ----------
def _add_months(d: date, months: int) -> date:
    total = (d.year * 12 + (d.month - 1)) + months
    year, month = divmod(total, 12)
    month += 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def monthly_pace(db: DBSession, user: User, today: date | None = None) -> dict:
    """Ritmo mensal real: media de (entradas - saidas) dos meses com
    lancamentos nos ultimos 6 meses, incluindo o mes atual."""
    today = today or date.today()
    window_start = _add_months(date(today.year, today.month, 1), -5)
    rows = db.execute(
        select(Transaction.date, Transaction.kind,
               func.sum(Transaction.amount_cents))
        .where(Transaction.user_id == user.id,
               Transaction.kind.in_(["entrada", "saida"]),
               Transaction.date >= window_start,
               Transaction.date <= today)
        .group_by(Transaction.date, Transaction.kind)
    ).all()
    per_month: dict[tuple[int, int], dict[str, int]] = {}
    for tx_date, kind, amount in rows:
        bucket = per_month.setdefault((tx_date.year, tx_date.month),
                                      {"entrada": 0, "saida": 0})
        bucket[kind] += amount or 0
    months = len(per_month)
    if not months:
        return {"months_sampled": 0, "avg_income_cents": None,
                "avg_expense_cents": None, "monthly_net_cents": None}
    avg_income = round(sum(m["entrada"] for m in per_month.values()) / months)
    avg_expense = round(sum(m["saida"] for m in per_month.values()) / months)
    return {"months_sampled": months, "avg_income_cents": avg_income,
            "avg_expense_cents": avg_expense,
            "monthly_net_cents": avg_income - avg_expense}


def goal_out(goal: Goal, pace: dict | None = None, today: date | None = None):
    today = today or date.today()
    pace = pace or {"months_sampled": 0, "avg_income_cents": None,
                    "avg_expense_cents": None, "monthly_net_cents": None}
    # Guardado efetivo: o da meta mais a parte do guardado em conta
    # (distribuida entre as metas em goals_pace, sem duplicar).
    account_saved = (pace.get("account_saved_cents") or {}).get(goal.id, 0)
    saved = goal.saved_cents + account_saved
    remaining = max(goal.target_cents - saved, 0)
    monthly_needed = None
    months_left = None
    if goal.deadline and remaining:
        months_left = max((goal.deadline.year - today.year) * 12
                          + goal.deadline.month - today.month, 1)
        monthly_needed = math.ceil(remaining / months_left)

    net = pace["monthly_net_cents"]
    # Meses de economia ate 31/12, contando o mes atual.
    months_to_year_end = 12 - today.month + 1
    projected_year_end = None
    estimated_date = None
    months_to_goal = None
    if remaining == 0:
        estimated_date = today
        months_to_goal = 0
        projected_year_end = saved
    elif net is not None:
        projected_year_end = max(saved + net * months_to_year_end, 0)
        if net > 0:
            months_to_goal = math.ceil(remaining / net)
            estimated_date = _add_months(today, months_to_goal)

    return {
        "id": goal.id, "name": goal.name, "target_cents": goal.target_cents,
        "saved_cents": saved, "goal_saved_cents": goal.saved_cents,
        "account_saved_cents": account_saved,
        "remaining_cents": remaining,
        "deadline": goal.deadline.isoformat() if goal.deadline else None,
        "currency": goal.currency,
        "progress_percent": min(round(saved / goal.target_cents * 100, 1), 100.0)
                            if goal.target_cents else 0,
        "months_left": months_left,
        "monthly_needed_cents": monthly_needed,
        # Ritmo real pelos gastos/entradas cadastrados
        "pace_months_sampled": pace["months_sampled"],
        "avg_income_cents": pace["avg_income_cents"],
        "avg_expense_cents": pace["avg_expense_cents"],
        "monthly_net_cents": net,
        # Projecoes pedidas: fim do ano e quando consegue comprar
        "months_to_year_end": months_to_year_end,
        "projected_saved_year_end_cents": projected_year_end,
        "months_to_goal_at_pace": months_to_goal,
        "estimated_purchase_date": estimated_date.isoformat() if estimated_date else None,
        "on_track_for_deadline": (
            bool(estimated_date and goal.deadline and estimated_date <= goal.deadline)
            if goal.deadline else None),
    }


def goals_pace(db: DBSession, user: User) -> dict:
    """Ritmo das metas: se a area simples esta em uso (salario manual
    ou despesas fixas cadastradas), a sobra dela manda e as metas se
    reprogramam sozinhas; senao vale a media dos lancamentos."""
    settings = db.scalar(select(SimpleSettings).where(
        SimpleSettings.user_id == user.id))
    has_fixed = db.scalar(select(FixedExpense.id).where(
        FixedExpense.user_id == user.id)) is not None
    saved_balance = settings.saved_balance_cents if settings is not None else 0
    goals = db.scalars(select(Goal).where(Goal.user_id == user.id)
                       .order_by(Goal.id)).all()
    shares = _account_shares(goals, saved_balance)
    if has_fixed or saved_balance > 0 or (settings is not None
                     and settings.net_salary_cents is not None):
        plan = simple_plan(db, user)
        return {"months_sampled": 0,
                "avg_income_cents": plan["net_salary_cents"],
                "avg_expense_cents": plan["fixed_total_cents"],
                "monthly_net_cents": plan["leftover_cents"],
                "account_saved_cents": shares}
    pace = monthly_pace(db, user)
    pace["account_saved_cents"] = shares
    return pace


@app.get("/goals")
def list_goals(user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    pace = goals_pace(db, user)
    goals = db.scalars(select(Goal).where(Goal.user_id == user.id)).all()
    return [goal_out(g, pace) for g in goals]


@app.post("/goals")
def create_goal(data: GoalIn, user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    goal = Goal(user_id=user.id, **data.model_dump())
    db.add(goal)
    db.commit()
    db.refresh(goal)
    return goal_out(goal, goals_pace(db, user))


@app.patch("/goals/{goal_id}")
def update_goal(goal_id: int, data: GoalIn, user: User = Depends(current_user),
                db: DBSession = Depends(get_db)):
    goal = db.get(Goal, goal_id)
    if goal is None or goal.user_id != user.id:
        raise HTTPException(404, "Objetivo não encontrado")
    for field, value in data.model_dump().items():
        setattr(goal, field, value)
    db.commit()
    db.refresh(goal)
    return goal_out(goal, goals_pace(db, user))


@app.delete("/goals/{goal_id}")
def delete_goal(goal_id: int, user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    goal = db.get(Goal, goal_id)
    if goal is None or goal.user_id != user.id:
        raise HTTPException(404, "Objetivo não encontrado")
    db.delete(goal)
    db.commit()
    return {"ok": True}


# ---------- importacao de PDF ----------
def category_for(db, user, description: str, kind: str) -> Category | None:
    desc = normalize(description)
    rules = db.scalars(select(CategoryRule).where(CategoryRule.user_id == user.id)).all()
    for rule in rules:
        if rule.pattern and rule.pattern in desc:
            category = db.get(Category, rule.category_id)
            if category is not None:
                return category
    name = suggest_category_name(description, kind)
    return db.scalar(select(Category).where(Category.user_id == user.id,
                                            Category.name == name, Category.kind == kind))


@app.post("/import/pdf")
async def import_pdf_preview(file: UploadFile = File(...),
                             user: User = Depends(current_user),
                             db: DBSession = Depends(get_db)):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(422, "Envie um arquivo PDF do extrato")
    content = await file.read()
    try:
        items = parse_pdf(content)  # PDF processado em memoria e descartado
    except Exception:
        raise HTTPException(422, "Não consegui ler este PDF. Ele pode ser imagem escaneada.")
    existing = set(db.scalars(select(Transaction.dedupe_hash).where(
        Transaction.user_id == user.id, Transaction.dedupe_hash.is_not(None))).all())
    preview = []
    for item in items:
        category = category_for(db, user, item["description"], item["kind"])
        preview.append({
            "date": item["date"].isoformat(),
            "description": item["description"],
            "kind": item["kind"],
            "amount_cents": item["amount_cents"],
            "category_id": category.id if category else None,
            "category_name": category.name if category else None,
            "duplicate": item["dedupe_hash"] in existing,
        })
    return {"count": len(preview), "items": preview}


@app.post("/import/confirm")
def import_confirm(data: ImportConfirmIn, user: User = Depends(current_user),
                   db: DBSession = Depends(get_db)):
    own_account(db, user, data.account_id)
    existing = set(db.scalars(select(Transaction.dedupe_hash).where(
        Transaction.user_id == user.id, Transaction.dedupe_hash.is_not(None))).all())
    created = skipped = 0
    for item in data.items:
        if item.ignore or item.kind not in ("entrada", "saida"):
            skipped += 1
            continue
        signed = item.amount_cents if item.kind == "entrada" else -item.amount_cents
        digest = dedupe_hash(item.date, signed, item.description)
        if digest in existing:
            skipped += 1
            continue
        own_category(db, user, item.category_id)
        db.add(Transaction(
            user_id=user.id, account_id=data.account_id, category_id=item.category_id,
            kind=item.kind, amount_cents=item.amount_cents, date=item.date,
            description=item.description, source="importacao", dedupe_hash=digest))
        existing.add(digest)
        created += 1
        # Aprende a correcao: descricao -> categoria escolhida na revisao
        if item.category_id:
            pattern = learned_pattern(item.description)
            if pattern:
                rule = db.scalar(select(CategoryRule).where(
                    CategoryRule.user_id == user.id, CategoryRule.pattern == pattern))
                if rule is None:
                    db.add(CategoryRule(user_id=user.id, pattern=pattern,
                                        category_id=item.category_id))
                else:
                    rule.category_id = item.category_id
    db.commit()
    return {"created": created, "skipped": skipped}


# ---------- holerite ----------
def payslip_out(p: Payslip):
    try:
        deductions = json.loads(p.deductions_json or "[]")
    except ValueError:
        deductions = []
    try:
        earnings = json.loads(getattr(p, "earnings_json", None) or "[]")
    except ValueError:
        earnings = []
    return {
        "id": p.id, "month": p.month, "currency": p.currency,
        "gross_cents": p.gross_cents,
        "total_deductions_cents": p.total_deductions_cents,
        "net_cents": p.net_cents,
        "deductions": deductions,
        "earnings": earnings,
        "taxes_cents": sum(d.get("amount_cents", 0) for d in deductions
                           if d.get("kind") in ("imposto", "previdencia", "saude")),
        "account_id": p.account_id,
        "transaction_id": p.transaction_id,
        "difference_cents": p.gross_cents - p.total_deductions_cents - p.net_cents,
    }


@app.post("/payslips/preview")
async def payslip_preview(file: UploadFile = File(...),
                          user: User = Depends(current_user),
                          db: DBSession = Depends(get_db)):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(422, "Envie o PDF do holerite")
    content = await file.read()
    try:
        parsed = parse_payslip_pdf(content)  # em memoria, descartado
    except Exception:
        raise HTTPException(422, "Não consegui ler este PDF. Ele pode ser "
                                 "imagem escaneada ou protegido por senha.")
    existing = db.scalar(select(Payslip).where(
        Payslip.user_id == user.id, Payslip.month == parsed["month"]))
    parsed["already_saved"] = existing is not None
    return parsed


@app.get("/payslips")
def list_payslips(user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    rows = db.scalars(select(Payslip).where(Payslip.user_id == user.id)
                      .order_by(Payslip.month.desc())).all()
    return [payslip_out(p) for p in rows]


def _payslip_pay_date(month: str) -> date:
    start, end = month_range(month)
    last_day = date(end.year, end.month, 1).fromordinal(end.toordinal() - 1)
    today = date.today()
    if start <= today <= last_day:
        return today
    return last_day if last_day < today else start


@app.post("/payslips")
def save_payslip(data: PayslipIn, user: User = Depends(current_user),
                 db: DBSession = Depends(get_db)):
    """Salva o holerite revisado e lanca o salario liquido no mes.

    Reimportar o mesmo mes atualiza o registro e o lancamento, sem
    duplicar. Se ja existe entrada de salario no mes (ex.: veio do
    extrato), reaproveita esse lancamento em vez de criar outro."""
    start, end = month_range(data.month)  # valida AAAA-MM
    if data.currency not in ("PLN", "BRL", "EUR", "USD"):
        raise HTTPException(422, "Moeda deve ser PLN, BRL, EUR ou USD")
    account = None
    if data.account_id:
        account = own_account(db, user, data.account_id)
    else:
        account = db.scalar(select(Account).where(
            Account.user_id == user.id).order_by(Account.id))
    if account is None:
        raise HTTPException(422, "Crie uma conta antes de salvar o holerite")

    deductions = [d.model_dump() for d in data.deductions
                  if d.amount_cents > 0 and d.label.strip()]
    detailed_sum = sum(d["amount_cents"] for d in deductions)
    total_deductions = max(data.gross_cents - data.net_cents, 0) \
        if data.gross_cents else detailed_sum
    if total_deductions - detailed_sum > 1:
        deductions.append({"label": "Outros descontos", "kind": "outros",
                           "amount_cents": total_deductions - detailed_sum})

    payslip = db.scalar(select(Payslip).where(
        Payslip.user_id == user.id, Payslip.month == data.month))
    created = payslip is None
    if created:
        payslip = Payslip(user_id=user.id, month=data.month)
        db.add(payslip)
    payslip.currency = data.currency
    payslip.gross_cents = data.gross_cents
    payslip.total_deductions_cents = total_deductions
    payslip.net_cents = data.net_cents
    payslip.deductions_json = json.dumps(deductions, ensure_ascii=False)
    payslip.earnings_json = json.dumps(
        [e.model_dump() for e in data.earnings
         if e.amount_cents > 0 and e.label.strip()], ensure_ascii=False)
    payslip.account_id = account.id
    db.flush()

    category = db.scalar(select(Category).where(
        Category.user_id == user.id, Category.name == "Salário",
        Category.kind == "entrada"))
    if category is None:
        category = Category(user_id=user.id, name="Salário", kind="entrada")
        db.add(category)
        db.flush()

    tx = db.get(Transaction, payslip.transaction_id) \
        if payslip.transaction_id else None
    if tx is not None and tx.user_id != user.id:
        tx = None
    reused = False
    if tx is None:
        # Entrada de salario ja existente no mes: reaproveita.
        candidates = db.scalars(select(Transaction).where(
            Transaction.user_id == user.id, Transaction.kind == "entrada",
            Transaction.date >= start, Transaction.date < end)).all()
        for cand in candidates:
            desc = normalize(cand.description or "")
            if cand.category_id == category.id or any(
                    w in desc for w in ("salario", "wynagrodzenie",
                                        "pensja", "payroll")):
                tx = cand
                reused = True
                break
    if tx is None:
        tx = Transaction(user_id=user.id, account_id=account.id,
                         category_id=category.id, kind="entrada",
                         amount_cents=data.net_cents,
                         date=_payslip_pay_date(data.month),
                         description=f"Salário líquido {data.month}",
                         source="holerite")
        db.add(tx)
    else:
        tx.account_id = account.id
        tx.category_id = category.id
        tx.kind = "entrada"
        tx.amount_cents = data.net_cents
        if not (start <= tx.date < end):
            tx.date = _payslip_pay_date(data.month)
        tx.description = f"Salário líquido {data.month}"
        tx.source = "holerite"
    tx.dedupe_hash = hashlib.sha256(
        f"holerite|{user.id}|{data.month}".encode()).hexdigest()
    db.flush()
    payslip.transaction_id = tx.id
    db.commit()
    db.refresh(payslip)
    result = payslip_out(payslip)
    result["created"] = created
    result["transaction_reused"] = reused
    return result


@app.delete("/payslips/{payslip_id}")
def delete_payslip(payslip_id: int, user: User = Depends(current_user),
                   db: DBSession = Depends(get_db)):
    payslip = db.get(Payslip, payslip_id)
    if payslip is None or payslip.user_id != user.id:
        raise HTTPException(404, "Holerite não encontrado")
    tx = db.get(Transaction, payslip.transaction_id) \
        if payslip.transaction_id else None
    db.delete(payslip)
    if tx is not None and tx.user_id == user.id and tx.source == "holerite":
        db.delete(tx)
    db.commit()
    return {"ok": True}


# ---------- exportacao ----------
@app.get("/export/csv", response_class=PlainTextResponse)
def export_csv(user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    rows = db.execute(
        select(Transaction, Category.name, Account.name)
        .join(Category, Transaction.category_id == Category.id, isouter=True)
        .join(Account, Transaction.account_id == Account.id)
        .where(Transaction.user_id == user.id)
        .order_by(Transaction.date)
    ).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["data", "tipo", "descricao", "categoria", "conta", "valor"])
    for tx, category_name, account_name in rows:
        signed = tx.amount_cents if tx.kind == "entrada" else -tx.amount_cents
        writer.writerow([tx.date.isoformat(), tx.kind, tx.description,
                         category_name or "", account_name, f"{signed / 100:.2f}"])
    return PlainTextResponse(buffer.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=bolso-claro.csv"})


# ---------- frontend compilado (producao: mesmo servico/dominio) ----------
_frontend_dist = Path(os.environ.get(
    "FRONTEND_DIST",
    Path(__file__).resolve().parents[2] / "frontend" / "dist"))
def _report_data(db: DBSession, user: User, month: str):
    """Agrupamentos do periodo, so do usuario logado: por categoria e por dia."""
    start, end = month_range(month)
    base = (Transaction.user_id == user.id,
            Transaction.date >= start, Transaction.date < end)
    totals = {kind: amount or 0 for kind, amount in db.execute(
        select(Transaction.kind, func.sum(Transaction.amount_cents))
        .where(*base, Transaction.kind.in_(["entrada", "saida"]))
        .group_by(Transaction.kind)).all()}
    summary = {"income_cents": totals.get("entrada", 0),
               "expense_cents": totals.get("saida", 0)}
    summary["result_cents"] = summary["income_cents"] - summary["expense_cents"]

    by_category = [{"category": name or "Sem categoria", "amount_cents": amount}
                   for name, amount in db.execute(
                       select(Category.name, func.sum(Transaction.amount_cents))
                       .join(Category, Transaction.category_id == Category.id,
                             isouter=True)
                       .where(*base, Transaction.kind == "saida")
                       .group_by(Category.name)
                       .order_by(func.sum(Transaction.amount_cents).desc())).all()]

    daily_map: dict[str, dict] = {}
    for tx_date, kind, amount in db.execute(
            select(Transaction.date, Transaction.kind,
                   func.sum(Transaction.amount_cents))
            .where(*base, Transaction.kind.in_(["entrada", "saida"]))
            .group_by(Transaction.date, Transaction.kind)
            .order_by(Transaction.date)).all():
        day = daily_map.setdefault(tx_date.isoformat(),
                                   {"date": tx_date.isoformat(),
                                    "income_cents": 0, "expense_cents": 0})
        day["income_cents" if kind == "entrada" else "expense_cents"] += amount or 0
    daily = [daily_map[d] for d in sorted(daily_map)]

    transactions = []
    for tx, category_name, account_name in db.execute(
            select(Transaction, Category.name, Account.name)
            .join(Category, Transaction.category_id == Category.id, isouter=True)
            .join(Account, Transaction.account_id == Account.id)
            .where(*base).order_by(Transaction.date, Transaction.id)).all():
        signed = tx.amount_cents if tx.kind == "entrada" else -tx.amount_cents
        transactions.append({"date": tx.date.isoformat(), "kind": tx.kind,
                             "description": tx.description,
                             "category": category_name, "account": account_name,
                             "signed_cents": signed})
    return summary, by_category, daily, transactions


@app.get("/export/xlsx")
def export_xlsx(month: str = Query(default_factory=lambda: date.today().strftime("%Y-%m")),
                user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    content = build_xlsx(month, *_report_data(db, user, month))
    return Response(content, media_type=(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        headers={"Content-Disposition":
                 f"attachment; filename=bolso-claro-{month}.xlsx"})


@app.get("/export/pdf")
def export_pdf(month: str = Query(default_factory=lambda: date.today().strftime("%Y-%m")),
               user: User = Depends(current_user), db: DBSession = Depends(get_db)):
    content = build_pdf(month, *_report_data(db, user, month))
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition":
                             f"attachment; filename=bolso-claro-{month}.pdf"})


# Frontend compilado precisa ser o ultimo mount (depois de todas as rotas).
if _frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=str(_frontend_dist), html=True),
              name="frontend")
