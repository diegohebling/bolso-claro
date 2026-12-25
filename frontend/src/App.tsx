import { useEffect, useRef, useState } from "react";
import {
  api, clearToken, download, fmt, getToken, setToken, toCents,
  type Account, type Budget, type Category, type Dashboard,
  type Goal, type ImportItem, type Transaction,
} from "./api";

type Page = "dashboard" | "lancamentos" | "importar" | "orcamentos" | "objetivos";

const thisMonth = () => new Date().toISOString().slice(0, 7);
const today = () => new Date().toISOString().slice(0, 10);

export default function App() {
  const [logged, setLogged] = useState(!!getToken());
  const [email, setEmail] = useState("");
  useEffect(() => {
    if (!getToken()) return;
    api<{ email: string }>("/me")
      .then((me) => { setEmail(me.email); setLogged(true); })
      .catch(() => { clearToken(); setLogged(false); });
  }, [logged]);
  const [page, setPage] = useState<Page>("dashboard");
  const [month, setMonth] = useState(thisMonth());

  if (!logged) return <Login onDone={() => setLogged(true)} />;

  return (
    <div className="layout">
      <header>
        <h1>Bolso Claro</h1>
        <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        {email && <span className="who">{email}</span>}
        <button className="ghost" onClick={async () => {
          try { await api("/auth/logout", { method: "POST" }); } catch { /* sessao ja invalida */ }
          clearToken(); setEmail(""); setLogged(false);
        }}>
          Sair
        </button>
      </header>
      <nav>
        {([["dashboard", "Painel"], ["lancamentos", "Lançamentos"], ["importar", "Importar PDF"],
           ["orcamentos", "Orçamentos"], ["objetivos", "Objetivos"]] as [Page, string][]).map(
          ([p, label]) => (
            <button key={p} className={page === p ? "active" : ""} onClick={() => setPage(p)}>
              {label}
            </button>
          ))}
      </nav>
      <main>
        {page === "dashboard" && <DashboardPage month={month} />}
        {page === "lancamentos" && <TransactionsPage month={month} />}
        {page === "importar" && <ImportPage />}
        {page === "orcamentos" && <BudgetsPage month={month} />}
        {page === "objetivos" && <GoalsPage />}
      </main>
      <footer>Ferramenta de organização financeira. Não é banco nem aconselhamento financeiro.</footer>
    </div>
  );
}

declare global {
  interface Window {
    google?: {
      accounts: {
        id: {
          initialize: (opts: {
            client_id: string;
            callback: (resp: { credential: string }) => void;
            error_callback?: (err: { type?: string }) => void;
            auto_select?: boolean;
            cancel_on_tap_outside?: boolean;
          }) => void;
          renderButton: (el: HTMLElement, opts: Record<string, unknown>) => void;
        };
      };
    };
  }
}

function Login({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [register, setRegister] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("Acordando o servidor… pode levar até 1 minuto na primeira vez.");
  const [busy, setBusy] = useState(false);
  const [googleEnabled, setGoogleEnabled] = useState<boolean | null>(null);
  const googleBtn = useRef<HTMLDivElement>(null);

  // Entrar com Google (Gmail): o botao oficial devolve um ID token;
  // o backend verifica e vincula a conta pelo email verificado.
  useEffect(() => {
    let cancelled = false;
    api<{ google_enabled: boolean; google_client_id: string | null }>("/auth/config")
      .then((cfg) => {
        if (cancelled) return;
        setStatus("");
        setGoogleEnabled(cfg.google_enabled);
        if (!cfg.google_enabled || !cfg.google_client_id) return;
        const start = () => {
          if (cancelled || !window.google || !googleBtn.current) return;
          window.google.accounts.id.initialize({
            client_id: cfg.google_client_id as string,
            auto_select: false,
            cancel_on_tap_outside: true,
            error_callback: () => setError(
              "O login do Google não abriu neste navegador. " +
              "Use email e senha abaixo, ou abra o site no Safari/Chrome."),
            callback: async (resp) => {
              setError("");
              setStatus("Entrando com o Google…");
              try {
                const data = await api<{ token: string }>("/auth/google", {
                  method: "POST",
                  body: JSON.stringify({ credential: resp.credential }),
                });
                setToken(data.token);
                onDone();
              } catch (err) {
                setStatus("");
                setError(err instanceof Error ? err.message : "Erro no login com Google");
              }
            },
          });
          googleBtn.current.innerHTML = "";
          window.google.accounts.id.renderButton(googleBtn.current, {
            type: "standard", theme: "filled_blue", size: "large",
            text: "continue_with", shape: "rectangular", locale: "pt-BR",
            width: Math.min(320, window.innerWidth - 96),
          });
        };
        if (window.google) { start(); return; }
        const script = document.createElement("script");
        script.src = "https://accounts.google.com/gsi/client";
        script.async = true;
        script.onload = start;
        script.onerror = () => setError("Não consegui carregar o login do Google");
        document.head.appendChild(script);
      })
      .catch(() => {
        if (cancelled) return;
        setGoogleEnabled(false);
        setStatus("");
        setError("Servidor demorou para responder. Aguarde um pouco e recarregue a página, " +
                 "ou tente entrar com email e senha abaixo.");
      });
    return () => { cancelled = true; };
  }, [onDone]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    const cleanEmail = email.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
      setError("Digite um email válido, por exemplo nome@gmail.com.");
      return;
    }
    if (password.length < 8) {
      setError("A senha precisa ter pelo menos 8 caracteres.");
      return;
    }
    setBusy(true);
    setStatus(register ? "Criando sua conta…" : "Entrando…");
    try {
      const data = await api<{ token: string }>(register ? "/auth/register" : "/auth/login", {
        method: "POST", body: JSON.stringify({ email: cleanEmail, password }),
      });
      setToken(data.token);
      setStatus("Conta pronta. Abrindo seu painel…");
      onDone();
    } catch (err) {
      setStatus("");
      setError(err instanceof Error ? err.message : "Erro inesperado. Tente de novo.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login">
      <h1>Bolso Claro</h1>
      <p>Suas entradas, saídas e objetivos, claros em um painel só.</p>
      <div className="google-login">
        <div ref={googleBtn} />
        {googleEnabled === false && (
          <p className="google-soon">Entrar com Google (Gmail) em ativação.
            Por enquanto, entre com email e senha abaixo.</p>
        )}
      </div>
      <div className="login-divider"><span>ou com email e senha</span></div>
      {status && <p className="login-status" role="status">{status}</p>}
      {error && <p className="error login-error" role="alert">{error}</p>}
      <form onSubmit={submit} noValidate>
        <input type="email" inputMode="email" autoComplete="email"
               placeholder="Email" value={email}
               onChange={(e) => setEmail(e.target.value)} />
        <input type="password" placeholder="Senha (mínimo 8 caracteres)" value={password}
               autoComplete={register ? "new-password" : "current-password"}
               onChange={(e) => setPassword(e.target.value)} />
        <button type="submit" disabled={busy}>
          {busy ? (register ? "Criando conta…" : "Entrando…")
                : (register ? "Criar conta" : "Entrar")}
        </button>
      </form>
      <button type="button" className="ghost" disabled={busy}
              onClick={() => { setRegister(!register); setError(""); setStatus(""); }}>
        {register ? "Já tenho conta" : "Criar conta nova"}
      </button>
    </div>
  );
}

function Bars({ items }: { items: { label: string; value: number }[] }) {
  const max = Math.max(...items.map((i) => i.value), 1);
  return (
    <div className="bars">
      {items.map((i) => (
        <div key={i.label} className="bar-row">
          <span className="bar-label">{i.label}</span>
          <div className="bar-track">
            <div className="bar-fill" style={{ width: `${(i.value / max) * 100}%` }} />
          </div>
          <span className="bar-value">{fmt(i.value)}</span>
        </div>
      ))}
    </div>
  );
}

function DashboardPage({ month }: { month: string }) {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<Dashboard>(`/dashboard?month=${month}`).then(setData).catch((e) => setError(e.message));
  }, [month]);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p>Carregando…</p>;
  return (
    <section>
      <p className="exports">
        <button className="ghost" onClick={() => download(`/export/xlsx?month=${month}`, `bolso-claro-${month}.xlsx`)}>Excel do mês</button>{" "}
        <button className="ghost" onClick={() => download(`/export/pdf?month=${month}`, `bolso-claro-${month}.pdf`)}>PDF do mês</button>
      </p>
      <div className="cards">
        <div className="card"><span>Entradas</span><strong className="pos">{fmt(data.income_cents)}</strong></div>
        <div className="card"><span>Saídas</span><strong className="neg">{fmt(data.expense_cents)}</strong></div>
        <div className="card"><span>Resultado</span><strong>{fmt(data.result_cents)}</strong></div>
        <div className="card"><span>Projeção de gastos</span><strong>{fmt(data.projected_expense_cents)}</strong></div>
        <div className="card"><span>Média diária</span><strong>{fmt(data.daily_average_expense_cents)}</strong></div>
        <div className="card"><span>Poupança do mês</span>
          <strong>{data.savings_rate_percent === null ? "—" : `${data.savings_rate_percent}%`}</strong></div>
      </div>
      <h2>Contas</h2>
      <div className="cards">
        {data.accounts.map((a) => (
          <div key={a.id} className="card"><span>{a.name}</span><strong>{fmt(a.balance_cents, a.currency)}</strong></div>
        ))}
      </div>
      <h2>Gastos por categoria</h2>
      {data.by_category.length
        ? <Bars items={data.by_category.map((c) => ({ label: c.category, value: c.amount_cents }))} />
        : <p>Nenhum gasto neste mês ainda. Importe o extrato ou lance manualmente.</p>}
      <h2>Gastos por dia</h2>
      {data.daily_expense.length
        ? <Bars items={data.daily_expense.map((d) => ({ label: d.date.slice(8), value: d.amount_cents }))} />
        : <p>Sem dados.</p>}
    </section>
  );
}

function useAccountsCategories() {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  useEffect(() => {
    api<Account[]>("/accounts").then(setAccounts).catch(() => {});
    api<Category[]>("/categories").then(setCategories).catch(() => {});
  }, []);
  return { accounts, categories };
}

function TransactionsPage({ month }: { month: string }) {
  const { accounts, categories } = useAccountsCategories();
  const [items, setItems] = useState<Transaction[]>([]);
  const [form, setForm] = useState({ kind: "saida", amount: "", date: today(),
                                     description: "", account_id: 0, category_id: 0, to_account_id: 0 });
  const [error, setError] = useState("");

  const load = () => api<Transaction[]>(`/transactions?month=${month}`).then(setItems).catch(() => {});
  useEffect(() => { load(); }, [month]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    try {
      await api("/transactions", { method: "POST", body: JSON.stringify({
        account_id: form.account_id || accounts[0]?.id,
        to_account_id: form.kind === "transferencia" ? form.to_account_id || null : null,
        category_id: form.kind === "transferencia" ? null : form.category_id || null,
        kind: form.kind, amount_cents: toCents(form.amount),
        date: form.date, description: form.description,
      })});
      setForm({ ...form, amount: "", description: "" });
      load();
    } catch (err) { setError(err instanceof Error ? err.message : "Erro"); }
  }

  const catName = (id: number | null) => categories.find((c) => c.id === id)?.name ?? "—";

  return (
    <section>
      <h2>Novo lançamento</h2>
      <form className="row-form" onSubmit={submit}>
        <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
          <option value="saida">Saída</option>
          <option value="entrada">Entrada</option>
          <option value="transferencia">Transferência</option>
        </select>
        <input placeholder="Valor, ex.: 123,45" value={form.amount} required
               onChange={(e) => setForm({ ...form, amount: e.target.value })} />
        <input type="date" value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} />
        <input placeholder="Descrição" value={form.description}
               onChange={(e) => setForm({ ...form, description: e.target.value })} />
        <select value={form.account_id} onChange={(e) => setForm({ ...form, account_id: Number(e.target.value) })}>
          <option value={0}>Conta…</option>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        {form.kind === "transferencia" ? (
          <select value={form.to_account_id}
                  onChange={(e) => setForm({ ...form, to_account_id: Number(e.target.value) })}>
            <option value={0}>Para conta…</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        ) : (
          <select value={form.category_id}
                  onChange={(e) => setForm({ ...form, category_id: Number(e.target.value) })}>
            <option value={0}>Categoria…</option>
            {categories.filter((c) => c.kind === form.kind)
              .map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        )}
        <button type="submit">Lançar</button>
      </form>
      {error && <p className="error">{error}</p>}
      <h2>Lançamentos do mês</h2>
      <table>
        <thead><tr><th>Data</th><th>Descrição</th><th>Categoria</th><th>Valor</th><th /></tr></thead>
        <tbody>
          {items.map((t) => (
            <tr key={t.id}>
              <td>{t.date}</td><td>{t.description || "—"}</td><td>{catName(t.category_id)}</td>
              <td className={t.kind === "entrada" ? "pos" : t.kind === "saida" ? "neg" : ""}>
                {t.kind === "saida" ? "−" : t.kind === "entrada" ? "+" : ""}{fmt(t.amount_cents)}
              </td>
              <td><button className="ghost" onClick={async () => {
                await api(`/transactions/${t.id}`, { method: "DELETE" }); load();
              }}>Excluir</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="exports">
        <button className="ghost" onClick={() => download(`/export/xlsx?month=${month}`, `bolso-claro-${month}.xlsx`)}>Baixar Excel do mês</button>{" "}
        <button className="ghost" onClick={() => download(`/export/pdf?month=${month}`, `bolso-claro-${month}.pdf`)}>Baixar PDF do mês</button>{" "}
        <button className="ghost" onClick={() => download("/export/csv", "bolso-claro.csv")}>Exportar tudo em CSV</button>
      </p>
    </section>
  );
}

function ImportPage() {
  const { accounts, categories } = useAccountsCategories();
  const [items, setItems] = useState<ImportItem[]>([]);
  const [accountId, setAccountId] = useState(0);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function upload(file: File) {
    setError(""); setMessage("");
    const form = new FormData();
    form.append("file", file);
    try {
      const data = await api<{ count: number; items: ImportItem[] }>("/import/pdf",
        { method: "POST", body: form });
      setItems(data.items);
      setMessage(data.count
        ? `${data.count} transações encontradas. Revise as categorias e confirme. O PDF foi descartado.`
        : "Nenhuma transação reconhecida neste PDF. Tente o extrato em PDF do banco, não foto.");
    } catch (err) { setError(err instanceof Error ? err.message : "Erro"); }
  }

  async function confirm() {
    try {
      const data = await api<{ created: number; skipped: number }>("/import/confirm", {
        method: "POST",
        body: JSON.stringify({
          account_id: accountId || accounts[0]?.id,
          items: items.map((i) => ({ ...i, ignore: i.duplicate })),
        }),
      });
      setMessage(`${data.created} lançamentos importados, ${data.skipped} ignorados (duplicados).`);
      setItems([]);
    } catch (err) { setError(err instanceof Error ? err.message : "Erro"); }
  }

  return (
    <section>
      <h2>Importar extrato em PDF</h2>
      <p>Envie o PDF do banco. As transações são extraídas e categorizadas por regras,
         você revisa antes de salvar. O arquivo não fica guardado.</p>
      <div className="row-form">
        <select value={accountId} onChange={(e) => setAccountId(Number(e.target.value))}>
          <option value={0}>Conta do extrato…</option>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <input type="file" accept="application/pdf"
               onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
      </div>
      {message && <p className="ok">{message}</p>}
      {error && <p className="error">{error}</p>}
      {items.length > 0 && (
        <>
          <table>
            <thead><tr><th>Data</th><th>Descrição</th><th>Valor</th><th>Categoria</th><th /></tr></thead>
            <tbody>
              {items.map((item, idx) => (
                <tr key={idx} className={item.duplicate ? "dup" : ""}>
                  <td>{item.date}</td><td>{item.description}</td>
                  <td className={item.kind === "entrada" ? "pos" : "neg"}>
                    {item.kind === "saida" ? "−" : "+"}{fmt(item.amount_cents)}
                  </td>
                  <td>
                    <select value={item.category_id ?? 0} onChange={(e) => {
                      const next = [...items];
                      next[idx] = { ...item, category_id: Number(e.target.value) || null };
                      setItems(next);
                    }}>
                      <option value={0}>Sem categoria</option>
                      {categories.filter((c) => c.kind === item.kind)
                        .map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  </td>
                  <td>{item.duplicate ? "duplicado" : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <button onClick={confirm}>Confirmar importação</button>
        </>
      )}
    </section>
  );
}

function BudgetsPage({ month }: { month: string }) {
  const { categories } = useAccountsCategories();
  const [budgets, setBudgets] = useState<Budget[]>([]);
  const [categoryId, setCategoryId] = useState(0);
  const [limit, setLimit] = useState("");
  const load = () => api<Budget[]>(`/budgets?month=${month}`).then(setBudgets).catch(() => {});
  useEffect(() => { load(); }, [month]);

  return (
    <section>
      <h2>Orçamentos do mês</h2>
      <form className="row-form" onSubmit={async (e) => {
        e.preventDefault();
        await api("/budgets", { method: "POST", body: JSON.stringify({
          category_id: categoryId, monthly_limit_cents: toCents(limit) }) });
        setLimit(""); load();
      }}>
        <select value={categoryId} required onChange={(e) => setCategoryId(Number(e.target.value))}>
          <option value={0}>Categoria…</option>
          {categories.filter((c) => c.kind === "saida")
            .map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <input placeholder="Limite mensal, ex.: 800,00" value={limit} required
               onChange={(e) => setLimit(e.target.value)} />
        <button type="submit">Salvar orçamento</button>
      </form>
      {budgets.map((b) => (
        <div key={b.id} className="budget">
          <div className="budget-head">
            <strong>{b.category}</strong>
            <span>{fmt(b.spent_cents)} de {fmt(b.monthly_limit_cents)}
              {b.percent !== null && ` (${b.percent}%)`}</span>
          </div>
          <div className="bar-track">
            <div className={`bar-fill ${b.percent !== null && b.percent >= 100 ? "over" :
              b.percent !== null && b.percent >= 80 ? "warn" : ""}`}
                 style={{ width: `${Math.min(b.percent ?? 0, 100)}%` }} />
          </div>
        </div>
      ))}
      {!budgets.length && <p>Nenhum orçamento ainda. Defina um limite por categoria acima.</p>}
    </section>
  );
}

function GoalsPage() {
  const [goals, setGoals] = useState<Goal[]>([]);
  const [form, setForm] = useState({ name: "", target: "", saved: "", deadline: "" });
  const load = () => api<Goal[]>("/goals").then(setGoals).catch(() => {});
  useEffect(() => { load(); }, []);

  return (
    <section>
      <h2>Objetivos</h2>
      <form className="row-form" onSubmit={async (e) => {
        e.preventDefault();
        await api("/goals", { method: "POST", body: JSON.stringify({
          name: form.name, target_cents: toCents(form.target),
          saved_cents: toCents(form.saved), deadline: form.deadline || null }) });
        setForm({ name: "", target: "", saved: "", deadline: "" }); load();
      }}>
        <input placeholder="Nome, ex.: Carro" value={form.name} required
               onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <input placeholder="Valor total, ex.: 30000" value={form.target} required
               onChange={(e) => setForm({ ...form, target: e.target.value })} />
        <input placeholder="Já guardado" value={form.saved}
               onChange={(e) => setForm({ ...form, saved: e.target.value })} />
        <input type="date" value={form.deadline}
               onChange={(e) => setForm({ ...form, deadline: e.target.value })} />
        <button type="submit">Criar objetivo</button>
      </form>
      {goals.map((g) => (
        <div key={g.id} className="budget">
          <div className="budget-head">
            <strong>{g.name}</strong>
            <span>{fmt(g.saved_cents, g.currency)} de {fmt(g.target_cents, g.currency)}
              ({g.progress_percent}%)</span>
          </div>
          <div className="bar-track">
            <div className="bar-fill" style={{ width: `${Math.min(g.progress_percent, 100)}%` }} />
          </div>
          <p>
            Faltam {fmt(g.remaining_cents, g.currency)}
            {g.monthly_needed_cents !== null &&
              ` — precisa economizar ${fmt(g.monthly_needed_cents, g.currency)} por mês` +
              (g.months_left ? ` pelos próximos ${g.months_left} meses` : "") +
              (g.deadline ? ` para chegar até ${g.deadline}` : "")}
          </p>
          <div className="goal-projection">
            {g.monthly_net_cents === null ? (
              <span>Lance suas entradas e gastos mensais para ver a projeção:
                quanto terá até o fim do ano e quando consegue comprar.</span>
            ) : (
              <>
                <span>Seu ritmo atual: sobram <strong>{fmt(g.monthly_net_cents, g.currency)}/mês</strong>
                  {" "}(entradas {fmt(g.avg_income_cents ?? 0, g.currency)} −
                  gastos {fmt(g.avg_expense_cents ?? 0, g.currency)},
                  média de {g.pace_months_sampled} {g.pace_months_sampled === 1 ? "mês" : "meses"})</span>
                {g.projected_saved_year_end_cents !== null &&
                  <span>Até o fim do ano você terá cerca de{" "}
                    <strong>{fmt(g.projected_saved_year_end_cents, g.currency)}</strong>{" "}
                    guardados para este objetivo.</span>}
                {g.estimated_purchase_date
                  ? <span>No ritmo atual, você consegue comprar em{" "}
                      <strong>{g.estimated_purchase_date}</strong>
                      {g.months_to_goal_at_pace !== null &&
                        ` (daqui a ${g.months_to_goal_at_pace} ${g.months_to_goal_at_pace === 1 ? "mês" : "meses"})`}
                      {g.on_track_for_deadline === false &&
                        " — depois do prazo que você definiu; aumente o aporte mensal para antecipar."}
                      {g.on_track_for_deadline === true && " — dentro do prazo. Continue assim."}
                    </span>
                  : <span>No ritmo atual não sobra dinheiro no mês, então ainda não há
                      data estimada de compra. Reduza gastos ou aumente entradas
                      para a projeção aparecer.</span>}
              </>
            )}
          </div>
          <p>
            {" "}
            <button className="ghost" onClick={async () => {
              await api(`/goals/${g.id}`, { method: "DELETE" }); load();
            }}>Excluir</button>
          </p>
        </div>
      ))}
      {!goals.length && <p>Nenhum objetivo ainda. Crie o primeiro acima: carro, casa, reserva…</p>}
    </section>
  );
}
