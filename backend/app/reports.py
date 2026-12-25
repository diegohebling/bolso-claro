"""Relatorios extraiveis: Excel (.xlsx) e PDF do periodo.

Dados ja agrupados pelo chamador: totais por categoria, soma por dia e
lancamentos. Valores em centavos; nas planilhas viram numero com 2 casas.
"""
import io


def _money(cents: int) -> float:
    return round(cents / 100, 2)


def build_xlsx(month: str, summary: dict, by_category: list[dict],
               daily: list[dict], transactions: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="0D2536")
    money_fmt = '#,##0.00'

    def sheet(title, headers, rows, widths):
        ws = wb.create_sheet(title)
        ws.append(headers)
        for cell in ws[1]:
            cell.font = head_font
            cell.fill = head_fill
        for row in rows:
            ws.append(row)
        for i, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = width
        ws.freeze_panes = "A2"
        return ws

    ws = wb.active
    ws.title = "Resumo"
    ws.append([f"Bolso Claro — resumo de {month}"])
    ws["A1"].font = Font(bold=True, size=14, color="0D2536")
    for label, cents in [
        ("Entradas", summary["income_cents"]),
        ("Saídas", summary["expense_cents"]),
        ("Resultado", summary["result_cents"]),
    ]:
        ws.append([label, _money(cents)])
        ws.cell(row=ws.max_row, column=2).number_format = money_fmt
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 18

    ws = sheet("Gastos por categoria", ["Categoria", "Total"],
               [[c["category"], _money(c["amount_cents"])] for c in by_category]
               + [["TOTAL", _money(sum(c["amount_cents"] for c in by_category))]],
               [32, 18])
    for row in ws.iter_rows(min_row=2, min_col=2, max_col=2):
        row[0].number_format = money_fmt

    ws = sheet("Soma por dia", ["Dia", "Entradas", "Saídas", "Resultado"],
               [[d["date"], _money(d["income_cents"]), _money(d["expense_cents"]),
                 _money(d["income_cents"] - d["expense_cents"])] for d in daily],
               [14, 16, 16, 16])
    for row in ws.iter_rows(min_row=2, min_col=2, max_col=4):
        for cell in row:
            cell.number_format = money_fmt

    ws = sheet("Lançamentos", ["Data", "Tipo", "Descrição", "Categoria", "Conta", "Valor"],
               [[t["date"], t["kind"], t["description"], t["category"] or "",
                 t["account"], _money(t["signed_cents"])] for t in transactions],
               [12, 14, 42, 20, 20, 16])
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=6):
        row[0].number_format = money_fmt

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def build_pdf(month: str, summary: dict, by_category: list[dict],
              daily: list[dict], transactions: list[dict]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    def fmt(cents: int) -> str:
        return f"{cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4,
                            leftMargin=16 * mm, rightMargin=16 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"Bolso Claro {month}")
    styles = getSampleStyleSheet()
    story = [Paragraph(f"Bolso Claro — relatório de {month}", styles["Title"]),
             Spacer(1, 4 * mm),
             Paragraph(f"Entradas: {fmt(summary['income_cents'])} &nbsp;|&nbsp; "
                       f"Saídas: {fmt(summary['expense_cents'])} &nbsp;|&nbsp; "
                       f"Resultado: {fmt(summary['result_cents'])}", styles["Normal"]),
             Spacer(1, 6 * mm)]

    def table(title, headers, rows, widths):
        story.append(Paragraph(title, styles["Heading2"]))
        data = [headers] + rows
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0D2536")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D8E0E7")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#F4F8FA")]),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(t)
        story.append(Spacer(1, 6 * mm))

    table("Gastos por categoria", ["Categoria", "Total"],
          [[c["category"], fmt(c["amount_cents"])] for c in by_category]
          + [["TOTAL", fmt(sum(c["amount_cents"] for c in by_category))]],
          [110 * mm, 40 * mm])
    table("Soma por dia", ["Dia", "Entradas", "Saídas", "Resultado"],
          [[d["date"], fmt(d["income_cents"]), fmt(d["expense_cents"]),
            fmt(d["income_cents"] - d["expense_cents"])] for d in daily],
          [35 * mm, 38 * mm, 38 * mm, 39 * mm])
    table("Lançamentos", ["Data", "Descrição", "Categoria", "Valor"],
          [[t["date"], (t["description"] or "")[:48], t["category"] or "",
            fmt(t["signed_cents"])] for t in transactions],
          [25 * mm, 70 * mm, 32 * mm, 28 * mm])
    story.append(Paragraph(
        "Ferramenta de organização financeira. Não é banco nem aconselhamento financeiro.",
        styles["Normal"]))
    doc.build(story)
    return buffer.getvalue()
