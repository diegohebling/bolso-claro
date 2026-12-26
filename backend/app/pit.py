"""Acompanhamento do limite do PIT (faixa de 32%) a partir dos holerites.

Base mensal estimada = bruto - ZUS do funcionario - custos de trabalho
(250 zl/mes, quando aplicavel). O limite de 120.000 zl e sobre a base
acumulada no ano, nao sobre o bruto. Acima dele, o PIT sobe de 12% para
32%; o custo extra da faixa e 20% sobre o excedente.
"""
import json
import math

PIT_LIMIT_CENTS = 120_000_00
WORK_COSTS_CENTS = 250_00
ZUS_EMPLOYEE_RATE = 0.1371  # emerytalne 9,76 + rentowe 1,50 + chorobowe 2,45
NEAR_PERCENT = 80.0


def _zus_cents(payslip) -> tuple[int, bool]:
    """ZUS do funcionario: soma das rubricas 'previdencia' do holerite.

    Sem rubricas detalhadas, estima 13,71% do bruto (marcado estimado)."""
    try:
        deductions = json.loads(payslip.deductions_json or "[]")
    except (ValueError, TypeError):
        deductions = []
    zus = sum(int(d.get("amount_cents") or 0) for d in deductions
              if d.get("kind") == "previdencia")
    if zus > 0:
        return zus, False
    if payslip.gross_cents > 0:
        return round(payslip.gross_cents * ZUS_EMPLOYEE_RATE), True
    return 0, False


def _add_months(month: str, count: int) -> str:
    year, mon = int(month[:4]), int(month[5:7])
    total = year * 12 + (mon - 1) + count
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def pit_tracking(payslips) -> dict:
    """Resumo por ano (so holerites em PLN; PIT e imposto polones)."""
    by_year: dict[int, list] = {}
    for p in payslips:
        if (p.currency or "PLN") != "PLN" or len(p.month or "") != 7:
            continue
        by_year.setdefault(int(p.month[:4]), []).append(p)

    years = []
    for year in sorted(by_year):
        rows = sorted(by_year[year], key=lambda p: p.month)
        months = []
        accumulated = 0
        crossing_month = None
        for p in rows:
            zus, estimated = _zus_cents(p)
            costs = WORK_COSTS_CENTS if p.gross_cents > 0 else 0
            base = max(p.gross_cents - zus - costs, 0)
            accumulated += base
            if crossing_month is None and accumulated > PIT_LIMIT_CENTS:
                crossing_month = p.month
            months.append({
                "month": p.month,
                "gross_cents": p.gross_cents,
                "zus_cents": zus,
                "zus_estimated": estimated,
                "costs_cents": costs,
                "base_cents": base,
                "accumulated_cents": accumulated,
            })
        count = len(months)
        avg_base = round(accumulated / count) if count else 0
        remaining = max(PIT_LIMIT_CENTS - accumulated, 0)
        excess = max(accumulated - PIT_LIMIT_CENTS, 0)
        last_month = months[-1]["month"] if months else f"{year}-01"
        months_left_in_year = 12 - int(last_month[5:7])
        projected_year_end = accumulated + avg_base * months_left_in_year
        projected_excess = max(projected_year_end - PIT_LIMIT_CENTS, 0)
        if crossing_month is None and avg_base > 0 and remaining > 0:
            needed = math.ceil(remaining / avg_base)
            if needed <= 120:
                crossing_month = _add_months(last_month, needed)
        percent = round(accumulated / PIT_LIMIT_CENTS * 100, 1)
        if excess > 0:
            status = "over"
        elif percent >= NEAR_PERCENT or (
                crossing_month and crossing_month[:4] == str(year)
                and remaining <= 3 * avg_base):
            status = "near"
        else:
            status = "ok"
        years.append({
            "year": year,
            "currency": "PLN",
            "limit_cents": PIT_LIMIT_CENTS,
            "accumulated_cents": accumulated,
            "remaining_cents": remaining,
            "excess_cents": excess,
            "percent": percent,
            "status": status,
            "months": months,
            "months_count": count,
            "avg_base_cents": avg_base,
            "last_month": last_month,
            "projected_year_end_cents": projected_year_end,
            "projected_excess_cents": projected_excess,
            # Custo extra da faixa de 32% vs tudo a 12%: 20% do excedente.
            "extra_cost_cents": round(excess * 0.20),
            "projected_extra_cost_cents": round(projected_excess * 0.20),
            "crossing_month": crossing_month,
            "crossing_within_year": bool(
                crossing_month and crossing_month[:4] == str(year)),
        })
    return {"limit_cents": PIT_LIMIT_CENTS, "years": years}
