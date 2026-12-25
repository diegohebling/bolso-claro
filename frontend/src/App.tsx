import { useEffect, useState } from "react";
import {
  api, fmt, getToken, toCents,
  type Account, type Budget, type Category, type Dashboard,
  type Goal, type ImportItem, type Transaction,
} from "./api";

type Page = "dashboard" | "lancamentos" | "importar" | "orcamentos" | "objetivos";

const thisMonth = () => new Date().toISOString().slice(0, 7);
const today = () => new Date().toISOString().slice(0, 10);

export default function App() {
  const [logged, setLogged] = useState(!!getToken());
  const [page, setPage] = useState<Page>("dashboard");
  const [month, setMonth] = useState(thisMonth());

  if (!logged) return <Login onDone={() => setLogged(true)} />;

  return (
    <div className="layout">
      <header>
        <h1>Bolso Claro</h1>
        <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        <button className="ghost" onClick={() => { localStorage.removeItem("bolso_token"); setLogged(false); }}>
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

function Login({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [register, setRegister] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    try {
      const data = await api<{ token: string }>(register ? "/auth/register" : "/auth/login", {
        method: "POST", body: JSON.stringify({ email, password }),
      });
      localStorage.setItem("bolso_token", data.token);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erro inesperado");
    }
  }

  return (
    <div className="login">
      <h1>Bolso Claro</h1>
      <p>Suas entradas, saídas e objetivos, claros em um painel só.</p>
      <form onSubmit={submit}>
        <input type="email" placeholder="Email" value={email} required
               onChange={(e) => setEmail(e.target.value)} />
        <input type="password" placeholder="Senha (mínimo 8 caracteres)" value={password}
               required minLength={8} onChange={(e) => setPassword(e.target.value)} />
        {error && <p className="error">{error}</p>}
        <button type="submit">{register ? "Criar conta" : "Entrar"}</button>
      </form>
      <button className="ghost" onClick={() => setRegister(!register)}>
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
      <p><a href="/api/export/csv">Exportar tudo em CSV</a></p>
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
              ` — guarde ${fmt(g.monthly_needed_cents, g.currency)} por mês` +
              (g.months_left ? ` pelos próximos ${g.months_left} meses` : "") +
              (g.deadline ? ` para chegar até ${g.deadline}` : "")}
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
