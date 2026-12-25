"""Extracao de transacoes de extrato PDF, sem IA paga.

Parser generico: procura linhas com data + descricao + valor. Cobre formatos
comuns de bancos poloneses (PKO BP, mBank, ING PL) e brasileiros:
  2026-12-01 BIEDRONKA KRAKOW -123,45
  01.12.2026 Przelew wynagrodzenie 7 700,00
  01/12/2026 PAGAMENTO BOLETO -250.00
O PDF e processado em memoria e descartado; so as transacoes sao guardadas.
Parser especifico por banco entra depois, com um extrato real de exemplo.
"""
import hashlib
import io
import re
from datetime import date

DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2}|\d{2}[./-]\d{2}[./-]\d{4})")
# Valor no fim da linha: -1 234,56 / 1234.56 / +7 700,00, com moeda opcional
AMOUNT_RE = re.compile(
    r"([+-]?)\s*(\d{1,3}(?:[ .]\d{3})*(?:[.,]\d{2})|\d+[.,]\d{2})\s*(PLN|EUR|BRL|R\$|zl|zł)?\s*$",
    re.IGNORECASE,
)


def extract_text(pdf_bytes: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def parse_date(raw: str) -> date | None:
    raw = raw.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            y, m, d = raw.split("-")
        else:
            d, m, y = re.split(r"[./-]", raw)
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


def parse_amount(sign: str, raw: str) -> int:
    """Converte '1 234,56' ou '1234.56' para centavos com sinal."""
    cleaned = raw.replace(" ", "")
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    cents = round(float(cleaned) * 100)
    return -cents if sign == "-" else cents


def dedupe_hash(tx_date: date, amount_cents: int, description: str) -> str:
    key = f"{tx_date.isoformat()}|{amount_cents}|{description.strip().lower()}"
    return hashlib.sha256(key.encode()).hexdigest()


def parse_statement_text(text: str) -> list[dict]:
    transactions = []
    for line in text.splitlines():
        line = " ".join(line.split())
        date_match = DATE_RE.search(line)
        amount_match = AMOUNT_RE.search(line)
        if not date_match or not amount_match:
            continue
        tx_date = parse_date(date_match.group(1))
        if tx_date is None:
            continue
        signed_cents = parse_amount(amount_match.group(1), amount_match.group(2))
        if signed_cents == 0:
            continue
        description = line[date_match.end():amount_match.start()].strip(" -|")
        # Remove uma segunda data (data de lancamento) do inicio da descricao
        description = DATE_RE.sub("", description, count=1).strip(" -|")
        if not description:
            description = "Transação importada"
        transactions.append({
            "date": tx_date,
            "description": description[:255],
            "kind": "entrada" if signed_cents > 0 else "saida",
            "amount_cents": abs(signed_cents),
            "dedupe_hash": dedupe_hash(tx_date, signed_cents, description),
        })
    return transactions


def parse_pdf(pdf_bytes: bytes) -> list[dict]:
    return parse_statement_text(extract_text(pdf_bytes))
