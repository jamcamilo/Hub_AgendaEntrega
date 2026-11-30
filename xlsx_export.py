"""Gera planilha Excel (.xlsx) a partir das linhas montadas na tela.

Payload (JSON):
  {"nome": "fluxo.xlsx", "aba": "Fluxo", "titulo": "Fluxo realizado 01/01/2026 a 31/12/2026",
   "colunas": [{"t": "Conta", "tipo": "txt|num|int|data", "w": 12}, ...],
   "linhas": [{"v": [...], "nivel": 0, "negrito": false, "total": false}, ...],
   "recuo": 2}            # indice da coluna que recebe o recuo pelo nivel (opcional)
"""
import io
import re
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

AZUL = "1F3B4D"
AREIA = "F4F1EA"
LINHA = "D9D4C7"
FMT_NUM = '#,##0.00;[Red]-#,##0.00'
MAX_LINHAS = 100_000


class ErroExport(ValueError):
    pass


def _nome_arquivo(nome):
    nome = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(nome or "planilha"))[:100]
    return nome if nome.lower().endswith(".xlsx") else nome + ".xlsx"


def _valor(v, tipo):
    if v is None or v == "":
        return None
    if tipo == "num":
        try:
            return round(float(v), 2)
        except (TypeError, ValueError):
            return None
    if tipo == "int":
        try:
            return int(v)
        except (TypeError, ValueError):
            return str(v)
    if tipo == "data":
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(str(v)[:10], fmt)
            except ValueError:
                pass
        return str(v)
    return str(v)


def gerar(dados):
    """Devolve (nome_arquivo, bytes)."""
    if not isinstance(dados, dict):
        raise ErroExport("Dados inválidos.")
    cols = dados.get("colunas") or []
    linhas = dados.get("linhas") or []
    if not cols or not isinstance(cols, list):
        raise ErroExport("Sem colunas.")
    if len(linhas) > MAX_LINHAS:
        raise ErroExport("Linhas demais para exportar.")
    recuo = dados.get("recuo")

    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\[\]:*?/\\]", "", str(dados.get("aba") or "Planilha"))[:31] or "Planilha"

    lin = 1
    titulo = dados.get("titulo")
    if titulo:
        ws.cell(row=1, column=1, value=str(titulo)).font = Font(bold=True, size=13, color=AZUL)
        lin = 3

    borda = Border(bottom=Side(style="thin", color=LINHA))
    for j, c in enumerate(cols, 1):
        cel = ws.cell(row=lin, column=j, value=str(c.get("t", "")))
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor=AZUL)
        cel.alignment = Alignment(horizontal="right" if c.get("tipo") == "num" else "left", vertical="center")
        ws.column_dimensions[get_column_letter(j)].width = float(c.get("w") or 12)
    cab = lin
    ws.freeze_panes = ws.cell(row=cab + 1, column=1)

    for l in linhas:
        lin += 1
        vals = l.get("v") or []
        neg = bool(l.get("negrito") or l.get("total"))
        for j, c in enumerate(cols, 1):
            tipo = c.get("tipo", "txt")
            cel = ws.cell(row=lin, column=j, value=_valor(vals[j - 1] if j - 1 < len(vals) else None, tipo))
            if isinstance(cel.value, str) and cel.value.startswith("="):
                cel.data_type = "s"                  # texto, nunca formula
            if tipo == "num":
                cel.number_format = FMT_NUM
            elif tipo == "data":
                cel.number_format = "dd/mm/yyyy"
            if neg:
                cel.font = Font(bold=True, color=AZUL if l.get("total") else None)
            if l.get("total"):
                cel.fill = PatternFill("solid", fgColor=AREIA)
            cel.border = borda
            if recuo is not None and j - 1 == recuo and l.get("nivel"):
                cel.alignment = Alignment(indent=min(int(l["nivel"]), 15))
    if linhas and not any(l.get("total") for l in linhas):
        ws.auto_filter.ref = f"A{cab}:{get_column_letter(len(cols))}{lin}"

    buf = io.BytesIO()
    wb.save(buf)
    return _nome_arquivo(dados.get("nome")), buf.getvalue()
