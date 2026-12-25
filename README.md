# Bolso Claro

Administração de despesas pessoais para brasileiros na Europa: entradas e saídas,
importação de extrato bancário em PDF com categorização automática por regras
(sem IA paga), orçamentos por categoria, objetivos (carro, casa, reserva) com
aporte mensal necessário, gráficos e exportação CSV.

Ferramenta de organização financeira. Não é banco nem aconselhamento financeiro.

## Arquitetura

```
bolso-claro/
├── backend/            API Python com FastAPI
│   ├── app/
│   │   ├── main.py     rotas: auth, contas, categorias, lançamentos,
│   │   │               dashboard, orçamentos, objetivos, importação, CSV
│   │   ├── models.py   SQLAlchemy (SQLite local, PostgreSQL via DATABASE_URL)
│   │   ├── parser.py   extração de transações do PDF (pypdf, em memória)
│   │   ├── categorize.py  regras de categoria PT/PL/EN + aprendizado
│   │   └── security.py senha com PBKDF2, sessão por token com hash
│   └── tests/          pytest
└── frontend/           React + TypeScript + Vite (painel responsivo)
    └── src/            App.tsx (telas), api.ts, styles.css
```

Decisões:
- **Sem gastos e sem IA paga**: categorização por regras e aprendizado das
  correções do usuário. O PDF é processado em memória e descartado; só as
  transações ficam guardadas.
- **Dinheiro em centavos** (inteiro), sem erro de ponto flutuante.
- **Banco**: SQLite para rodar local agora; em produção, PostgreSQL definindo
  `DATABASE_URL=postgresql+psycopg://usuario:senha@host/banco` e instalando
  `psycopg[binary]`.
- **Dados isolados por usuário**; toda rota exige token de sessão.

## Como rodar localmente

Backend (porta 8000):

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload
```

Frontend (porta 5173, com proxy /api para o backend):

```bash
cd frontend
npm install
npm run dev
```

Abra http://localhost:5173, crie a conta e comece: lance manualmente ou
importe o PDF do extrato em **Importar PDF**, revise as categorias e confirme.

Testes do backend:

```bash
cd backend
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests/ -q
```

## O que já funciona (v0.1)

- Cadastro/login com senha em hash PBKDF2 e categorias padrão em português.
- Contas (banco, Wise, dinheiro, cartão), lançamentos de entrada, saída e
  transferência entre contas, busca por mês.
- Dashboard: entradas, saídas, resultado, projeção do mês, média diária,
  taxa de poupança, gastos por categoria e por dia, saldo por conta.
- Importação de PDF com parser genérico (formatos PL/BR), detecção de
  duplicados, tela de revisão e regras que aprendem das correções.
- Orçamentos mensais por categoria com alerta visual em 80% e 100%.
- Objetivos com progresso, valor faltante e aporte mensal necessário.
- Exportação CSV de todos os lançamentos.

## Próximos passos

1. Parser específico do banco principal do Diego (PKO) com extrato real de
   exemplo, e importação CSV/OFX.
2. Recorrências (aluguel, salário, assinaturas) e parcelamentos.
3. Cartão de crédito com fatura, fechamento e vencimento.
4. Relatórios: fixas x variáveis, 50/30/20, comparativo de 12 meses.
5. PWA instalável e, depois, hospedagem gratuita/barata + domínio no Dynadot
   (compra só com aprovação de nome e preço).
6. Se validar no uso pessoal: abrir para outros usuários com plano Premium.
