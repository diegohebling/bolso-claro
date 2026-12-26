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
- Holerite: upload do PDF separa bruto, impostos/descontos detalhados
  (ZUS, PIT, saúde, INSS, IRRF etc.) e líquido, com revisão editável
  antes de salvar. Um registro por mês; reimportar atualiza sem
  duplicar, e o salário líquido entra automaticamente nas contas do
  mês (dashboard e projeções trabalham com o líquido).
- Orçamentos mensais por categoria com alerta visual em 80% e 100%.
- Objetivos (carro, computador etc.) com progresso, quanto economizar por
  mês para o prazo, projeção de quanto terá guardado até o fim do ano e
  data estimada de compra no ritmo atual, calculados das entradas e gastos
  mensais cadastrados (média dos meses com lançamentos, últimos 6).
- Login/cadastro com sessão persistente no aparelho, logout que invalida a
  sessão no servidor e isolamento completo: cada usuário só vê as próprias
  contas, lançamentos, orçamentos, objetivos e importações.
- Exportação CSV de todos os lançamentos.
- Area simples "Meu mes" no painel: salario liquido (do holerite
  mais recente ou informado manualmente), despesas fixas cadastradas
  pelo usuario, sobra automatica, guardado em conta informado
  manualmente e metas reprogramadas com base na sobra (dividida entre
  as metas ativas). O painel nao foca mais em despesas por categoria.

## Próximos passos

1. Parser específico do banco principal do Diego (PKO) com extrato real de
   exemplo, e importação CSV/OFX.
2. Recorrências (aluguel, salário, assinaturas) e parcelamentos.
3. Cartão de crédito com fatura, fechamento e vencimento.
4. Relatórios: fixas x variáveis, 50/30/20, comparativo de 12 meses.
5. PWA instalável.
6. Se validar no uso pessoal: abrir para outros usuários com plano Premium.


## Publicação gratuita (bolsoclaro.top)

Custo zero, sem cartão e sem IA paga:

1. **Neon Free** (Postgres persistente): criar projeto e copiar a
   `DATABASE_URL`. O backend normaliza `postgres://`/`postgresql://` para
   `postgresql+psycopg://` e cria as tabelas na subida (migração inicial).
2. **Render Free** (serviço web): conectar o repo privado
   `diegohebling/bolso-claro`; o `render.yaml` já define build
   (frontend React compilado + dependências Python), start com uvicorn na
   porta `$PORT` e health check `/api/health`. Definir `DATABASE_URL` nas
   variáveis de ambiente. O mesmo serviço serve o painel compilado e a API
   em `/api`, no mesmo domínio. Plano free dorme após ~15 min sem acesso;
   a primeira visita pode levar cerca de 1 minuto para acordar.
3. **Domínio**: adicionar `bolsoclaro.top` como custom domain no Render e
   apontar o DNS (zona gratuita na Cloudflare com nameservers trocados na
   Dynadot, ou registros indicados pelo Render direto na Dynadot). HTTPS é
   emitido pelo Render/Cloudflare.

Layout: painel financeiro com barra lateral escura azul-petróleo e acento
âmbar, identidade própria, diferente do Polonês Prático.

## Entrar com Google (Gmail) — um toque, sem formulário

Experiência para o Diego: abrir o site, tocar em **Continuar com Google**,
escolher a conta Gmail e cair direto no painel. Sem digitar senha e sem
formulário extra. Se já existe conta com esse email, entra nela e vincula;
se não existe, a conta é criada já vinculada. Email/senha continua como
alternativa para quem já tinha senha.

### Por que este é o caminho mais simples (e gratuito)

O Google exige que cada site tenha o seu próprio "Client ID" para liberar
o botão de login no domínio dele. Não existe botão do Google funcionando
sem esse cadastro único. Comparando as alternativas gratuitas:

- **Google Identity Services (escolhido)**: um cadastro único de ~5 minutos
  no Google Cloud, depois é um toque para sempre. Sem custo, sem serviço
  novo, sem sair do site.
- **Firebase Auth / Supabase Auth**: também pedem criar projeto e colar
  chaves, e ainda assim o login com Google dentro deles pede o mesmo
  Client ID do Google Cloud. Mais passos, mesmo resultado.
- **Link mágico por email**: precisa de serviço de envio de email
  configurado e o Diego teria que abrir o Gmail e clicar no link toda
  vez. Mais atrito que um toque.

### Passo único que falta (Google Cloud do Diego, ~5 min, grátis)

1. Abrir https://console.cloud.google.com e entrar com o Gmail dele.
2. Criar um projeto chamado **Bolso Claro** (ou usar um existente).
3. Menu **APIs e serviços → Tela de permissão OAuth**: tipo **Externo**,
   nome do app **Bolso Claro**, email de suporte o Gmail dele, salvar.
   Em **Usuários de teste**, adicionar o Gmail dele (assim funciona já,
   sem esperar revisão do Google). Depois, quando quiser abrir para
   outras pessoas, publicar o app na mesma tela.
4. Menu **APIs e serviços → Credenciais → Criar credenciais →
   ID do cliente OAuth → Aplicativo da Web**, nome **Bolso Claro**.
5. Em **Origens JavaScript autorizadas**, adicionar exatamente:
   - `https://bolsoclaro.top`
   - `https://www.bolsoclaro.top`
   - `https://bolso-claro.onrender.com`
   - `http://localhost:5173` (só para teste local)
   Não precisa preencher URI de redirecionamento.
6. Copiar o **Client ID** gerado (termina em `.apps.googleusercontent.com`).
   Não é senha; o segredo do cliente não é usado neste fluxo.
7. No Render, serviço `bolso-claro` → **Environment** → adicionar
   `GOOGLE_CLIENT_ID` com esse valor e salvar (redeploy automático).
8. Abrir o site: o botão **Continuar com Google** aparece na tela de
   login. Um toque, escolhe o Gmail, cai no painel.

Enquanto o `GOOGLE_CLIENT_ID` não estiver definido, o site mostra o
aviso de ativação e o login por email/senha segue funcionando normalmente.
