const BASE = "/api";

let memoryToken: string | null = null;
export function getToken(): string | null {
  try { return localStorage.getItem("bolso_token") || memoryToken; }
  catch { return memoryToken; }
}
export function setToken(token: string) {
  memoryToken = token;
  try { localStorage.setItem("bolso_token", token); } catch { /* webview sem storage */ }
}
export function clearToken() {
  memoryToken = null;
  try { localStorage.removeItem("bolso_token"); } catch { /* idem */ }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { ...(options.headers as Record<string, string>) };
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      ...options, headers,
      signal: options.signal ?? AbortSignal.timeout(90000),
    });
  } catch {
    throw new Error("Não consegui falar com o servidor. Ele pode estar acordando " +
      "(plano gratuito leva até 1 minuto). Aguarde e toque de novo.");
  }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d: { msg?: string }) => d.msg || "").filter(Boolean).join("; ")
      : data.detail;
    throw new Error(detail || `Erro ${res.status}. Tente de novo.`);
  }
  return res.json() as Promise<T>;
}

export const fmt = (cents: number, currency = "PLN") =>
  (cents / 100).toLocaleString("pt-BR", { style: "currency", currency });

export interface Rates {
  base: string;
  rates: Record<string, number>; // unidades da moeda por 1 PLN (PLN = 1)
  date: string | null;           // data da cotacao na fonte
  source: string;
  table?: string | null;         // ex.: tabela NBP 249/A/NBP/2026
  fetched_at?: string | null;    // instante da consulta (ISO, UTC)
  fallback: boolean;
}

/** Converte centavos da moeda original para a moeda de exibicao (BRL/USD/EUR).
 *  Dados guardados nao mudam; e so exibicao pela cotacao atual. */
export function convertCents(
  cents: number, fromCurrency: string, toCurrency: string,
  rates: Record<string, number> | null,
): number {
  if (!rates || fromCurrency === toCurrency) return cents;
  const perPln = (cur: string) => (cur === "PLN" ? 1 : rates[cur]);
  const from = perPln(fromCurrency);
  const to = perPln(toCurrency);
  if (!from || !to) return cents;
  return Math.round((cents / from) * to);
}

export function fmtMoney(
  cents: number, fromCurrency: string, toCurrency: string,
  rates: Record<string, number> | null, locale: string,
): string {
  const converted = convertCents(cents, fromCurrency, toCurrency, rates);
  return (converted / 100).toLocaleString(locale, {
    style: "currency", currency: toCurrency,
  });
}

export const toCents = (value: string) =>
  Math.round(parseFloat(value.replace(/\./g, "").replace(",", ".")) * 100) || 0;

/** Mascara de moeda pt-BR ao digitar: so numeros viram valor inteiro
 *  agrupado com ponto e centavos com virgula. Ex.: digitar 100000
 *  mostra 100.000,00 (cem mil, nao mil). Para centavos, digite a
 *  virgula e os centavos: 123,45. */
export function maskMoneyInput(value: string): string {
  const cleaned = value.replace(/[^\d,]/g, "");
  if (!cleaned) return "";
  const comma = cleaned.indexOf(",");
  const intDigits = (comma === -1 ? cleaned : cleaned.slice(0, comma))
    .replace(/^0+(?=\d)/, "");
  const decDigits = comma === -1
    ? "00"
    : cleaned.slice(comma + 1).replace(/,/g, "").slice(0, 2).padEnd(2, "0");
  const grouped = (intDigits || "0").replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${grouped},${decDigits}`;
}

export const CURRENCY_SYMBOLS: Record<string, string> = {
  BRL: "R$", USD: "$", EUR: "€", PLN: "zł",
};

/** Converte centavos digitados na moeda de exibicao para a moeda
 *  guardada (PLN, ou a moeda da conta). Retorna null se a cotacao
 *  ainda nao chegou, para nunca salvar valor sem converter. */
export function convertInputCents(
  cents: number, fromCurrency: string, toCurrency: string,
  rates: Record<string, number> | null,
): number | null {
  if (fromCurrency === toCurrency) return cents;
  if (!rates) return null;
  const perPln = (cur: string) => (cur === "PLN" ? 1 : rates[cur]);
  const from = perPln(fromCurrency);
  const to = perPln(toCurrency);
  if (!from || !to) return null;
  return Math.round((cents / from) * to);
}

export interface Account { id: number; name: string; kind: string; currency: string; balance_cents: number }
export interface Category { id: number; name: string; kind: string }
export interface Transaction {
  id: number; account_id: number; to_account_id: number | null; category_id: number | null;
  kind: string; amount_cents: number; date: string; description: string; source: string;
}
export interface PayslipDeduction {
  label: string; kind: string; amount_cents: number;
  original_label?: string; description?: string;
}
export interface PayslipEarning {
  label: string; amount_cents: number;
  original_label?: string; description?: string;
}
export interface Payslip {
  id: number; month: string; currency: string;
  gross_cents: number; total_deductions_cents: number; net_cents: number;
  deductions: PayslipDeduction[]; earnings?: PayslipEarning[];
  taxes_cents: number;
  account_id: number | null; transaction_id: number | null;
  difference_cents: number;
}
export interface PayslipPreview {
  month: string; currency: string;
  gross_cents: number; net_cents: number; total_deductions_cents: number;
  deductions: PayslipDeduction[];
  earnings: PayslipEarning[];
  warnings: string[]; already_saved: boolean;
}
export interface PitYear {
  year: number; currency: string; limit_cents: number;
  accumulated_cents: number; remaining_cents: number; excess_cents: number;
  percent: number; status: "ok" | "near" | "over";
  months: { month: string; gross_cents: number; zus_cents: number;
            zus_estimated: boolean; costs_cents: number; base_cents: number;
            accumulated_cents: number }[];
  months_count: number; avg_base_cents: number; last_month: string;
  projected_year_end_cents: number; projected_excess_cents: number;
  extra_cost_cents: number; projected_extra_cost_cents: number;
  crossing_month: string | null; crossing_within_year: boolean;
}
export interface PitTracking { limit_cents: number; years: PitYear[] }
export interface FixedExpense {
  id: number; name: string; amount_cents: number; currency: string;
}
export interface SimpleGoal {
  id: number; name: string; target_cents: number; saved_cents: number;
  goal_saved_cents: number; account_saved_cents: number;
  remaining_cents: number; currency: string; progress_percent: number;
  monthly_allocation_cents: number; months_to_goal: number | null;
  estimated_date: string | null;
}
export interface SimplePlan {
  currency: string;
  net_salary_cents: number;
  net_salary_source: "manual" | "holerite" | "nenhum";
  net_salary_month: string | null;
  manual_net_salary_cents: number | null;
  fixed_expenses: FixedExpense[];
  fixed_total_cents: number;
  leftover_cents: number;
  saved_balance_cents: number;
  goals: SimpleGoal[];
}
export interface Dashboard {
  month: string;
  monthly_net: { month: string; net_cents: number; currency: string }[];
  pit: PitTracking;
  simple_plan: SimplePlan;
  income_cents: number; expense_cents: number; result_cents: number;
  projected_expense_cents: number; projected_result_cents: number;
  daily_average_expense_cents: number; savings_rate_percent: number | null;
  by_category: { category: string; amount_cents: number }[];
  daily_expense: { date: string; amount_cents: number }[];
  accounts: { id: number; name: string; currency: string; balance_cents: number }[];
}
export interface Budget {
  id: number; category_id: number; category: string;
  monthly_limit_cents: number; spent_cents: number; percent: number | null;
}
export interface Goal {
  id: number; name: string; target_cents: number; saved_cents: number;
  goal_saved_cents: number; account_saved_cents: number;
  remaining_cents: number; deadline: string | null; currency: string;
  progress_percent: number; months_left: number | null; monthly_needed_cents: number | null;
  pace_months_sampled: number; avg_income_cents: number | null;
  avg_expense_cents: number | null; monthly_net_cents: number | null;
  months_to_year_end: number; projected_saved_year_end_cents: number | null;
  months_to_goal_at_pace: number | null; estimated_purchase_date: string | null;
  on_track_for_deadline: boolean | null;
}
export interface ImportItem {
  date: string; description: string; kind: string; amount_cents: number;
  category_id: number | null; category_name: string | null; duplicate: boolean;
}

export async function download(path: string, filename: string) {
  const token = getToken();
  const res = await fetch(`${BASE}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) throw new Error(`Erro ${res.status} ao exportar`);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url; a.download = filename; a.click();
  URL.revokeObjectURL(url);
}
