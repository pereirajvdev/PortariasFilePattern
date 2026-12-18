#!/usr/bin/env python3
"""
Converte o Interpretado.JSON em uma planilha Excel (baseada no template Portarias.xlsx).

Uso:
    python src/conversor_excel.py "folder/Interpretado.JSON"
    python src/conversor_excel.py "folder/Interpretado.JSON" --template "outro/Portarias.xlsx"

O Excel é gerado na mesma pasta do JSON, com o mesmo nome (ex.: folder/Interpretado.xlsx).

Regras:
  - Para cada ano presente no JSON, gera uma linha por portaria de 1 até a maior
    portaria encontrada naquele ano (ex.: maior = 30 -> 1-2006 ... 30-2006).
  - Chaves do tipo "123-2000-duplicado" viram uma linha logo abaixo da portaria 123-2000.
  - Cores da linha:
        verde    -> portaria existe, mas não há servidores
        amarelo  -> portaria duplicada (tem prioridade sobre o verde)
        vermelho -> portaria não encontrada no JSON
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Alignment, PatternFill

TEMPLATE_PADRAO = Path(
    r"C:\Users\Joao Castro\Documents\PortariasFilePattern\data\Portarias.xlsx"
)

# "123-2000"  ou  "123-2000-duplicado"  (aceita também -duplicado-2, -duplicada etc.)
CHAVE_RE = re.compile(r"^\s*(\d+)-(\d{4})(?:-(duplicad[oa].*))?\s*$", re.IGNORECASE)

COR_VERDE = PatternFill("solid", start_color="C6EFCE", end_color="C6EFCE")
COR_AMARELO = PatternFill("solid", start_color="FFFF99", end_color="FFFF99")
COR_VERMELHO = PatternFill("solid", start_color="FF9999", end_color="FF9999")

NUM_COLUNAS = 4  # Portaria | Categoria | Secretaria(s) | Nome(s)


def limpar(texto) -> str:
    """Remove os ** do markdown e espaços extras."""
    return re.sub(r"\*+", "", str(texto)).strip()


def lista_de(valor) -> list[str]:
    """Normaliza None / str / list em uma lista de strings limpas e não vazias."""
    if valor is None:
        return []
    if isinstance(valor, str):
        valor = [valor]
    return [t for t in (limpar(v) for v in valor) if t]


def carregar_portarias(caminho_json: Path):
    with open(caminho_json, "r", encoding="utf-8") as f:
        dados = json.load(f)

    originais = {}                  # (ano, numero) -> dict
    duplicadas = defaultdict(list)  # (ano, numero) -> [(chave, dict), ...]
    ignoradas = []

    for chave, conteudo in dados.items():
        m = CHAVE_RE.match(chave)
        if not m:
            ignoradas.append(chave)
            continue
        numero, ano, sufixo = int(m.group(1)), int(m.group(2)), m.group(3)
        if sufixo:
            duplicadas[(ano, numero)].append((chave, conteudo))
        else:
            originais[(ano, numero)] = conteudo

    for lista in duplicadas.values():
        lista.sort(key=lambda x: x[0])

    return originais, duplicadas, ignoradas


def montar_linhas(originais, duplicadas):
    """Retorna lista de (rotulo, dados|None, status) na ordem final da planilha.

    status: 'ok' | 'sem_servidor' | 'duplicada' | 'ausente'
    """
    chaves = set(originais) | set(duplicadas)
    maior_por_ano = defaultdict(int)
    for ano, numero in chaves:
        maior_por_ano[ano] = max(maior_por_ano[ano], numero)

    linhas = []
    for ano in sorted(maior_por_ano):
        for numero in range(1, maior_por_ano[ano] + 1):
            rotulo = f"{numero}-{ano}"
            dados = originais.get((ano, numero))

            if dados is None:
                linhas.append((rotulo, None, "ausente"))
            else:
                status = "ok" if lista_de(dados.get("servidor")) else "sem_servidor"
                linhas.append((rotulo, dados, status))

            for _chave, dados_dup in duplicadas.get((ano, numero), []):
                linhas.append((rotulo, dados_dup, "duplicada"))

    return linhas


def preencher_planilha(ws, linhas):
    # remove qualquer linha de dados que exista no template (mantém o cabeçalho)
    if ws.max_row > 1:
        ws.delete_rows(2, ws.max_row)

    fundo = {
        "sem_servidor": COR_VERDE,
        "duplicada": COR_AMARELO,
        "ausente": COR_VERMELHO,
        "ok": None,
    }

    for i, (rotulo, dados, status) in enumerate(linhas, start=2):
        if dados is None:
            categoria = secretarias = nomes = ""
        else:
            categoria = dados.get("categoria") or ""
            secretarias = ", ".join(lista_de(dados.get("secretarias")))
            nomes = "; ".join(lista_de(dados.get("servidor")))

        valores = [rotulo, categoria, secretarias, nomes]
        for col, valor in enumerate(valores, start=1):
            c = ws.cell(row=i, column=col, value=valor)
            c.alignment = Alignment(
                horizontal="center" if col == 1 else "left", vertical="top"
            )
            if fundo[status] is not None:
                c.fill = fundo[status]


def main():
    ap = argparse.ArgumentParser(description="Converte Interpretado.JSON em Excel.")
    ap.add_argument("json", help='Caminho do JSON, ex.: "folder/Interpretado.JSON"')
    ap.add_argument(
        "--template",
        default=str(TEMPLATE_PADRAO),
        help="Caminho do template Portarias.xlsx",
    )
    args = ap.parse_args()

    caminho_json = Path(args.json)
    template = Path(args.template)

    if not caminho_json.is_file():
        sys.exit(f"JSON não encontrado: {caminho_json}")
    if not template.is_file():
        sys.exit(f"Template não encontrado: {template}")

    originais, duplicadas, ignoradas = carregar_portarias(caminho_json)
    if not originais and not duplicadas:
        sys.exit("Nenhuma portaria válida encontrada no JSON.")

    linhas = montar_linhas(originais, duplicadas)

    wb = load_workbook(template)
    ws = wb.worksheets[0]
    preencher_planilha(ws, linhas)

    saida = caminho_json.parent / f"{caminho_json.stem}.xlsx"
    wb.save(saida)

    contagem = defaultdict(int)
    for _, _, status in linhas:
        contagem[status] += 1

    print(f"Arquivo gerado: {saida}")
    print(f"  Linhas totais:        {len(linhas)}")
    print(f"  Sem servidores (verde):   {contagem['sem_servidor']}")
    print(f"  Duplicadas (amarelo):     {contagem['duplicada']}")
    print(f"  Ausentes (vermelho):      {contagem['ausente']}")
    if ignoradas:
        print(f"  Chaves ignoradas (formato inválido): {', '.join(ignoradas)}")


if __name__ == "__main__":
    main()
