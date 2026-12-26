import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  api, clearToken, convertInputCents, CURRENCY_SYMBOLS, download,
  fmtMoney, getToken, maskMoneyInput, setToken, toCents,
  type Account, type Budget, type Category, type Dashboard,
  type Goal, type ImportItem, type Payslip, type PayslipPreview,
  type PitTracking, type Rates, type SimplePlan, type Transaction,
} from "./api";
import {
  CURRENCIES, LANGS, localeOf, translator,
  type DisplayCurrency, type Lang, type TKey,
} from "./i18n";

type Theme = "light" | "dark";
interface Prefs {
  theme: Theme; setTheme: (th: Theme) => void;
  lang: Lang; setLang: (l: Lang) => void;
  currency: DisplayCurrency; setCurrency: (c: DisplayCurrency) => void;
  rates: Rates | null;
  refreshRates: () => void;
  t: (k: TKey) => string;
  money: (cents: number, from?: string) => string;
}
const PrefsCtx = createContext<Prefs>(null as unknown as Prefs);
const usePrefs = () => useContext(PrefsCtx);

function stored<T extends string>(key: string, allowed: T[], fallback: T): T {
  try {
    const v = localStorage.getItem(key) as T | null;
    return v && allowed.includes(v) ? v : fallback;
  } catch { return fallback; }
}

/** Campo de dinheiro com mascara pt-BR ao digitar: 100000 vira
 *  100.000,00. O valor digitado esta na moeda de exibicao selecionada;
 *  quem salva converte para a moeda guardada (PLN/conta). */
function MoneyInput({ value, onChange, placeholder, required, ariaLabel }: {
  value: string; onChange: (v: string) => void;
  placeholder?: string; required?: boolean; ariaLabel?: string;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const caret = useRef<number | null>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && caret.current !== null && document.activeElement === el) {
      try { el.setSelectionRange(caret.current, caret.current); } catch { /* webview */ }
    }
    caret.current = null;
  }, [value]);
  return (
    <input ref={ref} inputMode="decimal" autoComplete="off" value={value}
           placeholder={placeholder} required={required} aria-label={ariaLabel}
           onChange={(e) => {
             const raw = e.target.value;
             const pos = e.target.selectionStart ?? raw.length;
             const masked = maskMoneyInput(raw);
             // Reposiciona o cursor apos os mesmos digitos/virgula que
             // estavam antes dele, para continuar digitando o inteiro
             // antes dos centavos automaticos (,00).
             const significant = raw.slice(0, pos).replace(/[^\d,]/g, "").length;
             let seen = 0; let next = masked.length;
             for (let i = 0; i < masked.length; i++) {
               if (/[\d,]/.test(masked[i])) seen++;
               if (seen >= significant) { next = i + 1; break; }
             }
             caret.current = significant === 0 ? 0 : next;
             onChange(masked);
           }} />
  );
}

function Selectors() {
  const { lang, setLang, currency, setCurrency, rates, t, theme, setTheme } = usePrefs();
  return (
    <div className="selectors">
      <label>{t("language")}
        <select value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
          {LANGS.map((l) => <option key={l.code} value={l.code}>{l.label}</option>)}
        </select>
      </label>
      <label>{t("currency")}
        <select value={currency}
                onChange={(e) => setCurrency(e.target.value as DisplayCurrency)}>
          {CURRENCIES.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      </label>
      <label>{t("theme")}
        <button type="button" className="theme-toggle"
                aria-label={t("theme")} aria-pressed={theme === "dark"}
                onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
          {theme === "dark" ? (
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
          ) : (
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>
          )}
          <span>{theme === "dark" ? t("lightMode") : t("darkMode")}</span>
        </button>
      </label>
      <span className="rate-note">
        {rates
          ? `${rates.fallback ? t("rateFallback") : `${t("rateOf")} ${rates.date ?? ""}`} · ${t("rateNote")}`
          : t("rateNote")}
      </span>
    </div>
  );
}

type Page = "dashboard" | "lancamentos" | "importar" | "holerite" | "orcamentos" | "objetivos";

const thisMonth = () => new Date().toISOString().slice(0, 7);
const today = () => new Date().toISOString().slice(0, 10);

export default function App() {
  const [lang, setLangState] = useState<Lang>(() =>
    stored("bolso_lang", ["pt", "en", "pl", "ru"], "pt"));
  const [currency, setCurrencyState] = useState<DisplayCurrency>(() =>
    stored("bolso_currency", CURRENCIES, "BRL"));
  const [theme, setThemeState] = useState<Theme>(() =>
    stored("bolso_theme", ["light", "dark"],
           typeof window !== "undefined" &&
           window.matchMedia?.("(prefers-color-scheme: dark)").matches
             ? "dark" : "light"));
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", theme === "dark" ? "#0b1620" : "#0d2536");
  }, [theme]);
  const setTheme = (th: Theme) => {
    setThemeState(th);
    try { localStorage.setItem("bolso_theme", th); } catch { /* webview */ }
  };
  const [rates, setRates] = useState<Rates | null>(null);
  const refreshRates = () => { api<Rates>("/rates").then(setRates).catch(() => {}); };
  useEffect(refreshRates, []);
  const setLang = (l: Lang) => {
    setLangState(l);
    try { localStorage.setItem("bolso_lang", l); } catch { /* webview */ }
  };
  const setCurrency = (c: DisplayCurrency) => {
    setCurrencyState(c);
    try { localStorage.setItem("bolso_currency", c); } catch { /* webview */ }
  };
  const prefs: Prefs = {
    theme, setTheme,
    lang, setLang, currency, setCurrency, rates, refreshRates,
    t: translator(lang),
    money: (cents, from = "PLN") =>
      fmtMoney(cents, from, currency, rates?.rates ?? null, localeOf(lang)),
  };
  return (
    <PrefsCtx.Provider value={prefs}>
      <Shell />
    </PrefsCtx.Provider>
  );
}

const NAV_ICONS: Record<Page, JSX.Element> = {
  dashboard: (<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="8" height="10" rx="2"/><rect x="13" y="3" width="8" height="6" rx="2"/><rect x="13" y="11" width="8" height="10" rx="2"/><rect x="3" y="15" width="8" height="6" rx="2"/></svg>),
  lancamentos: (<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10"/></svg>),
  importar: (<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12M7 10l5 5 5-5M4 21h16"/></svg>),
  holerite: (<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 2h12v20l-2-1.5L14 22l-2-1.5L10 22l-2-1.5L6 22z"/><path d="M9 7h6M9 11h6M9 15h4"/></svg>),
  orcamentos: (<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20V10M10 20V4M16 20v-8M22 20H2"/></svg>),
  objetivos: (<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.2"/></svg>),
};

function Shell() {
  const { t } = usePrefs();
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
        <Selectors />
        <button className="ghost" onClick={async () => {
          try { await api("/auth/logout", { method: "POST" }); } catch { /* sessao ja invalida */ }
          clearToken(); setEmail(""); setLogged(false);
        }}>
          {t("logout")}
        </button>
      </header>
      <nav>
        {([["dashboard", t("dashboard")], ["lancamentos", t("transactions")],
           ["importar", t("importPdf")], ["holerite", t("payslip")],
           ["orcamentos", t("budgets")],
           ["objetivos", t("goals")]] as [Page, string][]).map(
          ([p, label]) => (
            <button key={p} className={page === p ? "active" : ""} onClick={() => setPage(p)}>
              {NAV_ICONS[p]}<span>{label}</span>
            </button>
          ))}
      </nav>
      <main>
        {page === "dashboard" && <DashboardPage month={month} />}
        {page === "lancamentos" && <TransactionsPage month={month} />}
        {page === "importar" && <ImportPage />}
        {page === "holerite" && <PayslipPage />}
        {page === "orcamentos" && <BudgetsPage month={month} />}
        {page === "objetivos" && <GoalsPage />}
      </main>
      <footer>{t("footer")}</footer>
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
  const { t, lang } = usePrefs();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [register, setRegister] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState(() => translator(stored("bolso_lang", ["pt", "en", "pl", "ru"], "pt"))("waking"));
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
            text: "continue_with", shape: "rectangular", locale: localeOf(lang),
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
    <div className="login-wrap">
    <div className="login">
      <div className="login-logo" aria-hidden="true">
        <svg viewBox="0 0 24 24"><path d="M4 8a3 3 0 0 1 3-3h11a2 2 0 0 1 2 2v1"/><path d="M3 8h16a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><circle cx="16.5" cy="13.5" r="1.3"/></svg>
      </div>
      <h1>Bolso Claro</h1>
      <p>{t("tagline")}</p>
      <Selectors />
      <div className="google-login">
        <div ref={googleBtn} />
        {googleEnabled === false && (
          <p className="google-soon">{t("googleSoon")}</p>
        )}
      </div>
      <div className="login-divider"><span>{t("loginOr")}</span></div>
      {status && <p className="login-status" role="status">{status}</p>}
      {error && <p className="error login-error" role="alert">{error}</p>}
      <form onSubmit={submit} noValidate>
        <input type="email" inputMode="email" autoComplete="email"
               placeholder={t("email")} value={email}
               onChange={(e) => setEmail(e.target.value)} />
        <input type="password" placeholder={t("password")} value={password}
               autoComplete={register ? "new-password" : "current-password"}
               onChange={(e) => setPassword(e.target.value)} />
        <button type="submit" disabled={busy}>
          {busy ? (register ? "…" : "…")
                : (register ? t("createAccount") : t("signIn"))}
        </button>
      </form>
      <button type="button" className="ghost" disabled={busy}
              onClick={() => { setRegister(!register); setError(""); setStatus(""); }}>
        {register ? t("haveAccount") : t("createNew")}
      </button>
    </div>
    </div>
  );
}

function Bars({ items, currency = "PLN" }: { items: { label: string; value: number }[]; currency?: string }) {
  const { money } = usePrefs();
  const max = Math.max(...items.map((i) => i.value), 1);
  return (
    <div className="bars">
      {items.map((i) => (
        <div key={i.label} className="bar-row">
          <span className="bar-label">{i.label}</span>
          <div className="bar-track">
            <div className="bar-fill" style={{ width: `${(i.value / max) * 100}%` }} />
          </div>
          <span className="bar-value">{money(i.value, currency)}</span>
        </div>
      ))}
    </div>
  );
}

function Converter() {
  const { t, rates, refreshRates, lang } = usePrefs();
  // Comeca sempre 1 para 1: valor 1, mesma moeda dos dois lados.
  const [amount, setAmount] = useState("1,00");
  const [from, setFrom] = useState<DisplayCurrency>("PLN");
  const [to, setTo] = useState<DisplayCurrency>("PLN");
  useEffect(() => { refreshRates(); }, []);
  const locale = localeOf(lang);
  const value = toCents(amount) / 100;
  const perPln = (c: string) => (c === "PLN" ? 1 : rates?.rates[c]);
  const fromRate = perPln(from);
  const toRate = perPln(to);
  const rate = fromRate && toRate ? toRate / fromRate : null;
  const result = rate === null ? null : value * rate;
  const fmtCur = (v: number, c: string) =>
    v.toLocaleString(locale, { style: "currency", currency: c });
  const fetched = rates?.fetched_at
    ? new Date(rates.fetched_at).toLocaleString(locale,
        { day: "2-digit", month: "2-digit", year: "numeric",
          hour: "2-digit", minute: "2-digit", second: "2-digit" })
    : null;
  return (
    <div className="converter" aria-label={t("converterTitle")}>
      <div className="converter-row">
        <MoneyInput value={amount} ariaLabel={t("converterAmount")}
                    onChange={setAmount} />
        <select value={from} aria-label={t("converterFrom")}
                onChange={(e) => setFrom(e.target.value as DisplayCurrency)}>
          {CURRENCIES.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
        <button type="button" className="ghost converter-swap"
                aria-label={t("converterSwap")} title={t("converterSwap")}
                onClick={() => { setFrom(to); setTo(from); }}>⇄</button>
        <select value={to} aria-label={t("converterTo")}
                onChange={(e) => setTo(e.target.value as DisplayCurrency)}>
          {CURRENCIES.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
        <span className="converter-eq">=</span>
        <div className="converter-result" aria-live="polite">
          {result === null ? "…" : fmtCur(result, to)}
        </div>
      </div>
      <p className="converter-note">
        {rates && rate !== null ? (
          <>1 {from} = {rate.toLocaleString(locale,
              { minimumFractionDigits: 4, maximumFractionDigits: 6 })} {to}
            {" · "}{rates.source}{rates.table ? ` ${rates.table}` : ""}
            {rates.date ? ` · ${t("rateOf")} ${rates.date}` : ""}
            {fetched ? ` · ${t("converterFetched")} ${fetched}` : ""}
            {rates.fallback ? ` · ${t("rateFallback")}` : ""}</>
        ) : t("converterLoading")}
      </p>
    </div>
  );
}

function PayslipChart({ gross, net, taxes, totalDeductions, currency }: {
  gross: number; net: number; taxes: number;
  totalDeductions: number; currency: string;
}) {
  const { t, money } = usePrefs();
  const other = Math.max(totalDeductions - taxes, 0);
  const base = Math.max(gross, net + totalDeductions, 1);
  const pct = (v: number) => Math.min((v / base) * 100, 100);
  const share = (v: number) => `${((v / base) * 100).toFixed(1).replace(".", ",")}%`;
  const parts = [
    { label: t("payslipNet"), value: net, cls: "net" },
    { label: t("payslipTaxes"), value: taxes, cls: "tax" },
    { label: t("payslipOther"), value: other, cls: "other" },
  ].filter((p) => p.value > 0);
  return (
    <div className="payslip-chart">
      <h2>{t("payslipChart")}</h2>
      <div className="stacked-bar" role="img"
           aria-label={`${t("payslipNet")} ${share(net)}, ${t("payslipTotalDeductions")} ${share(totalDeductions)}`}>
        {parts.map((p) => (
          <div key={p.cls} className={`stacked-part ${p.cls}`}
               style={{ width: `${pct(p.value)}%` }} />
        ))}
      </div>
      <div className="chart-legend">
        {parts.map((p) => (
          <span key={p.cls}>
            <i className={`dot ${p.cls}`} />{p.label}:{" "}
            <strong>{money(p.value, currency)}</strong> ({share(p.value)})
          </span>
        ))}
        <span>{t("payslipGross")}: <strong>{money(gross, currency)}</strong></span>
      </div>
    </div>
  );
}

function PitTracker({ pit }: { pit?: PitTracking | null }) {
  const { t, money, lang } = usePrefs();
  const [fetched, setFetched] = useState<PitTracking | null>(null);
  useEffect(() => {
    if (pit !== undefined) return;
    api<Dashboard>(`/dashboard?month=${thisMonth()}`)
      .then((d) => setFetched(d.pit)).catch(() => {});
  }, [pit]);
  const data = pit !== undefined ? pit : fetched;
  if (!data?.years.length) return null;
  const fmtMonth = (m: string) => new Date(`${m}-02T00:00:00`)
    .toLocaleDateString(localeOf(lang), { month: "long", year: "numeric" });
  return (
    <div className="pit-tracker">
      <h2>{t("pitTitle")}</h2>
      <p className="muted">{t("pitText")}</p>
      {[...data.years].reverse().map((y) => (
        <div key={y.year} className={`budget pit-year ${y.status}`}>
          <div className="budget-head">
            <strong>{y.year}</strong>
            <span>{y.months_count} {t("pitMonths")}</span>
          </div>
          <p className={y.status === "over" ? "error" : y.status === "near" ? "pit-warn" : "ok"}>
            {y.status === "over" ? t("pitOver")
              : y.status === "near" ? t("pitNear") : t("pitOk")}
          </p>
          <div className="bar-track pit-bar" role="img"
               aria-label={`${t("pitAccumulated")} ${money(y.accumulated_cents, "PLN")} / ${money(y.limit_cents, "PLN")} (${y.percent}%)`}>
            <div className={`bar-fill ${y.status === "over" ? "over" : y.status === "near" ? "warn" : ""}`}
                 style={{ width: `${Math.min(y.percent, 100)}%` }} />
          </div>
          <div className="cards">
            <div className="card"><span>{t("pitAccumulated")}</span>
              <strong>{money(y.accumulated_cents, "PLN")}</strong>
              <div className="muted">{y.percent}% · {t("pitLimit")} {money(y.limit_cents, "PLN")}</div></div>
            <div className="card"><span>{y.excess_cents > 0 ? t("pitExcess") : t("pitRemaining")}</span>
              <strong className={y.excess_cents > 0 ? "neg" : ""}>
                {money(y.excess_cents > 0 ? y.excess_cents : y.remaining_cents, "PLN")}</strong></div>
            <div className="card"><span>{t("pitAvgBase")}</span>
              <strong>{money(y.avg_base_cents, "PLN")}</strong></div>
            <div className="card"><span>{t("pitProjected")}</span>
              <strong>{money(y.projected_year_end_cents, "PLN")}</strong></div>
            <div className="card"><span>{t("pitExtraCost")}</span>
              <strong className={y.extra_cost_cents > 0 ? "neg" : ""}>
                {money(y.extra_cost_cents, "PLN")}</strong>
              <div className="muted">{t("pitProjectedExtra")}: {money(y.projected_extra_cost_cents, "PLN")}</div></div>
          </div>
          <p>{y.crossing_month
            ? <>{t("pitCrossing")} <strong>{fmtMonth(y.crossing_month)}</strong>.</>
            : t("pitCrossingNone")}</p>
          <p className="muted">{t("pitNote")}</p>
        </div>
      ))}
    </div>
  );
}

/** Area simples: salario liquido, despesas fixas, sobra automatica,
 *  guardado em conta (manual) e metas reprogramadas pela sobra. */
function SimplePlanSection({ initial }: { initial?: SimplePlan }) {
  const { t, money, currency, rates, lang } = usePrefs();
  const [plan, setPlan] = useState<SimplePlan | null>(initial ?? null);
  const [error, setError] = useState("");
  const [salary, setSalary] = useState("");
  const [saved, setSaved] = useState("");
  const [fixedName, setFixedName] = useState("");
  const [fixedAmount, setFixedAmount] = useState("");

  useEffect(() => {
    if (!initial) api<SimplePlan>("/simple-plan").then(setPlan).catch(() => {});
  }, [initial]);

  // Sem prefill: os campos comecam vazios (o valor atual ja aparece
  // nos cards) e limpam sozinhos depois de salvar.
  if (!plan) return null;

  const toPln = (value: string) => convertInputCents(
    toCents(value), currency, "PLN", rates?.rates ?? null);
  const run = async (fn: () => Promise<SimplePlan>): Promise<boolean> => {
    setError("");
    try { setPlan(await fn()); return true; }
    catch (err) {
      setError(err instanceof Error ? err.message : "Erro");
      return false;
    }
  };
  const saveSettings = async (netSalary: number | null, savedBalance: number,
                              clear?: "salary" | "saved") => {
    const ok = await run(() => api<SimplePlan>("/simple-plan/settings", {
      method: "PUT",
      body: JSON.stringify({ net_salary_cents: netSalary,
                             saved_balance_cents: savedBalance }),
    }));
    if (ok && clear === "salary") setSalary("");
    if (ok && clear === "saved") setSaved("");
  };

  return (
    <div className="simple-plan">
      <h2>{t("simpleTitle")}</h2>
      <p className="muted">{t("simpleText")}</p>
      <div className="cards">
        <div className="card"><span>{t("simpleSalary")}</span>
          <strong className="pos">{money(plan.net_salary_cents)}</strong>
          <div className="muted">
            {plan.net_salary_source === "holerite"
              ? `${t("simpleSalaryFromPayslip")} ${plan.net_salary_month}`
              : plan.net_salary_source === "manual"
                ? t("simpleSalaryManual") : t("simpleSalaryNone")}
          </div></div>
        <div className="card"><span>{t("simpleFixedTotal")}</span>
          <strong className="neg">{money(plan.fixed_total_cents)}</strong></div>
        <div className="card"><span>{t("simpleLeftover")}</span>
          <strong className={plan.leftover_cents >= 0 ? "pos" : "neg"}>
            {money(plan.leftover_cents)}</strong>
          {plan.leftover_cents < 0 && (
            <div className="muted">{t("simpleLeftoverNeg")}{" "}
              {money(-plan.leftover_cents)}</div>)}</div>
        <div className="card"><span>{t("simpleSaved")}</span>
          <strong>{money(plan.saved_balance_cents)}</strong>
          <div className="muted">{t("simpleSavedNote")}</div></div>
      </div>

      <form className="row-form" onSubmit={(e) => {
        e.preventDefault();
        const cents = toPln(salary);
        if (cents === null) { setError(t("rateUnavailable")); return; }
        saveSettings(cents, plan.saved_balance_cents, "salary");
      }}>
        <MoneyInput placeholder={`${t("simpleSalaryEdit")} ${t("inCurrency")} ${currency} (${CURRENCY_SYMBOLS[currency]})`}
                    value={salary} onChange={setSalary} />
        <button type="submit">{t("simpleSave")}</button>
        {plan.manual_net_salary_cents !== null && (
          <button type="button" className="ghost"
                  onClick={() => saveSettings(null, plan.saved_balance_cents)}>
            {t("simpleSalaryUsePayslip")}</button>)}
      </form>

      <h3>{t("simpleFixed")}</h3>
      {plan.fixed_expenses.length ? (
        <table><tbody>
          {plan.fixed_expenses.map((f) => (
            <tr key={f.id}>
              <td>{f.name}</td>
              <td className="neg amount-cell">−{money(f.amount_cents, f.currency)}</td>
              <td><button className="ghost" onClick={() => run(() =>
                api<SimplePlan>(`/fixed-expenses/${f.id}`, { method: "DELETE" }))}>
                {t("delete")}</button></td>
            </tr>
          ))}
        </tbody></table>
      ) : <p>{t("simpleNoFixed")}</p>}
      <form className="row-form" onSubmit={(e) => {
        e.preventDefault();
        const cents = toPln(fixedAmount);
        if (cents === null) { setError(t("rateUnavailable")); return; }
        run(async () => {
          const next = await api<SimplePlan>("/fixed-expenses", {
            method: "POST",
            body: JSON.stringify({ name: fixedName, amount_cents: cents }),
          });
          setFixedName(""); setFixedAmount("");
          return next;
        });
      }}>
        <input placeholder={t("simpleFixedNamePh")} value={fixedName} required
               onChange={(e) => setFixedName(e.target.value)} />
        <MoneyInput placeholder={`${t("amount")} ${t("inCurrency")} ${currency} (${CURRENCY_SYMBOLS[currency]}), ex.: 3.000,00`}
                    value={fixedAmount} required onChange={setFixedAmount} />
        <button type="submit">{t("simpleAddFixed")}</button>
      </form>

      <form className="row-form" onSubmit={(e) => {
        e.preventDefault();
        const cents = toPln(saved);
        if (cents === null) { setError(t("rateUnavailable")); return; }
        saveSettings(plan.manual_net_salary_cents, cents, "saved");
      }}>
        <MoneyInput placeholder={`${t("simpleSavedEdit")} ${t("inCurrency")} ${currency} (${CURRENCY_SYMBOLS[currency]})`}
                    value={saved} onChange={setSaved} />
        <button type="submit">{t("simpleSave")}</button>
      </form>
      {error && <p className="error">{error}</p>}

      <h3>{t("simpleGoals")}</h3>
      {plan.goals.length ? plan.goals.map((g) => (
        <div key={g.id} className="budget">
          <div className="budget-head">
            <strong>{g.name}</strong>
            <span>{money(g.saved_cents, g.currency)} {t("of")}{" "}
              {money(g.target_cents, g.currency)} ({g.progress_percent}%)</span>
          </div>
          {g.account_saved_cents > 0 && (
            <div className="muted">{t("simpleGoalIncludesAccount")
              .replace("{amount}", money(g.account_saved_cents, g.currency))}</div>)}
          <div className="bar-track">
            <div className="bar-fill"
                 style={{ width: `${Math.min(g.progress_percent, 100)}%` }} />
          </div>
          {g.remaining_cents === 0 ? (
            <p className="ok">{t("simpleGoalDone")}</p>
          ) : g.months_to_goal !== null && g.estimated_date ? (
            <p>{money(g.monthly_allocation_cents, g.currency)}{" "}
              {t("simpleGoalMonthly")} · {t("remaining")}{" "}
              {money(g.remaining_cents, g.currency)} · {t("simpleGoalDate")}{" "}
              <strong>{g.months_to_goal}{" "}
                {g.months_to_goal === 1 ? t("month") : t("months")}</strong>{" "}
              ({new Date(`${g.estimated_date}T00:00:00`).toLocaleDateString(
                localeOf(lang), { month: "short", year: "numeric" })})</p>
          ) : (
            <p>{t("simpleGoalNoLeftover")}</p>
          )}
        </div>
      )) : <p>{t("simpleNoGoals")}</p>}
    </div>
  );
}

function DashboardPage({ month }: { month: string }) {
  const { t, money, lang } = usePrefs();
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<Dashboard>(`/dashboard?month=${month}`).then(setData).catch((e) => setError(e.message));
  }, [month]);
  if (error) return <section><Converter /><p className="error">{error}</p></section>;
  if (!data) return <section><Converter /><p>{t("loading")}</p></section>;
  return (
    <section>
      <Converter />
      <SimplePlanSection initial={data.simple_plan} />
      <h2>{t("monthlyNetTitle")}</h2>
      {data.monthly_net.length ? (
        <div className="monthly-net">
          {data.monthly_net.map((m) => (
            <div key={m.month} className="card monthly-net-card">
              <span>{new Date(`${m.month}-02T00:00:00`).toLocaleDateString(
                localeOf(lang), { month: "short", year: "numeric" })}</span>
              <strong className="pos">{money(m.net_cents, m.currency)}</strong>
            </div>
          ))}
        </div>
      ) : <p>{t("monthlyNetNone")}</p>}
      <PitTracker pit={data.pit} />
      <p className="exports">
        <button className="ghost" onClick={() => download(`/export/xlsx?month=${month}`, `bolso-claro-${month}.xlsx`)}>{t("excelMonth")}</button>{" "}
        <button className="ghost" onClick={() => download(`/export/pdf?month=${month}`, `bolso-claro-${month}.pdf`)}>{t("pdfMonth")}</button>
      </p>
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
  const { t, money, currency, rates } = usePrefs();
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
      const account = accounts.find((a) => a.id === (form.account_id || accounts[0]?.id));
      const amountCents = convertInputCents(
        toCents(form.amount), currency, account?.currency ?? "PLN", rates?.rates ?? null);
      if (amountCents === null) throw new Error(t("rateUnavailable"));
      await api("/transactions", { method: "POST", body: JSON.stringify({
        account_id: form.account_id || accounts[0]?.id,
        to_account_id: form.kind === "transferencia" ? form.to_account_id || null : null,
        category_id: form.kind === "transferencia" ? null : form.category_id || null,
        kind: form.kind, amount_cents: amountCents,
        date: form.date, description: form.description,
      })});
      setForm({ ...form, amount: "", description: "" });
      load();
    } catch (err) { setError(err instanceof Error ? err.message : "Erro"); }
  }

  const catName = (id: number | null) => categories.find((c) => c.id === id)?.name ?? "—";

  return (
    <section>
      <h2>{t("newTx")}</h2>
      <form className="row-form" onSubmit={submit}>
        <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
          <option value="saida">{t("expense")}</option>
          <option value="entrada">{t("incomeOne")}</option>
          <option value="transferencia">{t("transfer")}</option>
        </select>
        <MoneyInput placeholder={`${t("amount")} ${t("inCurrency")} ${currency} (${CURRENCY_SYMBOLS[currency]}), ex.: 123,45`}
                    value={form.amount} required
                    onChange={(v) => setForm({ ...form, amount: v })} />
        <input type="date" value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} />
        <input placeholder={t("description")} value={form.description}
               onChange={(e) => setForm({ ...form, description: e.target.value })} />
        <select value={form.account_id} onChange={(e) => setForm({ ...form, account_id: Number(e.target.value) })}>
          <option value={0}>{t("accountPh")}</option>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        {form.kind === "transferencia" ? (
          <select value={form.to_account_id}
                  onChange={(e) => setForm({ ...form, to_account_id: Number(e.target.value) })}>
            <option value={0}>{t("toAccountPh")}</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        ) : (
          <select value={form.category_id}
                  onChange={(e) => setForm({ ...form, category_id: Number(e.target.value) })}>
            <option value={0}>{t("categoryPh")}</option>
            {categories.filter((c) => c.kind === form.kind)
              .map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        )}
        <button type="submit">{t("add")}</button>
      </form>
      {error && <p className="error">{error}</p>}
      <h2>{t("monthTx")}</h2>
      <table>
        <thead><tr><th>{t("date")}</th><th>{t("description")}</th><th>{t("category")}</th><th>{t("amount")}</th><th /></tr></thead>
        <tbody>
          {items.map((tx) => (
            <tr key={tx.id}>
              <td>{tx.date}</td><td>{tx.description || "—"}</td><td>{catName(tx.category_id)}</td>
              <td className={tx.kind === "entrada" ? "pos" : tx.kind === "saida" ? "neg" : ""}>
                {tx.kind === "saida" ? "−" : tx.kind === "entrada" ? "+" : ""}{money(tx.amount_cents, accounts.find((a) => a.id === tx.account_id)?.currency ?? "PLN")}
              </td>
              <td><button className="ghost" onClick={async () => {
                await api(`/transactions/${tx.id}`, { method: "DELETE" }); load();
              }}>{t("delete")}</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="exports">
        <button className="ghost" onClick={() => download(`/export/xlsx?month=${month}`, `bolso-claro-${month}.xlsx`)}>{t("dlExcel")}</button>{" "}
        <button className="ghost" onClick={() => download(`/export/pdf?month=${month}`, `bolso-claro-${month}.pdf`)}>{t("dlPdf")}</button>{" "}
        <button className="ghost" onClick={() => download("/export/csv", "bolso-claro.csv")}>{t("exportCsv")}</button>
      </p>
    </section>
  );
}

function ImportPage() {
  const { t, money } = usePrefs();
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
      <h2>{t("importTitle")}</h2>
      <p>{t("importText")}</p>
      <div className="row-form">
        <select value={accountId} onChange={(e) => setAccountId(Number(e.target.value))}>
          <option value={0}>{t("statementAccount")}</option>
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
            <thead><tr><th>{t("date")}</th><th>{t("description")}</th><th>{t("amount")}</th><th>{t("category")}</th><th /></tr></thead>
            <tbody>
              {items.map((item, idx) => (
                <tr key={idx} className={item.duplicate ? "dup" : ""}>
                  <td>{item.date}</td><td>{item.description}</td>
                  <td className={item.kind === "entrada" ? "pos" : "neg"}>
                    {item.kind === "saida" ? "−" : "+"}{money(item.amount_cents, accounts.find((a) => a.id === (accountId || accounts[0]?.id))?.currency ?? "PLN")}
                  </td>
                  <td>
                    <select value={item.category_id ?? 0} onChange={(e) => {
                      const next = [...items];
                      next[idx] = { ...item, category_id: Number(e.target.value) || null };
                      setItems(next);
                    }}>
                      <option value={0}>{t("noCategory")}</option>
                      {categories.filter((c) => c.kind === item.kind)
                        .map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  </td>
                  <td>{item.duplicate ? t("duplicate") : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <button onClick={confirm}>{t("confirmImport")}</button>
        </>
      )}
    </section>
  );
}

function BudgetsPage({ month }: { month: string }) {
  const { t, money, currency, rates } = usePrefs();
  const { categories } = useAccountsCategories();
  const [budgets, setBudgets] = useState<Budget[]>([]);
  const [categoryId, setCategoryId] = useState(0);
  const [limit, setLimit] = useState("");
  const [error, setError] = useState("");
  const load = () => api<Budget[]>(`/budgets?month=${month}`).then(setBudgets).catch(() => {});
  useEffect(() => { load(); }, [month]);

  return (
    <section>
      <h2>{t("budgetsTitle")}</h2>
      <form className="row-form" onSubmit={async (e) => {
        e.preventDefault();
        setError("");
        const limitCents = convertInputCents(
          toCents(limit), currency, "PLN", rates?.rates ?? null);
        if (limitCents === null) { setError(t("rateUnavailable")); return; }
        try {
          await api("/budgets", { method: "POST", body: JSON.stringify({
            category_id: categoryId, monthly_limit_cents: limitCents }) });
          setLimit(""); load();
        } catch (err) { setError(err instanceof Error ? err.message : "Erro"); }
      }}>
        <select value={categoryId} required onChange={(e) => setCategoryId(Number(e.target.value))}>
          <option value={0}>{t("categoryPh")}</option>
          {categories.filter((c) => c.kind === "saida")
            .map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <MoneyInput placeholder={`${t("monthlyLimit")} ${t("inCurrency")} ${currency} (${CURRENCY_SYMBOLS[currency]}), ex.: 800,00`}
                    value={limit} required onChange={setLimit} />
        <button type="submit">{t("saveBudget")}</button>
      </form>
      {error && <p className="error">{error}</p>}
      {budgets.map((b) => (
        <div key={b.id} className="budget">
          <div className="budget-head">
            <strong>{b.category}</strong>
            <span>{money(b.spent_cents)} {t("of")} {money(b.monthly_limit_cents)}
              {b.percent !== null && ` (${b.percent}%)`}</span>
          </div>
          <div className="bar-track">
            <div className={`bar-fill ${b.percent !== null && b.percent >= 100 ? "over" :
              b.percent !== null && b.percent >= 80 ? "warn" : ""}`}
                 style={{ width: `${Math.min(b.percent ?? 0, 100)}%` }} />
          </div>
        </div>
      ))}
      {!budgets.length && <p>{t("noBudgets")}</p>}
    </section>
  );
}


function GoalCard({ g, onDelete }: { g: Goal; onDelete: () => void }) {
  const { t, money } = usePrefs();
  const initial = Math.min(60, Math.max(1,
    g.months_left ?? g.months_to_goal_at_pace ?? 12));
  const [months, setMonths] = useState(initial);
  // Regua: aporte = (alvo - ja guardado) / meses escolhidos, ao vivo.
  const monthly = g.remaining_cents > 0
    ? Math.ceil(g.remaining_cents / months) : 0;
  const targetDate = new Date();
  targetDate.setMonth(targetDate.getMonth() + months);
  const net = g.monthly_net_cents;
  return (
    <div className="budget">
      <div className="budget-head">
        <strong>{g.name}</strong>
        <span>{money(g.saved_cents, g.currency)} {t("of")} {money(g.target_cents, g.currency)}
          ({g.progress_percent}%)</span>
      </div>
      <div className="bar-track">
        <div className="bar-fill" style={{ width: `${Math.min(g.progress_percent, 100)}%` }} />
      </div>
      <p>{t("remaining")} {money(g.remaining_cents, g.currency)}
        {g.account_saved_cents > 0 && (
          <> · {t("simpleGoalIncludesAccount")
            .replace("{amount}", money(g.account_saved_cents, g.currency))}</>)}</p>
      <div className="goal-slider">
        <label htmlFor={`goal-months-${g.id}`}>
          {t("sliderTitle")}{" "}
          <strong>{months} {months === 1 ? t("month") : t("months")}</strong>
          {" "}({targetDate.toISOString().slice(0, 7)})
        </label>
        <input id={`goal-months-${g.id}`} type="range" min={1} max={60} step={1}
               value={months} aria-label={t("sliderTitle")}
               onChange={(e) => setMonths(Number(e.target.value))} />
        {g.remaining_cents === 0 ? (
          <p className="ok">{t("sliderDone")}</p>
        ) : (
          <>
            <p>{t("sliderIn")} {months} {months === 1 ? t("month") : t("months")},{" "}
              {t("sliderSave")} <strong>{money(monthly, g.currency)} {t("perMonth")}</strong>
              {" "}({t("sliderAlready")}: {money(g.saved_cents, g.currency)})</p>
            {net === null
              ? <p>{t("sliderNoPace")}</p>
              : net >= monthly
                ? <p className="ok">{t("sliderPaceOk")}</p>
                : <p className="error">{t("sliderPaceShort")}{" "}
                    {money(monthly - net, g.currency)} {t("sliderPaceShortTail")}</p>}
          </>
        )}
      </div>
      <div className="goal-projection">
        {g.monthly_net_cents === null ? (
          <span>{t("paceHint")}</span>
        ) : (
          <>
            <span>{t("pace")} <strong>{money(g.monthly_net_cents, g.currency)}/{t("month")}</strong>
              {" "}({t("paceDetail")} {money(g.avg_income_cents ?? 0, g.currency)} −
              {t("paceMinus")} {money(g.avg_expense_cents ?? 0, g.currency)},
              {t("paceAvg")} {g.pace_months_sampled} {g.pace_months_sampled === 1 ? t("month") : t("months")})</span>
            {g.projected_saved_year_end_cents !== null &&
              <span>{t("yearEnd")}{" "}
                <strong>{money(g.projected_saved_year_end_cents, g.currency)}</strong>{" "}
                {t("yearEndTail")}</span>}
            {g.estimated_purchase_date
              ? <span>{t("canBuy")}{" "}
                  <strong>{g.estimated_purchase_date}</strong>
                  {g.months_to_goal_at_pace !== null &&
                    ` (${t("inMonths")} ${g.months_to_goal_at_pace} ${g.months_to_goal_at_pace === 1 ? t("month") : t("months")})`}
                  {g.on_track_for_deadline === false && ` — ${t("afterDeadline")}`}
                  {g.on_track_for_deadline === true && ` — ${t("onTrack")}`}
                </span>
              : <span>{t("noPace")}</span>}
          </>
        )}
      </div>
      <p><button className="ghost" onClick={onDelete}>{t("delete")}</button></p>
    </div>
  );
}

function GoalsPage() {
  const { t, money, currency, rates } = usePrefs();
  const [goals, setGoals] = useState<Goal[]>([]);
  const [form, setForm] = useState({ name: "", target: "", saved: "", deadline: "" });
  const [error, setError] = useState("");
  const load = () => api<Goal[]>("/goals").then(setGoals).catch(() => {});
  useEffect(() => { load(); }, []);

  return (
    <section>
      <h2>{t("goals")}</h2>
      <form className="row-form" onSubmit={async (e) => {
        e.preventDefault();
        setError("");
        // Digita na moeda selecionada (ex.: 100.000,00 em BRL aparece
        // 100 mil em BRL); guardado convertido para PLN pela cotacao.
        const targetCents = convertInputCents(
          toCents(form.target), currency, "PLN", rates?.rates ?? null);
        const savedCents = convertInputCents(
          toCents(form.saved), currency, "PLN", rates?.rates ?? null);
        if (targetCents === null || savedCents === null) {
          setError(t("rateUnavailable")); return;
        }
        try {
          await api("/goals", { method: "POST", body: JSON.stringify({
            name: form.name, target_cents: targetCents,
            saved_cents: savedCents, currency: "PLN",
            deadline: form.deadline || null }) });
          setForm({ name: "", target: "", saved: "", deadline: "" }); load();
        } catch (err) { setError(err instanceof Error ? err.message : "Erro"); }
      }}>
        <input placeholder={t("goalNamePh")} value={form.name} required
               onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <MoneyInput placeholder={`${t("goalTarget")} ${t("inCurrency")} ${currency} (${CURRENCY_SYMBOLS[currency]}), ex.: 100.000,00`}
                    value={form.target} required
                    onChange={(v) => setForm({ ...form, target: v })} />
        <MoneyInput placeholder={`${t("goalSaved")} ${t("inCurrency")} ${currency} (${CURRENCY_SYMBOLS[currency]})`}
                    value={form.saved}
                    onChange={(v) => setForm({ ...form, saved: v })} />
        <input type="date" value={form.deadline}
               onChange={(e) => setForm({ ...form, deadline: e.target.value })} />
        <button type="submit">{t("createGoal")}</button>
      </form>
      <p className="money-note">{t("moneyInputNote").replace("{currency}", currency)}</p>
      {error && <p className="error">{error}</p>}
      {goals.map((g) => (
        <GoalCard key={g.id} g={g} onDelete={async () => {
          await api(`/goals/${g.id}`, { method: "DELETE" }); load();
        }} />
      ))}
      {!goals.length && <p>{t("noGoals")}</p>}
    </section>
  );
}

function PayslipPage() {
  const { t, money } = usePrefs();
  const { accounts } = useAccountsCategories();
  const [history, setHistory] = useState<Payslip[]>([]);
  const [preview, setPreview] = useState<PayslipPreview | null>(null);
  // Somente mes e conta sao editaveis. Valores, impostos e descontos
  // ficam exatamente como vieram do PDF, sem campos de edicao.
  const [form, setForm] = useState({ month: thisMonth(), account_id: 0 });
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<Payslip | null>(null);

  const load = () => api<Payslip[]>("/payslips").then(setHistory).catch(() => {});
  useEffect(() => { load(); }, []);

  async function upload(file: File) {
    setError(""); setMessage(""); setBusy(true);
    const formData = new FormData();
    formData.append("file", file);
    try {
      const data = await api<PayslipPreview>("/payslips/preview",
        { method: "POST", body: formData });
      setPreview(data);
      setForm({ month: data.month, account_id: 0 });
    } catch (err) { setError(err instanceof Error ? err.message : "Erro"); }
    finally { setBusy(false); }
  }

  const grossCents = preview?.gross_cents ?? 0;
  const netCents = preview?.net_cents ?? 0;
  const deductionsCents = preview?.deductions.reduce(
    (sum, d) => sum + d.amount_cents, 0) ?? 0;
  const balances = Math.abs(grossCents - deductionsCents - netCents) <= 1;

  async function save() {
    if (!preview) return;
    setError(""); setMessage(""); setBusy(true);
    try {
      const result = await api<Payslip>("/payslips", { method: "POST", body: JSON.stringify({
        month: form.month, currency: preview.currency,
        gross_cents: preview.gross_cents, net_cents: preview.net_cents,
        account_id: form.account_id || accounts[0]?.id || null,
        deductions: preview.deductions.map((d) => ({
          label: d.label, kind: d.kind, amount_cents: d.amount_cents,
          original_label: d.original_label ?? "",
          description: d.description ?? "" })),
        earnings: preview.earnings ?? [],
      })});
      setMessage(t("payslipSaved"));
      setSaved(result);
      setPreview(null);
      load();
    } catch (err) { setError(err instanceof Error ? err.message : "Erro"); }
    finally { setBusy(false); }
  }

  return (
    <section>
      <h2>{t("payslipTitle")}</h2>
      <p>{t("payslipText")}</p>
      <div className="row-form">
        <label>{t("payslipUpload")}{" "}
          <input type="file" accept="application/pdf" disabled={busy}
                 onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
        </label>
      </div>
      {message && <p className="ok">{message}</p>}
      {error && <p className="error">{error}</p>}
      {saved && !preview && (
        <div className="budget">
          <PayslipChart gross={saved.gross_cents} net={saved.net_cents}
            taxes={saved.taxes_cents}
            totalDeductions={saved.total_deductions_cents}
            currency={saved.currency} />
        </div>
      )}
      {preview && (
        <div className="budget">
          <h2>{t("payslipReview")}</h2>
          {preview.already_saved && <p className="ok">{t("payslipAlready")}</p>}
          {preview.warnings.map((w) => <p key={w} className="error">{w}</p>)}
          <div className="row-form">
            <label>{t("payslipMonth")}{" "}
              <input type="month" value={form.month}
                     onChange={(e) => setForm({ ...form, month: e.target.value })} />
            </label>
            <span className="readonly-field">{t("currency")}: <strong>{preview.currency}</strong></span>
            <label>{t("accountPh")}{" "}
              <select value={form.account_id || accounts[0]?.id || 0}
                      onChange={(e) => setForm({ ...form, account_id: Number(e.target.value) })}>
                {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>
            </label>
          </div>
          <p className="readonly-note">{t("payslipReadonly")}</p>
          {preview.earnings.length > 0 && (<>
            <h2>{t("payslipEarnings")}</h2>
            <table><tbody>
              {preview.earnings.map((e, idx) => (
                <tr key={idx}>
                  <td><strong>{e.label}</strong>
                    {e.description && <div className="muted">{e.description}</div>}
                  </td>
                  <td className="pos amount-cell">{money(e.amount_cents, preview.currency)}</td>
                </tr>
              ))}
            </tbody></table>
          </>)}
          <h2>{t("payslipDeductions")}</h2>
          <table>
            <thead><tr><th>{t("deductionLabel")}</th><th>{t("deductionKind")}</th>
              <th className="amount-cell">{t("amount")}</th></tr></thead>
            <tbody>
              {preview.deductions.map((d, idx) => (
                <tr key={idx}>
                  <td><strong>{d.label}</strong>
                    {d.original_label && d.original_label !== d.label &&
                      <div className="muted">{d.original_label}</div>}
                    {d.description && <div className="muted">{d.description}</div>}
                  </td>
                  <td>{d.kind}</td>
                  <td className="neg amount-cell">-{money(d.amount_cents, preview.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="cards">
            <div className="card"><span>{t("payslipGross")}</span>
              <strong>{money(grossCents, preview.currency)}</strong></div>
            <div className="card"><span>{t("payslipTotalDeductions")}</span>
              <strong className="neg">{money(deductionsCents, preview.currency)}</strong></div>
            <div className="card"><span>{t("payslipNet")}</span>
              <strong className="pos">{money(netCents, preview.currency)}</strong></div>
          </div>
          <p className={balances ? "ok" : "error"}>
            {balances ? t("payslipCheckOk") : t("payslipCheckBad")}</p>
          <button type="button" disabled={busy || netCents <= 0} onClick={save}>
            {t("payslipSave")}</button>
        </div>
      )}
      <PitTracker key={history.length} />
      <h2>{t("payslipHistory")}</h2>
      {history.map((p) => (
        <div key={p.id} className="budget">
          <div className="budget-head">
            <strong>{p.month}</strong>
            <span>{t("payslipNetMonthly")}:{" "}
              <strong className="pos">{money(p.net_cents, p.currency)}</strong></span>
          </div>
          <p className="muted">{t("payslipGross")} {money(p.gross_cents, p.currency)} ·{" "}
            {t("payslipTotalDeductions")} {money(p.total_deductions_cents, p.currency)}</p>
          <PayslipChart gross={p.gross_cents} net={p.net_cents}
            taxes={p.taxes_cents} totalDeductions={p.total_deductions_cents}
            currency={p.currency} />
          {(p.earnings?.length ?? 0) > 0 && (
            <table><tbody>
              {p.earnings!.map((e, idx) => (
                <tr key={`e${idx}`}>
                  <td><strong>{e.label}</strong>
                    {e.description && <div className="muted">{e.description}</div>}</td>
                  <td className="pos">{money(e.amount_cents, p.currency)}</td>
                </tr>
              ))}
              {p.deductions.map((d, idx) => (
                <tr key={`d${idx}`}>
                  <td><strong>{d.label}</strong>
                    {d.description && <div className="muted">{d.description}</div>}</td>
                  <td className="neg">-{money(d.amount_cents, p.currency)}</td>
                </tr>
              ))}
            </tbody></table>
          )}
          {p.deductions.length > 0 && (
            <Bars currency={p.currency} items={p.deductions.map((d) => ({
              label: d.label, value: d.amount_cents }))} />
          )}
          <p><button className="ghost" onClick={async () => {
            await api(`/payslips/${p.id}`, { method: "DELETE" }); load();
          }}>{t("delete")}</button></p>
        </div>
      ))}
      {!history.length && <p>{t("payslipNone")}</p>}
    </section>
  );
}
