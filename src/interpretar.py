#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interpretador unificado de portarias: servidores, categoria e secretarias.

Uso:
    python src/interpretar.py "C:\\caminho\\Portarias 2009\\Resultado.JSON"

Le o Resultado.JSON informado e grava, na mesma pasta, o Interpretado.JSON:

    {"2-2008": {"servidor": "**NOME**", "categoria": "Ferias Premio",
                "secretarias": ["SEMS"]}, ...}

Tudo e feito localmente, direto sobre o texto de cada portaria.

Organizacao do arquivo (uma secao por responsabilidade):

    0. Configuracao
    1. Normalizacao textual
    2. Verbo principal / tipo do ato          (unica fonte para servidores e categoria)
    3. Pessoas: expressoes, validacao, mencoes
    4. Extratores de servidores por estrutura
    5. Orquestracao de servidores
    6. Categorias
    7. Secretarias e orgaos
    8. API publica e orquestracao por portaria
    9. Arquivo, saida e relatorio
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

NOME_ARQ_SAIDA = "Interpretado.JSON"

# ==========================================================================
# 0. CONFIGURACAO
# ==========================================================================

# Em atos de substituicao, incluir tambem o servidor substituido (titular)?
# O substituto (designado) sempre vem primeiro na lista.
INCLUIR_SUBSTITUIDO = True

# Retificacao/revogacao/anulacao sem nome no proprio texto (ex.: "RETIFICAR a
# Portaria nº 121/2009 suprimindo a expressao ...") usam o servidor da portaria
# referenciada, SE ela estiver no mesmo Resultado.JSON e tiver um unico servidor.
RESOLVER_POR_REFERENCIA = True

# Conversao em especie de ferias-premio: mesma categoria da concessao.
# Troque por "Conversão de Férias Prêmio" (e inclua em CATEGORIAS) para separar.
CATEGORIA_CONVERSAO_FERIAS = "Férias Prêmio"

# ==========================================================================
# 1. NORMALIZACAO TEXTUAL
# ==========================================================================


def normalizar_espacos(texto: str) -> str:
    return re.sub(r"\s+", " ", texto or "").strip()


def sem_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


def norm_upper(s: str) -> str:
    """Espacos colapsados, sem acentos, MAIUSCULO (para regras de verbo/objeto)."""
    return sem_acentos(normalizar_espacos(s)).upper()


def dobrar(texto: str) -> str:
    """minusculas + sem acentos, preservando o comprimento (1 char -> 1 char)."""
    out = "".join(unicodedata.normalize("NFD", c)[0] for c in texto).lower()
    return out if len(out) == len(texto) else texto.lower()


_RE_ROTULO = re.compile(r"^(?:[A-Z]|\d{1,2})\s*(?:[-–]|\))\s*(?=[A-ZÀ-Þ])")


def limpar_texto(texto: str) -> str:
    """Normaliza espacos e remove rotulos de item ('a - ', '1) ') no inicio."""
    t = normalizar_espacos(texto)
    t = re.sub(r"^[a-z]\s*(?:[–-]|\))\s*(?=[A-ZÀ-Þ])", "", t)
    t = re.sub(r"^\d{1,2}\s*\)\s*(?=[A-ZÀ-Þ])", "", t)
    return t


# ==========================================================================
# 2. VERBO PRINCIPAL / TIPO DO ATO
# ==========================================================================
# Uma unica implementacao serve a servidores e categorias. O verbo principal e
# o primeiro comando administrativo no infinitivo do texto (tolera preambulo
# "De conformidade com ..., DESIGNAR"). Formas flexionadas (que nomeou,
# concedida pela, nomeada) nao casam, o que evita confundir com portarias
# anteriores citadas. Itens rotulados ("b - ", "2) ") trazem acoes secundarias.

VERBOS_ATO = [
    "DECLARAR VAGOS", "DECLARAR VAGO", "TORNAR SEM EFEITO", "NOMEAR", "EXONERAR", "DEMITIR",
    "APOSENTAR", "TRANSFERIR", "LOTAR", "RETIRAR", "CANCELAR", "ANULAR", "COLOCAR",
    "NAO CONSIDERAR", "DETERMINO",
    "RELOTAR", "DESIGNAR", "APLICAR", "IMPUTAR", "RETIFICAR", "REVOGAR",
    "INTERROMPER", "DISPONIBILIZAR", "PRORROGAR", "CONCEDER", "AUTORIZAR",
    "SUSPENDER", "DISTITUIR", "DESTITUIR", "DETERMINAR", "READAPTAR",
    "REINTEGRAR", "RECONDUZIR", "REENQUADRAR", "CONVERTER", "AVERBAR",
    "APOSTILAR", "RECLASSIFICAR", "SUBSTITUIR", "DISPENSAR", "CEDER",
    "INSTITUIR", "CONSTITUIR",
]
_ALT_VERBOS = "|".join(v.replace(" ", r"\s+") for v in
                       sorted(VERBOS_ATO, key=len, reverse=True))
_RE_VERBO = re.compile(r"(?<![A-Z])(" + _ALT_VERBOS + r")(?![A-Z])")
_RE_ITEM_VERBO = re.compile(
    r"(?<![A-Z0-9/])(?:[B-Z]\s*[-–)]|\d{1,2}\s*\))\s*(" + _ALT_VERBOS + r")(?![A-Z])")

TIPO_POR_VERBO = {
    "DECLARAR VAGO": "vacancia", "TORNAR SEM EFEITO": "anulacao",
    "APOSENTAR": "aposentadoria", "TRANSFERIR": "relotacao",
    "LOTAR": "relotacao", "RETIRAR": "retificacao",
    "CANCELAR": "anulacao", "ANULAR": "anulacao", "COLOCAR": "cessao",
    "NAO CONSIDERAR": "determinacao", "DETERMINO": "determinacao",
    "RETIFICAR": "retificacao", "REVOGAR": "revogacao", "NOMEAR": "nomeacao",
    "EXONERAR": "exoneracao", "DEMITIR": "demissao", "DESTITUIR": "destituicao",
    "RELOTAR": "relotacao", "DESIGNAR": "designacao", "CONCEDER": "concessao",
    "APLICAR": "penalidade", "IMPUTAR": "penalidade", "AUTORIZAR": "autorizacao",
    "PRORROGAR": "prorrogacao", "SUSPENDER": "suspensao",
    "INTERROMPER": "suspensao", "DISPONIBILIZAR": "cessao", "CEDER": "cessao",
    "DETERMINAR": "determinacao", "READAPTAR": "readaptacao",
    "REINTEGRAR": "reintegracao", "RECONDUZIR": "reintegracao",
    "REENQUADRAR": "reenquadramento", "RECLASSIFICAR": "reenquadramento",
    "CONVERTER": "conversao", "AVERBAR": "averbacao", "APOSTILAR": "apostilamento",
    "SUBSTITUIR": "substituicao", "DISPENSAR": "dispensa",
    "INSTITUIR": "instituicao", "CONSTITUIR": "instituicao",
}


@dataclass
class ClassVerbo:
    verbos: List[str] = field(default_factory=list)
    confianca: str = "baixa"


def _canon_verbo(v: str) -> str:
    v = re.sub(r"\s+", " ", v)
    if v == "DISTITUIR":
        return "DESTITUIR"
    if v == "DECLARAR VAGOS":
        return "DECLARAR VAGO"
    if v == "DETERMINO":
        return "DETERMINAR"
    if v == "NAO CONSIDERAR":
        return "NAO CONSIDERAR"
    return v


def classificar_verbos(texto: str) -> ClassVerbo:
    """Verbo(s) principal(is). 'alta' = verbo no inicio do ato; 'media' = apos
    preambulo (ex.: 'De conformidade com ..., DESIGNAR')."""
    t = limpar_texto(norm_upper(texto))
    t = _RE_ROTULO.sub("", t)
    m = _RE_VERBO.search(t)
    if not m:
        return ClassVerbo()
    achados = [_canon_verbo(m.group(1))]
    for mi in _RE_ITEM_VERBO.finditer(t, m.end()):
        v = _canon_verbo(mi.group(1))
        if v not in achados:
            achados.append(v)
    return ClassVerbo(achados, "alta" if m.start() == 0 else "media")


def identificar_tipo(texto: str) -> str:
    c = classificar_verbos(texto)
    return TIPO_POR_VERBO.get(c.verbos[0], "desconhecido") if c.verbos else "desconhecido"


# Ato que constitui / altera comissao (texto normalizado, MAIUSCULO, sem acento).
# "(?<!EM )" evita "cargo de provimento em comissao".
RE_COMISSAO_ATO = re.compile(
    r"^(?:NOMEAR|DESIGNAR|INSTITUIR|CONSTITUIR)\b[^.;:]{0,160}?(?<!EM )\bCOMISSAO\b"
    r"|\bCOMPOR\w*\s+(?:A\s+)?COMISSAO\b"
    r"|^SUBSTITUIR\b[^.;:]{0,200}?\bCOMISSAO\b"
)


def _t_norm(texto: str) -> str:
    return _RE_ROTULO.sub("", limpar_texto(norm_upper(texto)))


def eh_ato_de_comissao(texto: str) -> bool:
    t = _t_norm(texto)[:420]
    # Designar servidores para ficarem a disposicao de uma comissao existente
    # nao constitui nem altera a comissao.
    if re.search(r"\b(?:FICAR|FICAREM|COLOCAR|PERMANECER)\b[^.;:]{0,120}"
                 r"\bA\s+DISPOSICAO\s+DA\s+COMISSAO\b", t):
        return False
    return bool(RE_COMISSAO_ATO.search(t))


# ==========================================================================
# 3. PESSOAS: EXPRESSOES, VALIDACAO, MENCOES
# ==========================================================================

UP = "A-ZÀ-ÖØ-Þ"
LOW = "a-zß-öø-ÿ"
APOS = "’'´"

# palavra de nome em caixa mista ou alta (comeca com maiuscula)
_WORD = rf"[{UP}][{UP}{LOW}{APOS}\.\-]*"
# palavra somente em maiusculas (nao pode ser prefixo de palavra minuscula:
# evita "PEREIRA Presidente" virar "PEREIRA P")
_UWORD = rf"[{UP}][{UP}{APOS}\.\-]*(?![{LOW}])"

NAME_MIXED = rf"{_WORD}(?:\s+(?:(?:de|da|do|das|dos)\s+)?{_WORD})*"
NAME_UPPER = rf"{_UWORD}(?:\s+{_UWORD})+"

# tratamentos / qualificacoes (case-insensitive); podem vir encadeados
# ("o Sr. Dr. NOME", "o candidato NOME")
_TRAT_TOK = (
    r"(?:srs?|sras?|srtas?|drs?|dras?)\.?"
    r"|srª"
    r"|senhor(?:es|as?)?"
    r"|servidor(?:es|as?)?(?:\s+p[úu]blic[oa]s?)?"
    r"|candidat[oa]s?(?:\(a\))?"
    r"|titular"
    r"|substitut[oa]s?"
    r"|aposentad[oa]s?"
    r"|eng\.?[ºo°]?"
)
RE_TRAT = re.compile(
    rf"(?<![A-Za-zÀ-ÿ])(?P<trat>(?i:(?:{_TRAT_TOK})(?=\s))"
    rf"(?:\s+(?i:(?:{_TRAT_TOK})(?=\s)))*)\s+(?P<nome>{NAME_MIXED})"
)
_RE_PLURAL = re.compile(
    r"(srs|sras|drs|dras|senhores|senhoras|servidores|servidoras|candidatos|candidatas)\b",
    re.I)

# gatilhos que indicam que o proximo nome tratado e o SUBSTITUIDO/titular
RE_GATILHO_SUBST = re.compile(
    r"\bsubstituir\b|por\s+motivo\s+de\s+doen[çc]a\s+d[oa]s?\b"
    r"|responsabilidade\s+d[oa]s?\b|em\s+substitui[çc][aã]o\s+d",
    re.I,
)

# nomes invalidos: primeira palavra (blacklist) e siglas de orgaos
PRIMEIRAS_PALAVRAS_INVALIDAS = {
    "públicos", "público", "públicas", "pública", "municipais", "municipal",
    "prefeito", "prefeita", "vice-prefeito", "secretário", "secretária",
    "município", "câmara", "escola", "lei", "portaria", "estatuto",
    "excelentíssimo", "ilustríssimo", "presidente", "comissão", "procuradoria",
    "fundação", "cartório", "prefeitura", "empresa", "serviço", "secretaria",
    "artigo", "art", "inciso", "emenda", "processo", "decreto",
}
SIGLAS_ORGAOS = {
    "SEMS", "SEDUC", "SEDES", "SEGOV", "SEPLAN", "SEFIN", "SARH", "SEMASCAD",
    "SEMCI", "SEMEAR", "SEMMA", "SELT", "PGM", "DMTT", "CBUQ", "CBQU",
    "SEG", "SEDESO", "SEMAP", "SELTC", "SESP", "SEMA", "SEMOSP", "SIC", "SESM",
}
PALAVRAS_CARGO_EM_NOME = {
    "COMISSÃO", "COMISSAO", "SECRETARIA", "MATRÍCULA", "MATRICULA", "CARGO",
    "PORTARIA", "FÉRIAS", "LICENÇA", "SERVIÇO", "MUNICIPAL", "ESTATUTO",
    "PREGÃO", "PREGAO", "LICITAÇÃO", "LICITACAO", "PÚBLICO", "PUBLICO",
}
# funcoes em comissoes (removidas do fim do nome quando coladas a ele)
FUNCOES_COMISSAO = {
    "PRESIDENTE", "SECRETARIO", "SECRETARIA", "MEMBRO", "PREGOEIRO", "APOIO",
    "SUPLENTE", "COORDENADOR", "COORDENADORA", "RELATOR", "VICE-PRESIDENTE",
    "MEMBROS", "SUPLENTES",
}
_TITULOS_INICIAIS = {"SR", "SRA", "SRTA", "DR", "DRA", "ENG", "ARQUITETO", "ENGENHEIRO", "SENHOR", "SENHORA"}
_VERBOS_PREFIXO = {sem_acentos(v).upper() for v in VERBOS_ATO if " " not in v}

# inicio de cargo (para separar nome x cargo nas tabelas)
RE_CARGO_INICIO = re.compile(
    r"\b(PROFESSOR|AUXILIAR|AGENTE|AJUDANTE|ASSISTENTE|SUPERVISOR|COORDENADOR|"
    r"ENFERMEIRO|MOTORISTA|SERVENTE|TÉCNICO|TECNICO|PEDREIRO|DENTISTA|"
    r"PSICÓLOGO|PSICOLOGO|BIBLIOTEC[ÁA]RIO|FISCAL|OPERADOR|CHEFE|DIRETOR|"
    r"VICE|FARMAC[ÊE]UTICO|NUTRICIONISTA|ENGENHEIRO|ARQUITETO|MECÂNICO|"
    r"VETERIN[ÁA]RIO|FISIOTERAPEUTA|RECREACIONISTA|OFICIAL)\b"
)

CAT_OK = "ok"
CAT_GERAL = "geral"      # ato sem identificacao individual (legitimo)
CAT_FALHA = "falha"      # deveria haver nome, mas nao foi possivel identificar


@dataclass
class ResultadoServidor:
    nomes: List[str] = field(default_factory=list)
    categoria: str = CAT_OK
    tipo: str = "desconhecido"
    motivos: List[str] = field(default_factory=list)   # explicacao de nulls
    alertas: List[str] = field(default_factory=list)   # possiveis inconsistencias


def limpar_nome(nome: str) -> str:
    nome = re.sub(r"\s+", " ", nome).strip()
    nome = nome.strip(" ,;:.-–\u2013").strip()
    palavras = nome.split()
    # titulos / verbos colados no inicio ("Dr. FULANO", "Nomear Maria Silva")
    while len(palavras) > 2 and (
            sem_acentos(palavras[0]).upper().strip(".,º°") in _TITULOS_INICIAIS
            or sem_acentos(palavras[0]).upper().strip(".,") in _VERBOS_PREFIXO):
        palavras.pop(0)
    # funcao na comissao colada ao nome ("... PEREIRA Presidente")
    while len(palavras) > 2 and sem_acentos(palavras[-1]).upper().strip(".,") in FUNCOES_COMISSAO:
        palavras.pop()
    return " ".join(palavras).strip(" ,;:.-–\u2013").strip()


def validar_nome(nome: str) -> Tuple[bool, str]:
    """Valida formato do nome. Retorna (ok, motivo)."""
    if not nome:
        return False, "nome vazio"
    if re.search(r"\d", nome):
        return False, f"nome com digitos: {nome!r}"
    palavras = nome.split()
    if len(palavras) < 2:
        return False, f"nome com uma palavra: {nome!r}"
    if len(palavras) > 9:
        return False, f"nome longo demais: {nome!r}"
    if palavras[0].lower() in PRIMEIRAS_PALAVRAS_INVALIDAS:
        return False, f"nao parece nome de servidor: {nome!r}"
    for p in palavras:
        pu = p.upper().strip(".,")
        if pu in SIGLAS_ORGAOS or pu in PALAVRAS_CARGO_EM_NOME:
            return False, f"contem termo nao pertencente a nome: {nome!r}"
    return True, ""


def _dedup(nomes: List[str]) -> List[str]:
    vistos, saida = set(), []
    for n in nomes:
        k = norm_upper(n)
        if k not in vistos:
            vistos.add(k)
            saida.append(n)
    return saida


def _dividir_lista(bruto: str) -> List[str]:
    """'A B C E D E F' (lista com 'E' maiusculo) -> ['A B C', 'D E F'] se ambos os
    lados tem 2+ palavras. 'CILZA ROCHA E ABRAHÃO' (E interno) nao e dividido."""
    partes = re.split(r"\s+E\s+", bruto)
    if len(partes) > 1 and all(len(p.split()) >= 2 for p in partes):
        return partes
    return [bruto]


@dataclass
class MencaoPessoa:
    inicio: int
    trat: str
    nome: str
    plural: bool
    valido: bool


def localizar_mencoes(t: str) -> List[MencaoPessoa]:
    """Todas as pessoas introduzidas por tratamento/qualificacao."""
    saida = []
    for m in RE_TRAT.finditer(t):
        nome = limpar_nome(m.group("nome"))
        trat = m.group("trat").lower()
        plural = bool(_RE_PLURAL.match(trat))
        ok, _ = validar_nome(nome)
        saida.append(MencaoPessoa(m.start(), trat, nome, plural, ok))
    return saida


# NOME, matricula 1234 | NOME, ocupante do cargo... | NOME, lotado na... |
# NOME, para exercer/compor/ocupar... | NOME, como responsavel por...
_SUFIXO_PAPEL = (r"(?:matr[ií]culas?|ocupante|lotad[oa]|para\s+(?:exercer|compor|ocupar)"
                 r"|como\s+respons[a\u00e1]vel|como\s+(?:o\s+)?[Ss]ervidor)\b")
RE_NOME_PAPEL = re.compile(
    rf"(?P<nome>{NAME_UPPER}|{NAME_MIXED})\s*,?\s*{_SUFIXO_PAPEL}"
)


def localizar_mencoes_sem_tratamento(t: str) -> List[MencaoPessoa]:
    """Fallback: pessoa sem Sr./Sra./servidor, identificada pelo papel que vem depois."""
    saida = []
    for m in RE_NOME_PAPEL.finditer(t):
        nome = limpar_nome(m.group("nome"))
        ok, _ = validar_nome(nome)
        saida.append(MencaoPessoa(m.start(), "", nome, False, ok))
    return saida


# ==========================================================================
# 4. EXTRATORES DE SERVIDORES POR ESTRUTURA
# ==========================================================================

def extrair_tabela(t: str) -> Tuple[List[str], List[str]]:
    """Portarias com tabela 'MATR NOME CARGO PERIODO GOZO AQUISICAO'."""
    nomes, alertas = [], []
    pos = t.find("AQUISIÇÃO")
    corpo = t[pos:] if pos >= 0 else t
    padrao = re.compile(r"(?:AQUISIÇÃO|\))\s+(\d{2,5})\s+(.+?)\s+(?=\d{2}\s+M[EÊ]S)")
    for m in padrao.finditer(corpo):
        bloco = m.group(2)
        mc = RE_CARGO_INICIO.search(bloco)
        if not mc:
            alertas.append(f"linha da tabela sem cargo reconhecivel: {bloco!r}")
            continue
        nome = limpar_nome(bloco[: mc.start()])
        ok, motivo = validar_nome(nome)
        if ok:
            nomes.append(nome)
        else:
            alertas.append(motivo)
    return _dedup(nomes), alertas


def extrair_lista_explicita(t: str) -> Tuple[List[str], List[str]]:
    """Extrai nomes em listas anunciadas no texto, inclusive listas numeradas."""
    gatilho = re.search(
        r"(?:abaixo\s+relacionad[oa]s?|seguintes\s+(?:servidores?|candidatos?|pessoas)|"
        r"conforme\s+rela[cç][aã]o\s+abaixo|candidatos?\s*,|"
        r"servidores?\s+relacionad[oa]s?\s+abaixo\s*:?)",
        t, re.I)
    if not gatilho:
        return [], []
    trecho = t[gatilho.end():]
    # Listas de nomeacao/exoneracao normalmente terminam no ponto final; cada
    # nome fica em caixa alta e separado por ponto-e-virgula, virgula ou numero.
    nomes: List[str] = []
    for m in re.finditer(NAME_UPPER, trecho):
        nome = limpar_nome(m.group(0))
        # Texto auxiliar de alguns concursos nao e nome, embora esteja em caixa alta.
        if re.match(r"^(?:E\s+)?(?:AS?|OS?)\s+ESTAVEIS?\s+APROVAD[OA]S?\b",
                    norm_upper(nome)):
            continue
        if validar_nome(nome)[0]:
            nomes.append(nome)
    return _dedup(nomes), []


def extrair_candidatos(t: str) -> Tuple[List[str], List[str]]:
    """Listas 'classificacao: 1 – NOME – 7º colocado 2 – NOME – ...'."""
    padrao = re.compile(rf"(?<![\d/])\d{{1,3}}\s*[–-]\s*({NAME_UPPER})\s*[–-]\s*\d")
    nomes, alertas = extrair_lista_explicita(t)
    if nomes:
        return nomes, alertas
    for m in padrao.finditer(t):
        nome = limpar_nome(m.group(1))
        ok, motivo = validar_nome(nome)
        if ok:
            nomes.append(nome)
        else:
            alertas.append(motivo)
    # Muitas nomeacoes de 1996 identificam o candidato por tratamento
    # ("a Senhora NOME") em vez de uma linha numerada de classificacao.
    nomes.extend(m.nome for m in localizar_mencoes(t) if m.valido)
    pos = t.lower().find("ordem de classifica")
    if pos >= 0:
        itens = re.findall(r"(?<![\d/º])\b\d{1,3}\s*[–-]\s*[A-ZÀ-Þ]", t[pos:])
        if itens and len(itens) != len(nomes):
            alertas.append(f"itens numerados ({len(itens)}) diferem dos nomes ({len(nomes)})")
    return _dedup(nomes), alertas


_RE_INSTITUIDOR = [
    # "..., viuva do Instituidor, o Sr. NOME, servidor inativo falecido ..."
    re.compile(rf"(?i:instituidora?)\s*,\s*(?:o|a)\s+(?i:sr\.?|sra\.?|senhora?)\s+(?P<n>{NAME_MIXED})"),
    # "servidor inativo/ativo NOME"
    re.compile(rf"(?i:servidora?\s+(?:inativ[oa]|ativ[oa]))\s+(?P<n>{NAME_MIXED})"),
    # "dependente legal do servidor NOME, falecido em ..."
    re.compile(rf"(?i:servidora?)\s+(?P<n>{NAME_MIXED})\s*,\s*(?i:falecid[oa])"),
]


def extrair_pensao(t: str) -> Tuple[List[str], List[str]]:
    """Pensao por morte: o alvo e o SERVIDOR INSTITUIDOR (falecido), nao o beneficiario."""
    nomes: List[str] = []
    for rx in _RE_INSTITUIDOR:
        for m in rx.finditer(t):
            nome = limpar_nome(m.group("n"))
            if validar_nome(nome)[0]:
                nomes.append(nome)
        if nomes:
            break
    if not nomes:
        return [], ["instituidor da pensao nao localizado"]
    return _dedup(nomes), []


# trecho a partir do qual o ato descreve OUTRA acao (ex.: "2) REVOGAR ...")
_RE_CORTE_ACAO = re.compile(
    r"(?:\b\d\)|\b[b-z]\))\s*(?:REVOGAR|TORNAR|EXONERAR|DECLARAR|DEMITIR|RETIFICAR|"
    r"CONCEDER|AUTORIZAR|RELOTAR)\b")
_RE_COMPOSTA = re.compile(r"\b(?:composta|composto|integrada|formada)\b", re.I)
_RE_SUBST_MEMBROS = re.compile(
    rf"substituir\s+(?:os?|as?)?\s*(?:membros?|integrantes?)\s+(?P<n>.+?)\s+d[ao]s?\s+comiss",
    re.I)


def extrair_comissao(t: str, tipo: str = "") -> Tuple[List[str], List[str]]:
    """Comissoes: integrantes (presidente, secretario, membros, pregoeiro, apoio,
    suplentes). Considera so o trecho da composicao ('composta ...'), nunca a
    descricao do objeto da comissao. Em substituicao de membros, a composicao
    resultante vem primeiro e, se INCLUIR_SUBSTITUIDO, os substituidos depois."""
    m = _RE_COMPOSTA.search(t)
    if m:
        trecho = t[m.start():]
    else:
        pos = t.find(":")
        trecho = t[pos:] if pos >= 0 else t
    corte = _RE_CORTE_ACAO.search(trecho)
    if corte:
        trecho = trecho[:corte.start()]
    nomes, alertas = [], []
    for mm in re.finditer(NAME_UPPER, trecho):
        bruto = limpar_nome(mm.group(0))
        for parte in _dividir_lista(bruto):
            parte = limpar_nome(parte)
            if len(parte.split()) > 8:
                alertas.append(f"sequencia de nomes sem separador: {parte!r}")
                continue
            if validar_nome(parte)[0]:
                nomes.append(parte)
    if INCLUIR_SUBSTITUIDO:
        ms = _RE_SUBST_MEMBROS.search(t)
        if ms:
            for mm in re.finditer(NAME_MIXED, ms.group("n")):
                nome = limpar_nome(mm.group(0))
                if validar_nome(nome)[0]:
                    nomes.append(nome)
    return _dedup(nomes), alertas


def extrair_plural(t: str, men: MencaoPessoa) -> Tuple[List[str], List[str]]:
    """'os Senhores A, B, C para...' / 'as Servidoras A e, B, ocupantes...'."""
    resto = t[men.inicio:]
    corte = re.search(
        r"\b(?:para|ocupantes?|lotad[oa]s?|a\s+partir|com\s+efeitos)\b", resto
    )
    seg = resto[: corte.start()] if corte else resto
    seg = RE_TRAT.sub(lambda m: m.group("nome"), seg, count=1)
    nomes, alertas = [], []
    uppercase = [m.group(0) for m in re.finditer(NAME_UPPER, seg)]
    if uppercase:
        candidatos = [p for u in uppercase for p in _dividir_lista(limpar_nome(u))]
    else:
        partes = re.split(r"\s+e,?\s+|,|\s[–-]\s", seg)
        candidatos = []
        for p in partes:
            mm = re.match(NAME_MIXED, p.strip())
            if mm and len(mm.group(0).split()) >= 2:
                candidatos.append(mm.group(0))
        alertas.append("lista plural em caixa mista: conferir")
    for c in candidatos:
        nome = limpar_nome(c)
        ok, motivo = validar_nome(nome)
        if ok:
            nomes.append(nome)
        else:
            alertas.append(motivo)
    return _dedup(nomes), alertas


def extrair_com_substituicao(
    t: str, mencoes: List[MencaoPessoa]
) -> Optional[Tuple[List[str], List[str], str]]:
    """Designado (principal) x substituido (titular)."""
    g = RE_GATILHO_SUBST.search(t)
    if not g:
        return None
    validas = [m for m in mencoes if m.valido]
    antes = [m for m in validas if m.inicio < g.start()]
    depois = [m for m in validas if m.inicio >= g.start()]
    if not antes or not depois:
        return None
    principal, substituido = antes[0].nome, depois[0].nome
    if principal.upper() == substituido.upper():
        return None
    nomes = [principal]
    if INCLUIR_SUBSTITUIDO:
        nomes.append(substituido)
    return nomes, [], f"principal={principal!r}; substituido={substituido!r}"


def primeira_plural_cobre(nomes: List[str], extras: List[str]) -> bool:
    """Extras ja contidos na lista de nomes (plural) nao sao inconsistencia."""
    base = {n.upper() for n in nomes}
    return all(e.upper() in base for e in extras)


# ==========================================================================
# 5. ORQUESTRACAO DE SERVIDORES
# ==========================================================================

_RE_REF_PORTARIA = re.compile(r"portaria\s+n[ºo°]?\.?\s*(\d{1,5})\s*/\s*(\d{4})", re.I)
_TIPOS_COM_REFERENCIA = {"retificacao", "revogacao", "anulacao"}


def _interpretar_servidores(texto: str, corpus: Optional[Dict[str, str]] = None,
                            _usar_ref: bool = True) -> ResultadoServidor:
    res = ResultadoServidor()
    t = limpar_texto(texto)
    res.tipo = identificar_tipo(t)
    tl = t.lower()

    # --- atos sem identificacao individual -------------------------------
    if res.tipo == "vacancia":
        res.categoria = CAT_GERAL
        res.motivos.append("declaracao de vacancia de cargo, sem servidor identificado")
        return res
    if (res.tipo == "determinacao"
            and re.search(r"NAO\s+CONSIDERAR\s+COMO\s+TITULO", norm_upper(t))):
        res.categoria = CAT_GERAL
        res.motivos.append("regra geral de contagem de titulos, sem servidor individual")
        return res
    if (res.tipo == "anulacao"
            and re.search(r"DECLAROU\s+VAGO|DECLARACAO\s+DE\s+VACANCIA", norm_upper(t))):
        res.categoria = CAT_GERAL
        res.motivos.append("anulacao de vacancia de cargo, sem servidor individual")
        return res

    nomes: List[str] = []
    alertas: List[str] = []
    verificar_extras = True

    if "MATR NOME CARGO" in t:
        res.tipo += "/tabela"
        nomes, alertas = extrair_tabela(t)
        verificar_extras = False
    elif "ordem de classifica" in tl:
        res.tipo += "/concurso"
        nomes, alertas = extrair_candidatos(t)
        verificar_extras = False
    elif (res.tipo in {"nomeacao", "exoneracao", "relotacao", "designacao"}
          and not eh_ato_de_comissao(t)
          and re.search(r"(?:abaixo\s+relacionad[oa]s?|seguintes\s+(?:servidores?|candidatos?|pessoas)|"
                        r"conforme\s+rela[cç][aã]o\s+abaixo|candidatos?\s*,|"
                        r"servidores?\s+relacionad[oa]s?\s+abaixo\s*:?)", t, re.I)):
        res.tipo += "/lista"
        nomes, alertas = extrair_lista_explicita(t)
        verificar_extras = False
    elif re.search(r"pens[ãa]o", tl) and re.search(r"instituidor|falecid|vi[úu]v", tl):
        res.tipo += "/pensao"
        nomes, alertas = extrair_pensao(t)
        verificar_extras = False
        if res.tipo.startswith(("retificacao", "anulacao", "revogacao")) and nomes:
            alertas.append("retificacao de pensao: confirmar se o alvo e o instituidor")
    elif eh_ato_de_comissao(t):
        res.tipo += "/comissao"
        nomes, alertas = extrair_comissao(t, res.tipo)
        verificar_extras = False
    else:
        mencoes = localizar_mencoes(t)
        validas = [m for m in mencoes if m.valido]
        if not validas:
            mencoes = localizar_mencoes_sem_tratamento(t)
            validas = [m for m in mencoes if m.valido]
            if validas:
                alertas.append("servidor identificado sem tratamento (Sr./servidor): conferir")
        if not validas:
            resolvido = None
            if (_usar_ref and RESOLVER_POR_REFERENCIA and corpus
                    and res.tipo in _TIPOS_COM_REFERENCIA):
                resolvido = _resolver_por_referencia(t, corpus, res)
            if resolvido:
                res.nomes = resolvido
                return res
            res.categoria = CAT_FALHA
            res.motivos.append("nenhum nome de servidor identificado no texto")
            return res

        subst = extrair_com_substituicao(t, mencoes)
        if subst:
            res.tipo += "/substituicao"
            nomes, alertas, _ = subst
            g = RE_GATILHO_SUBST.search(t)
            explicados = {n.upper() for n in nomes} | {
                m.nome.upper() for m in validas if m.inicio >= g.start()
            }
        else:
            primeira = validas[0]
            if primeira.plural:
                res.tipo += "/multiplos"
                nomes, alertas = extrair_plural(t, primeira)
            else:
                nomes = [primeira.nome]
            explicados = {n.upper() for n in nomes}

        if verificar_extras:
            extras = [m.nome for m in validas if m.nome.upper() not in explicados]
            if extras and not (len(nomes) > 1 and primeira_plural_cobre(nomes, extras)):
                alertas.append("outras pessoas citadas nao classificadas: "
                               + "; ".join(_dedup(extras)))

    # --- validacao final -------------------------------------------------
    validos = []
    for n in nomes:
        ok, motivo = validar_nome(n)
        (validos.append(n) if ok else alertas.append(motivo))
    res.nomes = _dedup(validos)
    res.alertas = alertas
    if not res.nomes:
        res.categoria = CAT_FALHA
        res.motivos.append("nao foi possivel identificar o servidor com seguranca")
    return res


def _resolver_por_referencia(t: str, corpus: Dict[str, str],
                             res: ResultadoServidor) -> Optional[List[str]]:
    """Retificacao/revogacao sem nome: usa o servidor da portaria referenciada
    (so se a referencia for unica, estiver no acervo e tiver um unico servidor)."""
    refs = {f"{int(n)}-{a}" for n, a in _RE_REF_PORTARIA.findall(t)}
    if len(refs) != 1:
        return None
    chave = next(iter(refs))
    alvo = corpus.get(chave)
    if not isinstance(alvo, str):
        res.motivos.append(f"portaria referenciada {chave} fora do acervo")
        return None
    sub = _interpretar_servidores(alvo, None, _usar_ref=False)
    if len(sub.nomes) != 1:
        res.motivos.append(f"portaria referenciada {chave} tem {len(sub.nomes)} servidores: ambiguo")
        return None
    res.alertas.append(f"servidor obtido da portaria referenciada {chave}")
    return sub.nomes


# ==========================================================================
# 6. CATEGORIAS
# ==========================================================================
CATEGORIAS = [
    "Férias Prêmio", "Abono Permanência", "Licença Saúde", "Licença Gestante",
    "Licença Família", "Licença Sem Remuneração", "Licença Atividade Política",
    "Licença Adoção", "Pensão Por Morte", "Nomeação", "Exoneração", "Demissão",
    "Vacância", "Relotação", "Designação", "Aplicar Pena", "Averbação",
    "Retificação", "Apostilamento", "Constituir Comissão", "Tornar Sem Efeito",
    "Aposentadoria", "Cessão", "Suspensão de Aposentadoria",
    "Destituição de Membro de Comissão", "Reenquadramento", "Interrupção",
    "Afastamento Temporário", "Prorrogação",
    # incluidas na ampliacao (atos recorrentes que nao cabiam nas anteriores)
    "Readaptação", "Reintegração", "Recondução", "Alteração de Comissão",
    "Licença Remunerada", "Determinação",
]

# Verbo principal -> categoria direta
POR_VERBO = {
    "APOSENTAR": "Aposentadoria",
    "TRANSFERIR": "Relotação",
    "LOTAR": "Relotação",
    "RETIRAR": "Retificação",
    "CANCELAR": "Tornar Sem Efeito",
    "ANULAR": "Tornar Sem Efeito",
    "COLOCAR": "Cessão",
    "NAO CONSIDERAR": "Determinação",
    "NOMEAR": "Nomeação",
    "EXONERAR": "Exoneração",
    "DISPENSAR": "Exoneração",               # dispensa de funcao gratificada
    "DEMITIR": "Demissão",
    "DECLARAR VAGO": "Vacância",
    "RELOTAR": "Relotação",
    "DESIGNAR": "Designação",
    "APLICAR": "Aplicar Pena",
    "IMPUTAR": "Aplicar Pena",
    "RETIFICAR": "Retificação",
    "TORNAR SEM EFEITO": "Tornar Sem Efeito",
    "REVOGAR": "Tornar Sem Efeito",          # Revogacao (prioridade)
    "INTERROMPER": "Interrupção",            # Interrupcao (prioridade)
    "DISPONIBILIZAR": "Cessão",
    "CEDER": "Cessão",
    "PRORROGAR": "Prorrogação",
    "READAPTAR": "Readaptação",
    "REINTEGRAR": "Reintegração",
    "RECONDUZIR": "Recondução",
    "REENQUADRAR": "Reenquadramento",
    "RECLASSIFICAR": "Reenquadramento",
    "AVERBAR": "Averbação",
    "APOSTILAR": "Apostilamento",
}

# Categorias PRIORITARIAS: decididas pelo verbo, valem mesmo que o assunto do
# ato seja de outra categoria.
PRIORITARIAS = {"Tornar Sem Efeito", "Interrupção"}

# Verbo + assunto exigido (texto sem acentos) -> categoria
POR_VERBO_E_ASSUNTO = {
    "SUSPENDER": [(r"APOSENTADORIA", "Suspensão de Aposentadoria")],
    "DESTITUIR": [(r"MEMBRO\s+DA\s+COMISSAO|COMISSAO", "Destituição de Membro de Comissão")],
    "DETERMINAR": [(r"ENQUADRAMENTO", "Reenquadramento")],
}

# Objeto do ato (texto sem acentos, maiusculo) -> categoria. Vale a ocorrencia
# mais proxima do inicio; em empate, a ordem da lista (mais especifico primeiro).
POR_OBJETO: List[Tuple[str, str]] = [
    (r"FERIAS[\s-]+PREMIO", "Férias Prêmio"),
    (r"ABONO\s+(?:DE\s+)?PERMANENCIA", "Abono Permanência"),
    (r"PENSAO\s+POR\s+MORTE", "Pensão Por Morte"),
    (r"LICENCA\s+PARA\s+ATIVIDADE\s+POLITICA", "Licença Atividade Política"),
    (r"LICENCA\s+SEM\s+(?:VENCIMENTOS?|REMUNERACAO)", "Licença Sem Remuneração"),
    (r"LICENCA\s+POR\s+(?:MOTIVO\s+DE\s+)?DOENCA\s+EM\s+PESSOA\s+DA\s+FAMILIA", "Licença Família"),
    (r"LICENCA\s+PARA\s+TRATAMENTO\s+DE\s+(?:SUA\s+)?SAUDE", "Licença Saúde"),
    (r"REPOUSO.{0,4}A\s+GESTANTE|LICENCA\s+(?:REMUNERADA\s+)?(?:A\s+)?GESTANTE|LICENCA\s+(?:REMUNERADA\s+)?(?:A\s+)?GESTACAO|BENEFICIO\s+(?:DE\s+)?GESTACAO", "Licença Gestante"),
    (r"LICENCA\s+A\s+ADOTANTE", "Licença Adoção"),
    (r"LICENCA\s+REMUNERADA", "Licença Remunerada"),
    (r"ACOMPANHAR\s+O\s+CONJUGE", "Licença Sem Remuneração"),
    (r"AVERBACAO", "Averbação"),
    (r"APOSTILAMENTO", "Apostilamento"),
    (r"AFASTAMENTO\s+TEMPORARIO", "Afastamento Temporário"),
    (r"APOSENTADORIA", "Aposentadoria"),
]
_OBJETO_FERIAS = "Férias Prêmio"

# Verbos cuja categoria vem do objeto
VERBOS_DE_OBJETO = {"CONCEDER", "AUTORIZAR", "CONVERTER"}


def _por_objeto(texto_norm: str) -> Optional[str]:
    trecho = texto_norm[:320]
    melhor = None
    for idx, (padrao, cat) in enumerate(POR_OBJETO):
        m = re.search(padrao, trecho)
        if m and (melhor is None or (m.start(), idx) < melhor[0]):
            melhor = ((m.start(), idx), cat)
    if melhor is None:
        return None
    cat = melhor[1]
    if cat == _OBJETO_FERIAS and re.search(r"CONVERSAO|CONVERTER", trecho):
        return CATEGORIA_CONVERSAO_FERIAS
    return cat


def categorizar(texto: str) -> Dict[str, object]:
    """Retorna {'categoria', 'verbo', 'confianca', 'motivo'}."""
    c = classificar_verbos(texto)
    saida: Dict[str, object] = {"categoria": None, "verbo": None,
                                "confianca": "baixa", "motivo": ""}
    if not c.verbos:
        saida["motivo"] = "verbo principal nao identificado"
        return saida
    verbo = c.verbos[0]
    saida["verbo"] = c.verbos if len(c.verbos) > 1 else verbo
    if len(c.verbos) > 1:
        saida["motivo"] = "multiplas acoes: categoria da acao principal (a primeira)"

    t = _t_norm(texto)
    conf = c.confianca

    # Comissao: sobrepoe NOMEAR/DESIGNAR quando o ato constitui uma comissao
    if verbo in ("NOMEAR", "DESIGNAR", "INSTITUIR", "CONSTITUIR") and eh_ato_de_comissao(t):
        saida.update(categoria="Constituir Comissão", confianca=conf)
        return saida
    if verbo == "SUBSTITUIR":
        if RE_COMISSAO_ATO.search(t[:420]):
            saida.update(categoria="Alteração de Comissão", confianca=conf)
        else:
            saida["motivo"] = "SUBSTITUIR fora de comissao: sem categoria correspondente"
        return saida

    if verbo in POR_VERBO:
        saida.update(categoria=POR_VERBO[verbo], confianca=conf)
        return saida

    if verbo in VERBOS_DE_OBJETO:
        cat = _por_objeto(t)
        if cat:
            saida.update(categoria=cat, confianca=conf)
        else:
            saida["motivo"] = f"{verbo} de objeto fora da lista de categorias"
        return saida

    if verbo in POR_VERBO_E_ASSUNTO:
        for padrao, cat in POR_VERBO_E_ASSUNTO[verbo]:
            if re.search(padrao, t[:400]):
                saida.update(categoria=cat, confianca=conf)
                return saida
        if verbo == "DETERMINAR":
            saida.update(categoria="Determinação", confianca=conf)
            return saida
        saida["motivo"] = f"{verbo} sobre assunto fora da lista de categorias"
        return saida

    saida["motivo"] = f"verbo {verbo} sem categoria correspondente"
    return saida


# ==========================================================================
# 7. SECRETARIAS E ORGAOS
# ==========================================================================
# Cadastro de APOIO: a deteccao nao depende so dele. Alem das siglas fixas, o
# programa aprende, do proprio Resultado.JSON, as equivalencias que os textos
# estabelecem ("Secretaria ... - SIGLA").

SIGLAS_CADASTRADAS = {
    "SEMS", "SEDUC", "SARH", "SEGOV", "SEMASCAD", "SEDES", "SEMEAR", "SEMCI",
    "SEPLAN", "SEFIN", "SELT", "SEMMA", "PGM", "DMTT",
    # evidenciadas no acervo de 2009
    "SEG", "SEDESO", "SEMAP", "SELTC", "SESP", "SEMA", "SEMOSP", "SIC",
}
# Tokens em caixa alta que nunca devem ser tratados como sigla.
SIGLAS_IGNORADAS = {"CARGO", "SERVICO", "MATR", "NOME", "PERIODO", "GOZO",
                    "SECRETARIA", "SENHOR", "SENHORES", "SEGUINTE", "SEMANA"}

# Nomes padronizados para a saída. A chave também aceita abreviações usuais
# encontradas nos textos das portarias.
SIGLAS_POR_NOME = {
    "departamento municipal de transporte e transito": "DMTT",
    "procuradoria geral do municipio": "PGM",
    "secretaria de controle interno": "SEMCI", "secretaria municipal de controle interno": "SEMCI",
    "secretaria de governo": "SEGOV", "secretaria municipal de governo": "SEGOV",
    "secretaria de administracao e recursos humanos": "SARH",
    "secretaria da administracao e recursos humanos": "SARH",
    "secretaria municipal de administracao e recursos humanos": "SARH",
    "secretaria municipal da administracao e recursos humanos": "SARH",
    "secretaria municipal de administracao e recurso humanos": "SARH",
    "secretaria municipal da administracao e recurso humanos": "SARH",
    "secretaria municipal de adminnistracao e recursos humanos": "SARH",
    "secretaria municipal da adminnistracao e recursos humanos": "SARH",
    # Cadastro.chave_nome remove "municipal", portanto inclua a forma
    # normalizada do erro de grafia encontrado na Portaria 154-1996.
    "secretaria da adminnistracao e recursos humanos": "SARH",
    "secretaria de educacao": "SEDUC", "secretaria municipal de educacao": "SEDUC",
    "secretaria da educacao": "SEDUC", "secretaria municipal da educacao": "SEDUC",
    "secretaria da eduacacaoe": "SEDUC",
    "secretaria municipal da eduacacaoe": "SEDUC",
    "secretaria de esportes lazer turismo e cultura": "SELTC",
    "secretaria municipal de esportes lazer": "SELTC",
    "secretaria de esportes lazer": "SELTC",
    "secretaria de esporte lazer turismo e cultura": "SELTC",
    "secretaria de esportes turismo lazer e cultura": "SELTC",
    "secretaria de financas": "SEFIN", "secretaria municipal de financas": "SEFIN",
    "secretaria de planejamento e coordenacao": "SEPLAN",
    "secretaria municipal de planejamento e coordenacao": "SEPLAN",
    "secretaria do planejamento e coordenacao": "SEPLAN",
    "secretaria municipal do planejamento e coordenacao": "SEPLAN",
    "secretaria de esportes": "SESP",
    "secretaria do desenvolvimento sustentado": "SEDES",
    "secretaria de desenvolvimento sustentado": "SEDES",
    "secretaria do desenvolvimento sustento": "SEDES",
    "secretaria de desenvolvimento sustento": "SEDES",
    "secretaria do desenvolvimento sustetado": "SEDES",
    "secretaria de desenvolvimento sustetado": "SEDES",
    "secretaria municipal do desenvolvimento sustento": "SEDES",
    "secretaria municipal do desenvolvimento sustetado": "SEDES",
    "secretaria do meio rural": "SEMEAR", "secretaria de meio rural": "SEMEAR",
    "secretaria da saude": "SEMS", "secretaria de saude": "SEMS",
    "camara": "Câmara Municipal",
    "fundo de previdencia": "Fundo de Previdência",
}

# Denominacoes oficiais de orgaos que nao sao "Secretaria ..." (regex, nome canonico|None)
ORGAOS: List[Tuple[str, Optional[str]]] = [
    (r"Procuradoria\s+Geral\s+do\s+Munic[ií]pio", "Procuradoria Geral do Município"),
    (r"Departamento\s+Municipal\s+de\s+Transporte\s+e\s+Tr[aâ]nsito",
     "Departamento Municipal de Transporte e Trânsito"),
    (r"C[aâ]mara\s+Municipal\s+de\s+Tr[eê]s\s+Cora[cç][oõ]es", "Câmara Municipal de Três Corações"),
    (r"C[aâ]mara\s+Municipal", None),
    (r"Fundo\s+de\s+Previd[eê]ncia(?:\s+(?:dos\s+Servidores\s+P[uú]blicos\s+do\s+"
     r"Munic[ií]pio|Municipal))?(?:\s+de\s+Tr[eê]s\s+Cora[cç][oõ]es)?", None),
    (r"Cart[óo]rio\s+d[ao]\s+\d+\s*[ªaº]\.?\s+Zona\s+Eleitoral(?:\s+de\s+Tr[eê]s\s+Cora[cç][oõ]es)?", None),
    (r"Funda[cç][aã]o\s+Hospitalar\s+do\s+Estado\s+de\s+Minas\s+Gerais",
     "Fundação Hospitalar do Estado de Minas Gerais"),
]
RE_ORGAOS = [(re.compile(p, re.I), canon) for p, canon in ORGAOS]
ORGAO_CANONICO = {dobrar(c): c for _, c in ORGAOS if c}

SUP = "A-ZÀ-ÖØ-Þ"
SLOW = "a-zà-öø-ÿ"
LETRA = "A-Za-zÀ-ÿ"

_CONECT = r"(?:de|do|da|dos|das|e)"
_PALAVRA = rf"[{SUP}][{SUP}{SLOW}’']*\.?"
# "Secretaria [Municipal] de|da|do ... Nome" (caixa mista OU alta, virgulas)
RE_SEC = re.compile(
    rf"(?<![{LETRA}])(?i:secretaria|sec\.)(?:\s+(?i:municipal))?\s+(?i:de|do|da|dos|das)\b"
    rf"((?:\s+{_CONECT}\b|\s+{_PALAVRA}|,\s+{_PALAVRA})+)"
)
RE_EQUIV = re.compile(rf"\s*([-–—(])\s*([A-Z]{{2,10}})\b(?!\s+[{SUP}]{{2,}})\)?")

# orgao "da X para a Y" (relotacao); X/Y: sigla, denominacao em caixa alta ou mista
_ORG_REL = rf"{_PALAVRA}(?:\s+(?:(?:de|do|da|dos|das|e)\s+)?{_PALAVRA})*"
RE_PAR_LOTACAO = re.compile(
    rf"(?<![{LETRA}])d[ao]s?\s+(?P<o>{_ORG_REL})\s+para\s+(?:(?:a|o|à|ao)\s+)?(?P<d>{_ORG_REL})"
    rf"(?=\s*[,.;]|\s*$|\s+(?:a\s+partir|com\s+efeitos))"
)

# Padroes estruturais que revelam siglas (inclusive nao cadastradas)
_TOK = r"([A-Za-z]{3,10})"
RE_ESTRUTURAIS = [
    re.compile(rf"lotad[oa]s?(?:\(a\))?\s+(?:n[ao]s?|à|a|em)\s+{_TOK}\b", re.I),
    re.compile(rf"disposi[cç][aã]o\s+d[ao]\s+{_TOK}\b", re.I),
    re.compile(rf"responder\s+pel[ao]\s+{_TOK}\b", re.I),
    re.compile(rf"secret[aá]ri[oa]\s+(?:adjunt[oa]\s+)?d[aeo]s?\s+{_TOK}\b", re.I),
    re.compile(rf"ler-se\s+{_TOK}\s+no\s+local\s+onde\s+(?:est[aá]\s+)?escrit[oa]\s+{_TOK}\b", re.I),
]
RE_CORRECAO = re.compile(
    rf"ler-se\s+(?:a\s+|o\s+)?({_TOK[1:-1]})\s+no\s+local\s+onde\s+(?:est[aá]\s+)?escrit[oa]\s+(?:a\s+|o\s+)?({_TOK[1:-1]})\b",
    re.I,
)
_RE_SIGLA_PROVAVEL = re.compile(r"S[A-Z]{2,7}")

# Nomes de pessoas (somente caixa alta, como nas portarias)
TOKEN_UP = rf"[{SUP}][{SUP}’'´\.]*(?![{SLOW}])"
NOME = rf"{TOKEN_UP}(?:\s+{TOKEN_UP})+"
LB = rf"(?<![{LETRA}’'])"
RE_NOME_TITULO = re.compile(
    rf"{LB}(?i:Sr\.?|Sr[ªa]\.?|Srta\.?|Dr[a]?\.?|Senhor[a]?|Senhores|servidor[a]?e?s?|candidat[oa]s?)\s+(?:(?i:Dr[a]?\.?)\s+)?({NOME})"
)
RE_NOME_MATRICULA = re.compile(rf"{LB}({NOME}),?\s+(?i:matr[ií]culas?)\b")
RE_NOME_LISTA = re.compile(rf"(?:^|\s)\d{{1,3}}\s*[–-]\s*({NOME})\s*[–-]\s*\d")
RE_NOME_TRACO = re.compile(rf"{LB}({NOME})\s*[–-]\s*$")
RE_ENTRE_NOMES = re.compile(r"^[\s,;]*(?:matr[ií]culas?\s*(?:n[ºo°]\.?\s*)?[\d\s,e]*)?[\s,;e]*$")

CONTEXTOS_COM_SERVIDOR = {"lotacao", "origem_lotacao", "destino_lotacao",
                          "designacao", "cargo"}


@dataclass
class Cadastro:
    """Equivalencias de apoio: siglas conhecidas e nome completo -> sigla."""
    siglas: Set[str] = field(default_factory=lambda: set(SIGLAS_CADASTRADAS))
    nome_sigla: Dict[str, str] = field(default_factory=dict)

    @staticmethod
    def chave_nome(nome: str) -> str:
        nome = dobrar(nome).replace(" municipal", "")
        nome = re.sub(r"[^a-z0-9]+", " ", nome)
        return re.sub(r"\s+", " ", nome).strip()

    def sigla_do_nome(self, nome: Optional[str]) -> Optional[str]:
        if not nome:
            return None
        chave = self.chave_nome(nome)
        if chave.startswith("camara municipal") or chave.startswith("camara "):
            return "Câmara Municipal"
        if chave.startswith("fundo de previdencia"):
            return "Fundo de Previdência"
        return SIGLAS_POR_NOME.get(chave) or self.nome_sigla.get(chave)


def _parece_sigla(tok: str, conhecidas: Set[str]) -> bool:
    if tok in SIGLAS_IGNORADAS or not tok.isascii() or not tok.isupper():
        return False
    return tok in conhecidas or bool(_RE_SIGLA_PROVAVEL.fullmatch(tok))


def chave_canonica(m: "MencaoOrgao") -> str:
    return m.sigla.upper() if m.sigla else dobrar(m.nome or m.texto)


@dataclass
class MencaoOrgao:
    inicio: int
    fim: int
    texto: str
    sigla: Optional[str] = None
    nome: Optional[str] = None
    abreviado: bool = False
    cadastrada: bool = True
    contexto_fixo: Optional[str] = None
    prioridade: int = 1

    @property
    def identificacao(self) -> str:
        return self.sigla or self.nome or self.texto


@dataclass
class Pessoa:
    inicio: int
    fim: int
    nome: str


# --------------------------------------------------------------------------
# 7.1 Deteccao de mencoes
# --------------------------------------------------------------------------
def _detectar_nomes_completos(texto: str, conhecidas: Set[str]) -> List[MencaoOrgao]:
    achados: List[MencaoOrgao] = []
    for m in RE_SEC.finditer(texto):
        palavras = m.group(1).replace(",", " ").split()
        if not any(p[0].isupper() for p in palavras):
            continue  # ex.: "secretaria de lotacao" (expressao generica, nao e nome)
        nome = texto[m.start():m.end()]
        while True:  # remove conectivos finais
            novo = re.sub(r"\s+(?:de|do|da|dos|das|e)$", "", nome)
            if novo == nome:
                break
            nome = novo
        nome = nome.rstrip(",")
        if nome.endswith(".") and len(nome.split()[-1]) > 4:
            nome = nome[:-1]
        fim = m.start() + len(nome)
        sigla = None
        # "Secretaria Municipal de SAUDE SEMS" / "Secretaria Municipal de SELTC"
        toks = nome.split()
        if toks and _parece_sigla(toks[-1], conhecidas) and toks[-1] in conhecidas:
            sigla = toks[-1]
            nome = " ".join(toks[:-1])
            if re.fullmatch(r"(?i:secretaria|sec\.)(?:\s+(?i:municipal))?\s+(?i:de|do|da|dos|das)", nome):
                nome = ""
        abreviado = bool(re.search(rf"\b[{SUP}][{SLOW}]{{0,3}}\.", nome))
        mencao = MencaoOrgao(m.start(), fim, texto[m.start():fim], sigla=sigla,
                             nome=nome or None, abreviado=abreviado)
        if sigla is None:
            eq = RE_EQUIV.match(texto, fim)
            if eq and _parece_sigla(eq.group(2), conhecidas):
                mencao.sigla = eq.group(2)
                mencao.fim = eq.end()
                mencao.texto = texto[mencao.inicio:mencao.fim]
                mencao.cadastrada = eq.group(2) in conhecidas
        achados.append(mencao)
    return achados


def _detectar_orgaos(texto: str, conhecidas: Set[str]) -> List[MencaoOrgao]:
    achados = []
    for rx, canon in RE_ORGAOS:
        for m in rx.finditer(texto):
            nome = canon or normalizar_espacos(m.group(0))
            men = MencaoOrgao(m.start(), m.end(), m.group(0), nome=nome)
            eq = RE_EQUIV.match(texto, m.end())
            if eq and _parece_sigla(eq.group(2), conhecidas | {eq.group(2)}) and len(eq.group(2)) >= 3:
                men.sigla = eq.group(2)
                men.fim = eq.end()
                men.texto = texto[men.inicio:men.fim]
            achados.append(men)
    return achados


def _detectar_pares_lotacao(texto: str, conhecidas: Set[str]) -> List[MencaoOrgao]:
    """'da X para a Y': origem e destino, inclusive denominacoes sem sigla
    (da SAUDE para a SEMA; da PROCURADORIA GERAL para a SEG)."""
    achados = []
    for m in RE_PAR_LOTACAO.finditer(texto):
        for grupo, ctx in (("o", "origem_lotacao"), ("d", "destino_lotacao")):
            ini, fim = m.span(grupo)
            org = m.group(grupo)
            if org.endswith(".") and org[:-1].isupper():   # ponto final da frase
                org, fim = org[:-1], fim - 1
            if _parece_sigla(org, conhecidas) and org in conhecidas | {org}:
                men = MencaoOrgao(ini, fim, org, sigla=org, contexto_fixo=ctx,
                                  cadastrada=org in conhecidas, prioridade=0)
            else:
                canon = ORGAO_CANONICO.get(dobrar(org))
                men = MencaoOrgao(ini, fim, org, nome=canon or org, contexto_fixo=ctx,
                                  prioridade=0)
            achados.append(men)
    return achados


def _detectar_siglas(texto: str, conhecidas: Set[str]) -> List[MencaoOrgao]:
    achados: Dict[int, MencaoOrgao] = {}
    # a) siglas conhecidas em caixa alta, em qualquer posicao
    for m in re.finditer(rf"(?<![{LETRA}])[A-Z]{{3,10}}(?![{LETRA}])", texto):
        if m.group(0) in conhecidas:
            achados[m.start()] = MencaoOrgao(m.start(), m.end(), m.group(0), sigla=m.group(0))
    # b) padroes estruturais (conhecidas em qualquer grafia; desconhecidas so se
    #    parecerem sigla: 'S' + 2 a 7 letras maiusculas)
    for rx in RE_ESTRUTURAIS:
        for m in rx.finditer(texto):
            for g in range(1, (rx.groups or 0) + 1):
                tok = m.group(g)
                ini, fim = m.span(g)
                if ini in achados:
                    continue
                if tok.upper() in conhecidas:
                    achados[ini] = MencaoOrgao(ini, fim, tok, sigla=tok.upper())
                elif (_parece_sigla(tok, conhecidas)
                      and not re.match(rf"\s+[{SUP}]{{2,}}", texto[fim:])):
                    achados[ini] = MencaoOrgao(ini, fim, tok, sigla=tok, cadastrada=False)
    return list(achados.values())


def detectar_mencoes(texto: str, conhecidas: Set[str]) -> List[MencaoOrgao]:
    todas = (_detectar_pares_lotacao(texto, conhecidas)
             + _detectar_nomes_completos(texto, conhecidas)
             + _detectar_orgaos(texto, conhecidas)
             + _detectar_siglas(texto, conhecidas))
    todas.sort(key=lambda m: (m.inicio, -(m.fim - m.inicio), m.prioridade))
    mantidas: List[MencaoOrgao] = []
    for m in todas:
        if mantidas and m.inicio < mantidas[-1].fim:
            continue  # sobreposta
        mantidas.append(m)
    return mantidas


# --------------------------------------------------------------------------
# 7.2 Pessoas (usadas so para associar servidor x secretaria / revisao)
# --------------------------------------------------------------------------
def detectar_pessoas(texto: str) -> Tuple[List[Pessoa], List[Pessoa]]:
    """Retorna (todas_as_pessoas, pessoas_de_lista_numerada_de_candidatos)."""
    achados: Dict[int, Pessoa] = {}

    def add(m):
        nome = normalizar_espacos(m.group(1)).rstrip(".")
        achados.setdefault(m.end(1), Pessoa(m.start(1), m.end(1), nome))

    lista: List[Pessoa] = []
    for m in RE_NOME_LISTA.finditer(texto):
        p = Pessoa(m.start(1), m.end(1), normalizar_espacos(m.group(1)))
        lista.append(p)
        achados[m.end(1)] = p
    for rx in (RE_NOME_TITULO, RE_NOME_MATRICULA):
        for m in rx.finditer(texto):
            add(m)
    pessoas = sorted(achados.values(), key=lambda p: (p.inicio, -p.fim))
    limpas: List[Pessoa] = []
    for p in pessoas:
        if limpas and p.inicio < limpas[-1].fim:
            continue
        limpas.append(p)
    return limpas, lista


def _cadeia(pessoas: List[Pessoa], idx: int, dobrado: str, sentido: int) -> List[Pessoa]:
    cadeia = [pessoas[idx]]
    j = idx
    while True:
        k = j + sentido
        if k < 0 or k >= len(pessoas):
            break
        a, b = (pessoas[k], pessoas[j]) if sentido < 0 else (pessoas[j], pessoas[k])
        if not RE_ENTRE_NOMES.match(dobrado[a.fim:b.inicio]):
            break
        cadeia.append(pessoas[k])
        j = k
    return sorted(cadeia, key=lambda p: p.inicio)


# --------------------------------------------------------------------------
# 7.3 Classificacao do contexto
# --------------------------------------------------------------------------
def classificar(texto: str, dobrado: str, m: MencaoOrgao,
                correcoes: Dict[int, Tuple[str, str]]) -> Tuple[str, Optional[str], Optional[str]]:
    """Retorna (contexto, detalhe, servidor_forcado)."""
    if m.contexto_fixo:
        return m.contexto_fixo, None, None
    if m.inicio in correcoes:
        ctx, det = correcoes[m.inicio]
        return ctx, det, None

    ini = m.inicio
    cauda = dobrado[max(0, ini - 70):ini]
    janela = dobrado[max(0, ini - 170):ini].rsplit(";", 1)[-1]
    clausula = janela.rsplit(",", 1)[-1]
    relot = "relot" in dobrado

    # relotacao (sem o par "da X para a Y")
    if relot and re.search(r"\bd[ao]s?\s+$", cauda):
        return "origem_lotacao", None, None
    if relot and re.search(r"\bpara\s+(?:a|o|à|ao)?\s*$", cauda):
        return "destino_lotacao", None, None
    # cargo de Secretario (ex.: "Secretario adjunto do SEMASCAD") / Diretor do Departamento
    if re.search(r"secretari[oa]\s+(?:adjunt[oa]\s+)?(?:municipal\s+)?d[aeo]s?\s+$", cauda):
        return "cargo", None, None
    if re.search(r"diretor[a]?\s+d[aeo]s?\s+$", cauda):
        return "cargo", None, None
    # referencia administrativa (documento/processo/beneficiario, nao lotacao)
    if (re.search(r"(?:elaborad|expedid|emitid|encaminhad|fornecid|lavrad)[oa]s?\s+"
                  r"(?:pel[ao]s?|por)\s+(?:a\s+|o\s+)?$", cauda)
            or re.search(r"solicita[cç][aã]o\s+d[oa]\s+$", cauda)
            or re.search(r"em\s+favor\s+d[oa]\s+$", cauda)
            or re.search(r"recebimento desta portaria|assinada pel", janela)):
        return "mencao_administrativa", None, None
    # a disposicao
    if re.search(r"disposicao\s+d[ao]\s+$", cauda):
        return "outra", "a_disposicao", None
    # cessao: "sob responsabilidade (e onus) da Camara..."
    if re.search(r"responsabilidade\s+(?:e\s+onus\s+)?d[ao]s?\s+$", cauda):
        return "destino_lotacao", "cessao", None
    # lotacao
    if re.search(r"lotad[oa]s?(?:\(a\))?\s+(?:n[ao]s?|a|em)?\s*$", cauda):
        return "lotacao", None, None
    # vinculo
    if re.search(r"(?:junto\s+(?:a|ao|à)|vinculad[oa]s?\s+(?:a|ao|à))\s+(?:[a-z ]{0,60})?$", cauda):
        return "lotacao", "vinculo", None
    # designacao
    if (re.search(r"responder\s+pel[ao]\s+(?:diretoria\s+d[aeo]\s+)?$", cauda)
            or re.search(r"sob\s+(?:a\s+)?responsabilidade\s+d[ao]\s+$", cauda)):
        return "designacao", None, None
    if m.nome and not m.sigla:
        mt = RE_NOME_TRACO.search(texto[max(0, ini - 90):ini])
        if mt:
            return "designacao", None, normalizar_espacos(mt.group(1))
    # retorno ao orgao de origem
    if re.search(r"retornand|voltando", janela) and re.search(r"\b[aà]\s+$", cauda):
        return "outra", "retorno_ao_orgao_de_origem", None
    # cargo/funcao
    if re.search(r"\bd[aeo]s?\s+$", cauda) and re.search(r"\bcargo\b|funcao", clausula):
        return "cargo", None, None
    # secretaria do proprio ato ("Secretario da Secretaria Municipal de X - SIGLA")
    if m.nome and re.search(r"secretari[oa]\s+(?:adjunt[oa]\s+)?(?:municipal\s+)?(?:d[aeo]s?\s+)?$", cauda):
        return "cargo", None, None
    return "outra", None, None


def detectar_correcoes(texto: str, mencoes: List[MencaoOrgao]) -> Dict[int, Tuple[str, str]]:
    """'devendo ler-se X no local onde esta escrito Y': X = corrigida, Y = anterior."""
    out: Dict[int, Tuple[str, str]] = {}
    mc = RE_CORRECAO.search(texto)
    if not mc:
        return out
    for m in mencoes:
        if m.inicio == mc.start(1):
            out[m.inicio] = ("outra", "lotacao_corrigida")
        elif m.inicio == mc.start(2):
            out[m.inicio] = ("outra", "lotacao_anterior_incorreta")
    return out


# --------------------------------------------------------------------------
# 7.4 Associacao servidor <-> secretaria
# --------------------------------------------------------------------------
def associar_servidores(m: MencaoOrgao, contexto: str, forcado: Optional[str],
                        pessoas: List[Pessoa], lista: List[Pessoa],
                        dobrado: str) -> List[str]:
    if contexto == "mencao_administrativa":
        return []
    if forcado:
        return [forcado]
    if lista and contexto in {"lotacao", "designacao", "cargo"} and m.fim <= lista[0].inicio:
        return [p.nome for p in lista]
    anteriores = [i for i, p in enumerate(pessoas) if p.fim <= m.inicio]
    seguintes = [i for i, p in enumerate(pessoas) if p.inicio >= m.fim]
    if contexto == "cargo" and seguintes:
        i = seguintes[0]
        if m.fim <= pessoas[i].inicio <= m.fim + 45:
            return [p.nome for p in _cadeia(pessoas, i, dobrado, +1)]
    if anteriores:
        return [p.nome for p in _cadeia(pessoas, anteriores[-1], dobrado, -1)]
    if seguintes:
        return [p.nome for p in _cadeia(pessoas, seguintes[0], dobrado, +1)]
    return []


# --------------------------------------------------------------------------
# 7.5 Analise por portaria
# --------------------------------------------------------------------------
def analisar_secretarias(texto: str, cadastro: Optional[Cadastro] = None
                         ) -> Tuple[List[dict], List[str]]:
    """Retorna (itens com contexto, motivos para revisao manual)."""
    cad = cadastro or Cadastro()
    conhecidas = cad.siglas
    texto = normalizar_espacos(texto)
    dobrado = dobrar(texto)
    mencoes = detectar_mencoes(texto, conhecidas)
    if not mencoes:
        return [], []
    pessoas, lista = detectar_pessoas(texto)
    correcoes = detectar_correcoes(texto, mencoes)
    tabela = "matr nome cargo" in dobrado

    revisao: List[str] = []
    saida: List[dict] = []
    vistos = set()
    for m in mencoes:
        contexto, detalhe, forcado = classificar(texto, dobrado, m, correcoes)
        servidores = associar_servidores(m, contexto, forcado, pessoas, lista, dobrado)

        nome_completo = m.nome if (m.nome and not m.abreviado) else None
        if m.abreviado:
            revisao.append(f"denominacao_abreviada_sem_equivalencia: {m.nome}")
        if not m.cadastrada:
            revisao.append(f"sigla_nao_cadastrada: {m.sigla}")
        if contexto == "outra" and not detalhe:
            revisao.append(f"contexto_indefinido: {m.identificacao}")
        if not servidores and contexto in CONTEXTOS_COM_SERVIDOR:
            revisao.append("tabela_com_multiplos_servidores" if tabela
                           else f"servidor_nao_identificado: {m.identificacao}")

        for serv in (servidores or [None]):
            chave = (chave_canonica(m), contexto, detalhe, serv)
            if chave in vistos:
                continue
            vistos.add(chave)
            item = {
                "identificacao": m.identificacao,
                "sigla": m.sigla,
                "nome_completo": nome_completo,
                "contexto": contexto,
                "servidor": f"**{serv}**" if serv else None,
            }
            if detalhe:
                item["detalhe"] = detalhe
            saida.append(item)
    return saida, sorted(set(revisao))


def derivar_cadastro_global(resultado: dict) -> Cadastro:
    """Equivalencias estabelecidas nos textos ("Secretaria ... - SIGLA"):
    siglas novas e mapa nome -> sigla (so nomes com uma unica sigla)."""
    cad = Cadastro()
    achados: Dict[str, Set[str]] = {}
    textos = [normalizar_espacos(t) for t in resultado.values() if isinstance(t, str)]
    for _ in range(2):  # 2a passada ja conhece as siglas aprendidas na 1a
        for texto in textos:
            for m in _detectar_nomes_completos(texto, cad.siglas):
                if m.sigla and m.nome and not m.abreviado:
                    achados.setdefault(Cadastro.chave_nome(m.nome), set()).add(m.sigla.upper())
                    if _parece_sigla(m.sigla, cad.siglas | {m.sigla}):
                        cad.siglas.add(m.sigla.upper())
    cad.nome_sigla = {k: next(iter(s)) for k, s in achados.items() if len(s) == 1}
    return cad


def _ident_item(it: dict, cad: Cadastro) -> str:
    if it.get("sigla"):
        return it["sigla"].upper()
    nome = it.get("nome_completo") or it["identificacao"]
    return cad.sigla_do_nome(nome) or it["identificacao"]


def selecionar_secretarias(itens: List[dict], cad: Cadastro) -> List[str]:
    """Lista de siglas/denominacoes, sem repeticao, na ordem da 1a ocorrencia.
    Fora: referencias administrativas; orgao do cargo (ex.: 'Diretor do
    Departamento ...') quando o servidor tem lotacao explicita."""
    ha_lotacao = any(i["contexto"] in {"lotacao", "origem_lotacao", "destino_lotacao"}
                     for i in itens)
    saida: List[str] = []
    vistos = set()
    for it in itens:
        if it["contexto"] == "mencao_administrativa":
            continue
        if (it["contexto"] == "cargo" and ha_lotacao and not it.get("sigla")
                and not re.match(r"(?i)secretaria|sec\.", it.get("nome_completo") or "")):
            continue
        ident = _ident_item(it, cad)
        k = ident.upper() if ident.isupper() else dobrar(ident)
        if k in vistos:
            continue
        vistos.add(k)
        saida.append(ident)
    return saida


# ==========================================================================
# 8. API PUBLICA E ORQUESTRACAO POR PORTARIA
# ==========================================================================
def formatar_valor(nomes: List[str]):
    if not nomes:
        return None
    marc = [f"**{n}**" for n in nomes]
    return marc[0] if len(marc) == 1 else marc


def chave_ordenacao(k: str):
    m = re.match(r"(\d+)-(\d+)$", k)
    return (int(m.group(2)), int(m.group(1))) if m else (0, 0)


def identificar_servidores(texto: str, corpus: Optional[Dict[str, str]] = None):
    """str (um servidor) | list[str] (varios) | None."""
    return formatar_valor(_interpretar_servidores(texto, corpus).nomes)


def identificar_categoria(texto: str) -> Optional[str]:
    return categorizar(texto)["categoria"]  # type: ignore[return-value]


def identificar_secretarias(texto: str, cadastro: Optional[Cadastro] = None) -> List[str]:
    cad = cadastro or Cadastro()
    itens, _ = analisar_secretarias(texto, cad)
    return selecionar_secretarias(itens, cad)


@dataclass
class Analise:
    registro: dict
    erros: List[str] = field(default_factory=list)
    revisao: List[str] = field(default_factory=list)
    geral: bool = False


def analisar_portaria(texto: str, cadastro: Optional[Cadastro] = None,
                      corpus: Optional[Dict[str, str]] = None) -> Analise:
    """Consolida os tres resultados. Falha em uma identificacao nao impede as demais."""
    cad = cadastro or Cadastro()
    a = Analise({"servidor": None, "categoria": None, "secretarias": []})
    try:
        r = _interpretar_servidores(texto, corpus)
        a.registro["servidor"] = formatar_valor(r.nomes)
        a.geral = r.categoria == CAT_GERAL
        a.revisao += r.alertas + (r.motivos if r.categoria == CAT_FALHA else [])
    except Exception as exc:
        a.erros.append(f"servidor: {type(exc).__name__}: {exc}")
    try:
        c = categorizar(texto)
        a.registro["categoria"] = c["categoria"]
        if c["categoria"] is None:
            a.revisao.append(f"sem categoria: {c['motivo']}")
    except Exception as exc:
        a.erros.append(f"categoria: {type(exc).__name__}: {exc}")
    try:
        itens, rev = analisar_secretarias(texto, cad)
        a.registro["secretarias"] = selecionar_secretarias(itens, cad)
        a.revisao += [x for x in rev if x.startswith(("sigla_nao_cadastrada", "denominacao_abreviada"))]
    except Exception as exc:
        a.erros.append(f"secretarias: {type(exc).__name__}: {exc}")
    return a


def interpretar_portaria(texto: str, cadastro: Optional[Cadastro] = None,
                         corpus: Optional[Dict[str, str]] = None
                         ) -> Tuple[dict, List[str]]:
    a = analisar_portaria(texto, cadastro, corpus)
    return a.registro, a.erros


# ==========================================================================
# 9. ARQUIVO, SAIDA E RELATORIO
# ==========================================================================
def processar_arquivo(caminho_entrada: Path):
    """Retorna (saida, erros, revisao, gerais)."""
    with open(caminho_entrada, "r", encoding="utf-8-sig") as f:
        dados = json.load(f)
    if not isinstance(dados, dict):
        raise ValueError("Resultado.JSON deve conter um dicionario {numero-ano: texto}.")
    try:
        cadastro = derivar_cadastro_global(dados)
    except Exception:
        cadastro = Cadastro()
    corpus = {k: v for k, v in dados.items() if isinstance(v, str)}
    saida: Dict[str, dict] = {}
    erros: Dict[str, List[str]] = {}
    revisao: Dict[str, List[str]] = {}
    gerais: List[str] = []
    for chave, texto in dados.items():
        if not isinstance(texto, str) or not texto.strip():
            saida[chave] = {"servidor": None, "categoria": None, "secretarias": []}
            erros[chave] = ["conteudo vazio ou nao textual"]
            continue
        try:
            a = analisar_portaria(texto, cadastro, corpus)
        except Exception as exc:
            a = Analise({"servidor": None, "categoria": None, "secretarias": []},
                        [f"{type(exc).__name__}: {exc}"])
        saida[chave] = a.registro
        if a.erros:
            erros[chave] = a.erros
        if a.revisao:
            revisao[chave] = a.revisao
        if a.geral:
            gerais.append(chave)
    return saida, erros, revisao, gerais


def salvar_resultado(dados: Dict[str, dict], caminho_saida: Path) -> None:
    temp = caminho_saida.with_name(caminho_saida.name + ".tmp")
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False, indent=4)
            f.write("\n")
        temp.replace(caminho_saida)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _amostra(chaves: List[str], n: int = 25) -> str:
    chaves = sorted(chaves, key=chave_ordenacao)
    return ", ".join(chaves[:n]) + (f" ... (+{len(chaves) - n})" if len(chaves) > n else "")


def imprimir_relatorio(dados: Dict[str, dict], erros: Dict[str, List[str]],
                       destino: Path, revisao: Optional[Dict[str, List[str]]] = None,
                       gerais: Optional[List[str]] = None) -> None:
    revisao = revisao or {}
    gerais = gerais or []
    total = len(dados)
    sem_serv = [k for k, v in dados.items() if v["servidor"] is None]
    falha_serv = [k for k in sem_serv if k not in set(gerais)]
    sem_cat = [k for k, v in dados.items() if v["categoria"] is None]
    sem_sec = [k for k, v in dados.items() if not v["secretarias"]]
    varias = [k for k, v in dados.items() if len(v["secretarias"]) > 1]
    varios_serv = [k for k, v in dados.items() if isinstance(v["servidor"], list)]
    cont: Dict[str, int] = {}
    for v in dados.values():
        if v["categoria"]:
            cont[v["categoria"]] = cont.get(v["categoria"], 0) + 1
    print("=" * 64)
    print("RELATORIO - INTERPRETACAO DAS PORTARIAS")
    print("=" * 64)
    print(f"Portarias processadas ..................: {total}")
    print(f"Servidores identificados ...............: {total - len(sem_serv)}"
          f" (com varios servidores: {len(varios_serv)})")
    print(f"Sem servidor identificado ..............: {len(sem_serv)}")
    print(f"  - atos gerais (sem servidor individual): {len(gerais)}")
    print(f"  - falha de identificacao .............: {len(falha_serv)}")
    print(f"Categorias identificadas ...............: {total - len(sem_cat)}")
    print(f"Sem categoria ..........................: {len(sem_cat)}")
    print(f"Com secretaria identificada ............: {total - len(sem_sec)}")
    print(f"Sem secretaria identificada ............: {len(sem_sec)}")
    print(f"Com mais de uma secretaria .............: {len(varias)}")
    print(f"Portarias com alerta p/ revisao manual .: {len(revisao)}")
    print(f"Erros de processamento .................: {len(erros)}")
    if cont:
        print("-" * 64)
        print("Portarias por categoria:")
        for nome, q in sorted(cont.items(), key=lambda x: -x[1]):
            print(f"  {nome:<36} {q}")
    for titulo, lista in (("Sem servidor (falha)", falha_serv), ("Sem categoria", sem_cat),
                          ("Para revisao", list(revisao))):
        if lista:
            print("-" * 64)
            print(f"{titulo}: {_amostra(lista)}")
    if erros:
        print("-" * 64)
        print("Erros:")
        for k in sorted(erros, key=chave_ordenacao):
            print(f"  {k}: {'; '.join(erros[k])[:200]}")
    print("-" * 64)
    print(f"Arquivo gerado: {destino}")


def main(argv: Optional[List[str]] = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(
        description="Gera Interpretado.JSON (servidor, categoria, secretarias) a partir de Resultado.JSON.")
    ap.add_argument("arquivo", help="caminho completo de Resultado.JSON")
    ap.add_argument("--revisao", metavar="ARQUIVO",
                    help="(opcional) grava os alertas de revisao manual neste arquivo JSON")
    args = ap.parse_args(argv)
    entrada = Path(args.arquivo.strip().strip('"')).expanduser()
    if not entrada.is_file():
        print(f"Arquivo nao encontrado: {entrada}", file=sys.stderr)
        return 1
    try:
        dados, erros, revisao, gerais = processar_arquivo(entrada)
        destino = entrada.parent / NOME_ARQ_SAIDA
        salvar_resultado(dados, destino)
        if args.revisao:
            salvar_resultado(revisao, Path(args.revisao.strip().strip('"')).expanduser())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    imprimir_relatorio(dados, erros, destino, revisao, gerais)
    return 0


if __name__ == "__main__":
    sys.exit(main())
