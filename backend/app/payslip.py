"""Extracao de holerite (payslip) em PDF por regras, sem IA paga.

Separa bruto, impostos/descontos detalhados e liquido nos formatos
polones (brutto/ZUS/PIT/netto/do wyplaty) e brasileiro
(vencimentos/INSS/IRRF/descontos/valor liquido). O PDF e processado
em memoria e descartado; o resultado vai para revisao editavel antes
de salvar, porque cada empresa monta o holerite de um jeito.
"""
import re
from datetime import date

from .categorize import normalize
from .parser import extract_text

# Valor monetario com centavos: 11 000,00 / 5.000,00 / 1234.56 / -550,00
# Ignora percentuais (9,76%) e datas.
MONEY_RE = re.compile(
    r"([+-]?)\s*(\d{1,3}(?:[ .]\d{3})*(?:[.,]\d{2})|\d+[.,]\d{2})(?!\s*%)"
    r"\s*(PLN|EUR|USD|BRL|R\$|zl|zł|€|\$)?",
    re.IGNORECASE,
)

MONTH_NAMES = {
    # PT
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5,
    "junho": 6, "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10,
    "novembro": 11, "dezembro": 12,
    # PL (nominativo e genitivo, sem acentos)
    "styczen": 1, "stycznia": 1, "luty": 2, "lutego": 2, "marzec": 3,
    "marca": 3, "kwiecien": 4, "kwietnia": 4, "maj": 5, "maja": 5,
    "czerwiec": 6, "czerwca": 6, "lipiec": 7, "lipca": 7,
    "sierpien": 8, "sierpnia": 8, "wrzesien": 9, "wrzesnia": 9,
    "pazdziernik": 10, "pazdziernika": 10, "listopad": 11,
    "listopada": 11, "grudzien": 12, "grudnia": 12,
    # EN
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5,
    "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
}

# (padroes no texto normalizado, rotulo canonico, tipo)
DEDUCTION_RULES = [
    (["skladka emerytalna", "emerytalna"], "ZUS emerytalna (aposentadoria)", "previdencia"),
    (["skladka rentowa", "rentowa"], "ZUS rentowa (invalidez)", "previdencia"),
    (["skladka chorobowa", "chorobowa"], "ZUS chorobowa (doença)", "previdencia"),
    (["skladki zus", "skladka zus", "zus"], "ZUS (previdência)", "previdencia"),
    (["skladka zdrowotna", "zdrowotna", "nfz"], "Saúde (NFZ)", "saude"),
    (["zaliczka na podatek", "podatek dochodowy", "pit-4", "pit "],
     "Imposto de renda (PIT)", "imposto"),
    (["ppk"], "PPK (poupança do trabalhador)", "poupanca"),
    (["inss"], "INSS", "previdencia"),
    (["irrf", "imposto de renda"], "Imposto de renda (IRRF)", "imposto"),
    (["vale transporte", "transporte"], "Vale-transporte", "beneficio"),
    (["vale refeicao", "vale alimentacao", "refeicao", "alimentacao"],
     "Vale-refeição/alimentação", "beneficio"),
    (["plano de saude", "assistencia medica", "opieka medyczna", "medicover"],
     "Plano de saúde", "saude"),
    (["sindicato", "zwiazek zawodowy"], "Sindicato", "outros"),
    (["emprestimo", "pozyczka", "rata kredytu"], "Empréstimo", "outros"),
    (["pensao", "alimenty"], "Pensão", "outros"),
    (["multisport", "karta sportowa"], "Benefício esporte", "beneficio"),
    (["ubezpieczenie"], "Seguro", "outros"),
    (["seguro"], "Seguro", "outros"),
]

GROSS_PATTERNS = [
    "wynagrodzenie brutto", "placa brutto", "razem brutto", "przychod brutto",
    "total brutto", "brutto razem", "total de vencimentos", "total vencimentos",
    "salario bruto", "total de proventos", "total proventos",
    "remuneracao bruta", "gross pay", "total gross",
]
NET_PATTERNS = [
    "do wyplaty", "wynagrodzenie netto", "placa netto", "kwota netto",
    "netto do wyplaty", "valor liquido", "liquido a receber",
    "total liquido", "salario liquido", "net pay", "total net",
]
TOTAL_DEDUCTION_PATTERNS = [
    "razem potracenia", "suma potracen", "potracenia razem",
    "total de descontos", "total descontos", "total deductions",
]
EARNING_PATTERNS = [
    ("wynagrodzenie zasadnicze", "Salário base"),
    ("placa zasadnicza", "Salário base"),
    ("salario base", "Salário base"),
    ("premia", "Prêmio/bônus"),
    ("bonus", "Bônus"),
    ("dodatek", "Adicional"),
    ("nadgodziny", "Horas extras"),
    ("horas extras", "Horas extras"),
    ("adicional", "Adicional"),
    ("comissao", "Comissão"),
    ("proventos", "Proventos"),
]


def _amount_cents(sign: str, raw: str) -> int:
    cleaned = raw.replace(" ", "")
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    cents = round(float(cleaned) * 100)
    return -cents if sign == "-" else cents


def _line_amounts(line: str) -> list[int]:
    amounts = []
    for match in MONEY_RE.finditer(line):
        # Evita capturar pedacos de datas (2026-12-01) ou codigos.
        start = match.start()
        if start > 0 and (line[start - 1].isdigit() or line[start - 1] in "-/"):
            continue
        amounts.append(_amount_cents(match.group(1), match.group(2)))
    return amounts


def _detect_month(text_norm: str) -> str | None:
    # Competencia/referencia/okres perto de MM/AAAA ou AAAA-MM
    for match in re.finditer(
            r"(competencia|referencia|okres|miesiac|period|za miesiac|"
            r"mes de referencia)[^\n]{0,30}?(\d{1,2})[./-](\d{4})", text_norm):
        month, year = int(match.group(2)), int(match.group(3))
        if 1 <= month <= 12:
            return f"{year:04d}-{month:02d}"
    for match in re.finditer(r"\b(\d{4})-(\d{1,2})\b", text_norm):
        year, month = int(match.group(1)), int(match.group(2))
        if 1 <= month <= 12:
            return f"{year:04d}-{month:02d}"
    for match in re.finditer(r"\b(\d{1,2})[./](\d{4})\b", text_norm):
        month, year = int(match.group(1)), int(match.group(2))
        if 1 <= month <= 12:
            return f"{year:04d}-{month:02d}"
    # Nome do mes + ano: "grudzien 2026", "dezembro de 2026"
    for name, month in MONTH_NAMES.items():
        match = re.search(rf"\b{name}\b[^\n]{{0,12}}?(\d{{4}})", text_norm)
        if match:
            return f"{int(match.group(1)):04d}-{month:02d}"
    return None


def _detect_currency(text: str, text_norm: str) -> str:
    if "r$" in text_norm or "brl" in text_norm:
        return "BRL"
    if "pln" in text_norm or "zł" in text or " zl" in text_norm:
        return "PLN"
    if "€" in text or "eur" in text_norm:
        return "EUR"
    if "usd" in text_norm:
        return "USD"
    polish = any(w in text_norm for w in
                 ("wynagrodzenie", "skladka", "potracenia", "wyplaty"))
    brazilian = any(w in text_norm for w in
                    ("holerite", "vencimentos", "inss", "irrf", "liquido"))
    if brazilian and not polish:
        return "BRL"
    return "PLN"


def parse_payslip_text(text: str, today: date | None = None) -> dict:
    today = today or date.today()
    text_norm = normalize(text)
    gross = net = total_deductions = None
    deductions: list[dict] = []
    earnings: list[dict] = []
    seen_deductions: set[tuple[str, int]] = set()
    seen_earnings: set[tuple[str, int]] = set()

    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue
        norm = normalize(line)
        amounts = _line_amounts(line)
        if not amounts:
            continue
        # Holerite costuma trazer base/percentual antes; o valor da
        # rubrica e o ultimo numero da linha.
        value = abs(amounts[-1])
        if value == 0:
            continue

        if any(p in norm for p in NET_PATTERNS):
            # "do wyplaty" as vezes vem com data; fica o maior valor
            # liquido plausivel da linha.
            net = value if net is None else max(net, value)
            continue
        if any(p in norm for p in TOTAL_DEDUCTION_PATTERNS):
            total_deductions = value
            continue
        if any(p in norm for p in GROSS_PATTERNS):
            gross = value if gross is None else max(gross, value)
            continue
        # FGTS e deposito do empregador, nao desconto do trabalhador.
        if "fgts" in norm:
            continue

        matched = False
        for patterns, label, kind in DEDUCTION_RULES:
            if any(p in norm for p in patterns):
                key = (label, value)
                if key not in seen_deductions:
                    seen_deductions.add(key)
                    deductions.append({"label": label, "kind": kind,
                                       "amount_cents": value})
                matched = True
                break
        if matched:
            continue
        if "potracen" in norm or "desconto" in norm:
            label = re.sub(r"[\d\s.,%+-]+$", "", line).strip(" :-") or "Outros descontos"
            key = (label, value)
            if key not in seen_deductions:
                seen_deductions.add(key)
                deductions.append({"label": label[:80], "kind": "outros",
                                   "amount_cents": value})
            continue
        for pattern, label in EARNING_PATTERNS:
            if pattern in norm:
                key = (label, value)
                if key not in seen_earnings:
                    seen_earnings.add(key)
                    earnings.append({"label": label, "amount_cents": value})
                break

    warnings = []
    detailed_sum = sum(d["amount_cents"] for d in deductions)
    if gross is None and earnings:
        gross = sum(e["amount_cents"] for e in earnings)
    if gross is None and net is not None:
        gross = net + (total_deductions or detailed_sum)
    if net is None and gross is not None:
        net = gross - (total_deductions or detailed_sum)
    if total_deductions is None and gross is not None and net is not None:
        total_deductions = max(gross - net, 0)
    if total_deductions is None:
        total_deductions = detailed_sum
    # Fecha a conta: diferenca entre total e detalhe vira outros descontos.
    difference = total_deductions - detailed_sum
    if difference > 1:
        deductions.append({"label": "Outros descontos", "kind": "outros",
                           "amount_cents": difference})
        detailed_sum += difference
    elif difference < -1:
        warnings.append("A soma dos descontos detalhados passou do total "
                        "do holerite. Confira na revisão.")
    if gross is not None and net is not None and gross - total_deductions != net:
        warnings.append("Bruto menos descontos não fecha exatamente com o "
                        "líquido. Confira os valores na revisão.")
    if gross is None:
        warnings.append("Não encontrei o salário bruto. Preencha na revisão.")
        gross = 0
    if net is None or net <= 0:
        warnings.append("Não encontrei o salário líquido. Preencha na revisão.")
        net = max(net or 0, 0)
    if not deductions:
        warnings.append("Não reconheci os descontos deste holerite. "
                        "Adicione na revisão.")

    month = _detect_month(text_norm)
    if month is None:
        month = today.strftime("%Y-%m")
        warnings.append("Não encontrei o mês de referência. "
                        "Confirme o mês na revisão.")

    return {
        "month": month,
        "currency": _detect_currency(text, text_norm),
        "gross_cents": gross,
        "net_cents": net,
        "total_deductions_cents": total_deductions,
        "deductions": deductions,
        "earnings": earnings,
        "warnings": warnings,
    }


def parse_payslip_pdf(pdf_bytes: bytes) -> dict:
    return parse_payslip_text(extract_text(pdf_bytes))
