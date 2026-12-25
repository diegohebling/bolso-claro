"""Extracao de holerite (payslip) em PDF por regras, sem IA paga.

Separa bruto, impostos/descontos detalhados e liquido nos formatos
polones (brutto/ZUS/PIT/netto/do wyplaty) e brasileiro
(vencimentos/INSS/IRRF/descontos/valor liquido). O PDF e processado
em memoria e descartado; o resultado vai para revisao editavel antes
de salvar, porque cada empresa monta o holerite de um jeito.
"""
import re
from datetime import date

from .categorize import normalize as _base_normalize
from .parser import extract_text


def normalize(text: str) -> str:
    """Normaliza e tambem letras polonesas que o NFKD nao decompoe
    (ł, ø, đ, ß). Sem isso, 'Do wypłaty' nunca casava com 'do wyplaty'
    e o holerite real ADP/ZUS RMUA voltava com bruto/liquido zerados."""
    text = _base_normalize(text)
    return (text.replace("ł", "l").replace("ø", "o")
            .replace("đ", "d").replace("ß", "ss"))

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

# Layout real ADP Polska / ZUS RMUA ("Pasek placowy"): tabela
# Skladnik placowy | Przychody (entradas, +) | Rozchody (descontos, -),
# linhas abreviadas, "Razem do netto" com os totais das duas colunas e
# "Do wyplaty przelewem" com o liquido. Abaixo vem a parte do empregador
# (Kwota skladek finansowana przez platnika), que NAO e desconto.
# (padroes, rotulo, tipo, descricao simples do que e o valor)
ADP_EARNINGS = [
    (["wynagr. zasadnicze", "wynagrodzenie zasadnicze"],
     "Salário base", "Salário base do mês (Wynagr. zasadnicze)."),
    (["shift allowance"],
     "Adicional de turno", "Adicional por turno/escala (Shift allowance)."),
    (["dodatkowy przychod"],
     "Renda adicional", "Valor adicional pago no mês (Dodatkowy przychód)."),
    (["medicover"],
     "Benefício Medicover (bruto)",
     "Plano de saúde pago pela empresa: entra no bruto e sai como desconto."),
    (["swiadcz. z fs", "swiadczenie z fs"],
     "Benefício social ZFŚS",
     "Benefício do fundo social, sem imposto (Świadcz. z FS nieopodat.)."),
    (["premia"], "Prêmio/bônus", "Prêmio ou bônus do mês."),
    (["dodatek"], "Adicional", "Adicional pago no mês."),
    (["nadgodziny"], "Horas extras", "Pagamento de horas extras."),
]
ADP_DEDUCTIONS = [
    (["zaliczka pod. doch", "zaliczka pod"],
     "Imposto de renda (PIT)", "imposto",
     "Adiantamento do imposto de renda (Zaliczka pod. doch.)."),
    (["ubezp. emerytalne", "emerytalne"],
     "ZUS aposentadoria (emerytalne)", "previdencia",
     "Previdência ZUS de aposentadoria, 9,76% (Ubezp. emerytalne)."),
    (["ubezp. rentowe", "rentowe"],
     "ZUS invalidez (rentowe)", "previdencia",
     "Previdência ZUS de invalidez, 1,50% (Ubezp. rentowe)."),
    (["ubezp. chorobowe", "chorobowe"],
     "ZUS doença (chorobowe)", "previdencia",
     "Seguro-doença ZUS, 2,45% (Ubezp. chorobowe)."),
    (["ubezp. zdrowotne", "zdrowotne"],
     "Saúde NFZ (zdrowotne)", "saude",
     "Contribuição de saúde NFZ, 9% (Ubezp. zdrowotne)."),
    (["medicover-ded.employee"],
     "Medicover (parte do funcionário)", "saude",
     "Parte do funcionário no plano Medicover."),
    (["medicover-deduction", "medicover"],
     "Desconto Medicover", "saude",
     "Desconto do benefício Medicover que entrou no bruto."),
    (["potr. jednorazowe", "potracenie jednorazowe"],
     "Desconto único", "outros",
     "Desconto único do mês (Potr. jednorazowe)."),
    (["zfss", "sw.rzecz"],
     "Benefício social ZFŚS (desconto)", "beneficio",
     "Desconto do benefício social ZFŚS recebido no mês."),
    (["ppk"], "PPK (poupança do trabalhador)", "poupanca",
     "Poupança do trabalhador PPK."),
]
# Linhas informativas da tabela ADP que nao sao dinheiro do mes:
# custo de obtencao de renda (base do imposto) e aliquota.
ADP_INFO_SKIP = ("koszt uzyskania", "stawka proc")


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
    # ADP: "Pasek placowy za okres: od 01/10/2026 do 31/10/2026"
    match = re.search(r"za okres[^\n]*?od\s+\d{1,2}/(\d{1,2})/(\d{4})",
                      text_norm)
    if match and 1 <= int(match.group(1)) <= 12:
        return f"{int(match.group(2)):04d}-{int(match.group(1)):02d}"
    # ADP rodape: "Okres rozliczeniowy: 102026" (MMYYYY)
    match = re.search(r"okres rozliczeniowy[^0-9]*(\d{2})(\d{4})", text_norm)
    if match and 1 <= int(match.group(1)) <= 12:
        return f"{int(match.group(2)):04d}-{int(match.group(1)):02d}"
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


def _first_amount(line: str):
    """Primeiro valor monetario da linha e onde ele comeca.

    Na tabela ADP a rubrica vem antes das datas/horas/%: o valor da
    coluna Przychody/Rozchody e o primeiro numero da linha."""
    for match in MONEY_RE.finditer(line):
        start = match.start()
        if start > 0 and (line[start - 1].isdigit() or line[start - 1] in "-/"):
            continue
        return _amount_cents(match.group(1), match.group(2)), start
    return None, None


def _parse_adp_table(text: str, today: date) -> dict | None:
    """Holerite ADP Polska / ZUS RMUA, generico para qualquer pessoa
    com esse layout. Retorna None se nao for esse formato."""
    text_norm = normalize(text)
    if "skladnik placowy" not in text_norm or "przychody" not in text_norm:
        return None
    gross = net = total_deductions = None
    deductions, earnings, warnings = [], [], []
    in_table = informational = False
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue
        norm = normalize(line)
        if "skladnik placowy" in norm and "przychody" in norm:
            in_table = True
            continue
        if not in_table:
            continue
        if "kwota skladek finansowana" in norm:
            break  # parte do empregador: nao e desconto do funcionario
        if "skladniki informacyjne" in norm:
            informational = True
            continue
        if norm.startswith("razem do netto"):
            amounts = _line_amounts(line)
            if amounts:
                gross = abs(amounts[0])
            if len(amounts) > 1:
                total_deductions = abs(amounts[1])
            continue
        if "do wyplaty" in norm:
            amount, _ = _first_amount(line)
            if amount:
                net = abs(amount)
            continue
        if any(skip in norm for skip in ADP_INFO_SKIP):
            continue
        amount, start = _first_amount(line)
        if not amount:
            continue
        original = line[:start].strip(" :-") or line
        if amount > 0:
            label, description = original, f"Entrada do holerite: {original}."
            for patterns, lab, desc in ADP_EARNINGS:
                if any(pat in norm for pat in patterns):
                    label, description = lab, desc
                    break
            earnings.append({"label": label, "original_label": original,
                             "description": description,
                             "amount_cents": amount})
        else:
            label, kind = original, "outros"
            description = f"Desconto do holerite: {original}."
            for patterns, lab, knd, desc in ADP_DEDUCTIONS:
                if any(pat in norm for pat in patterns):
                    label, kind, description = lab, knd, desc
                    break
            deductions.append({"label": label, "kind": kind,
                               "original_label": original,
                               "description": description,
                               "amount_cents": abs(amount)})
    if gross is None and earnings:
        gross = sum(e["amount_cents"] for e in earnings)
    detailed = sum(d["amount_cents"] for d in deductions)
    if total_deductions is None:
        total_deductions = detailed
    if net is None and gross is not None:
        net = gross - total_deductions
    if gross is not None and net is not None and gross - total_deductions != net:
        warnings.append("Bruto menos descontos não fecha exatamente com o "
                        "líquido. Confira os valores na revisão.")
    if detailed != total_deductions:
        warnings.append("A soma dos descontos detalhados difere do total "
                        "do holerite. Confira na revisão.")
    month = _detect_month(text_norm)
    if month is None:
        month = today.strftime("%Y-%m")
        warnings.append("Não encontrei o mês de referência. "
                        "Confirme o mês na revisão.")
    return {
        "month": month,
        "currency": _detect_currency(text, text_norm),
        "gross_cents": gross or 0,
        "net_cents": net or 0,
        "total_deductions_cents": total_deductions,
        "deductions": deductions,
        "earnings": earnings,
        "warnings": warnings,
        "layout": "adp_zus_rmua",
    }



def parse_payslip_text(text: str, today: date | None = None) -> dict:
    today = today or date.today()
    adp = _parse_adp_table(text, today)
    if adp is not None:
        return adp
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
