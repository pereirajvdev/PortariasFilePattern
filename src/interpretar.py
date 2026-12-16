#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interpretador unificado de portarias: servidores, categoria e secretarias.

Uso:
    python src/interpretar.py "C:\\caminho\\Portarias 2008\\Resultado.JSON"

Le o Resultado.JSON informado e grava, na mesma pasta, o Interpretado.JSON:

    {"2-2008": {"servidor": "**NOME**", "categoria": "Ferias Premio",
                "secretarias": ["SEMS"]}, ...}

Tudo e feito localmente, direto sobre o texto de cada portaria. Este arquivo
incorpora as regras de interpretar.py (servidores), categorias.py (+ verbos.py)
e identificar_secretarias.py, sem depender de nenhum deles em tempo de execucao.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

NOME_ARQ_SAIDA = "Interpretado.JSON"

# --------------------------------------------------------------------------
# SERVIDORES - Configuracao
# --------------------------------------------------------------------------

# Em atos de substituicao, incluir tambem o servidor substituido (titular)?
# O substituto (designado) sempre vem primeiro na lista.
INCLUIR_SUBSTITUIDO = True


# --------------------------------------------------------------------------
# Expressoes base
# --------------------------------------------------------------------------

UP = "A-ZÀ-ÖØ-Þ"
LOW = "a-zß-öø-ÿ"
APOS = "’'"

# palavra de nome em caixa mista ou alta (comeca com maiuscula)
_WORD = rf"[{UP}][{UP}{LOW}{APOS}\.\-]*"
# palavra somente em maiusculas
_UWORD = rf"[{UP}][{UP}{APOS}\.\-]*"

NAME_MIXED = rf"{_WORD}(?:\s+(?:(?:de|da|do|das|dos)\s+)?{_WORD})*"
NAME_UPPER = rf"{_UWORD}(?:\s+{_UWORD})+"

# tratamentos / qualificacoes (case-insensitive)
_TRAT = (
    r"(?:srs?|sras?|srtas?)\.?"
    r"|srª"
    r"|senhor(?:es|as?)?"
    r"|servidor(?:es|as?)?(?:\s+p[úu]blic[oa]s?)?"
)
RE_TRAT = re.compile(
    rf"(?<![A-Za-zÀ-ÿ])(?P<trat>(?i:(?:{_TRAT})(?=\s)))\s+(?P<nome>{NAME_MIXED})"
)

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
}
SIGLAS_ORGAOS = {
    "SEMS", "SEDUC", "SEDES", "SEGOV", "SEPLAN", "SEFIN", "SARH", "SEMASCAD",
    "SEMCI", "SEMEAR", "SEMMA", "SELT", "PGM", "DMTT", "CBUQ", "CBQU",
}
PALAVRAS_CARGO_EM_NOME = {
    "COMISSÃO", "COMISSAO", "SECRETARIA", "MATRÍCULA", "MATRICULA", "CARGO",
    "PORTARIA", "FÉRIAS", "LICENÇA", "SERVIÇO", "MUNICIPAL", "ESTATUTO",
}

# inicio de cargo (para separar nome x cargo nas tabelas)
RE_CARGO_INICIO = re.compile(
    r"\b(PROFESSOR|AUXILIAR|AGENTE|AJUDANTE|ASSISTENTE|SUPERVISOR|COORDENADOR|"
    r"ENFERMEIRO|MOTORISTA|SERVENTE|TÉCNICO|TECNICO|PEDREIRO|DENTISTA|"
    r"PSICÓLOGO|PSICOLOGO|BIBLIOTEC[ÁA]RIO|FISCAL|OPERADOR|CHEFE|DIRETOR|"
    r"VICE|FARMAC[ÊE]UTICO|NUTRICIONISTA|ENGENHEIRO|ARQUITETO|MECÂNICO|"
    r"VETERIN[ÁA]RIO|FISIOTERAPEUTA|RECREACIONISTA|OFICIAL)\b"
)

# --------------------------------------------------------------------------
# Estruturas de dados
# --------------------------------------------------------------------------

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


# --------------------------------------------------------------------------
# Funcoes utilitarias
# --------------------------------------------------------------------------

def limpar_texto(texto: str) -> str:
    """Normaliza espacos e remove rotulos de item como 'a - ' no inicio."""
    t = re.sub(r"\s+", " ", texto or "").strip()
    t = re.sub(r"^[a-z]\s*[–-]\s*(?=[A-ZÀ-Þ])", "", t)
    return t


def limpar_nome(nome: str) -> str:
    nome = re.sub(r"\s+", " ", nome).strip()
    return nome.strip(" ,;:.-–\u2013").strip()


def validar_nome(nome: str) -> Tuple[bool, str]:
    """Valida formato do nome. Retorna (ok, motivo)."""
    if not nome:
        return False, "nome vazio"
    if re.search(r"\d", nome):
        return False, f"nome com digitos: {nome!r}"
    palavras = nome.split()
    if len(palavras) < 2:
        return False, f"nome com uma palavra: {nome!r}"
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
        k = n.upper()
        if k not in vistos:
            vistos.add(k)
            saida.append(n)
    return saida


# --------------------------------------------------------------------------
# 1. Tipo de ato
# --------------------------------------------------------------------------

_TIPOS = [
    (r"^declarar\s+vago", "vacancia"),
    (r"^tornar\s+sem\s+efeito", "anulacao"),
    (r"^retificar", "retificacao"),
    (r"^revogar", "revogacao"),
    (r"^nomear", "nomeacao"),
    (r"^exonerar", "exoneracao"),
    (r"^demitir", "demissao"),
    (r"^dist?ituir|^destituir", "destituicao"),
    (r"^relotar", "relotacao"),
    (r"^designar", "designacao"),
    (r"^conceder", "concessao"),
    (r"^aplicar|^imputar", "penalidade"),
    (r"^autorizar", "autorizacao"),
    (r"^prorrogar", "prorrogacao"),
    (r"^suspender|^interromper", "suspensao"),
    (r"^disponibilizar", "cessao"),
    (r"^determinar", "determinacao"),
]


def identificar_tipo(t: str) -> str:
    tl = t.lower().lstrip(" ,.-")
    # tolera preambulo "De conformidade com ..., DESIGNAR"
    m = re.search(r"\b(declarar|tornar|retificar|revogar|nomear|exonerar|demitir|"
                  r"dist?ituir|destituir|relotar|designar|conceder|aplicar|imputar|"
                  r"autorizar|prorrogar|suspender|interromper|disponibilizar|"
                  r"determinar)\b", tl)
    ref = tl[m.start():] if m else tl
    for padrao, nome in _TIPOS:
        if re.search(padrao, ref):
            return nome
    return "desconhecido"


# --------------------------------------------------------------------------
# 2. Busca de pessoas tratadas (Sr., Sra., servidor...)
# --------------------------------------------------------------------------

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
        plural = bool(re.match(r"(srs|sras|senhores|senhoras|servidores|servidoras)", trat))
        ok, _ = validar_nome(nome)
        saida.append(MencaoPessoa(m.start(), trat, nome, plural, ok))
    return saida


# --------------------------------------------------------------------------
# 3. Extratores por estrutura
# --------------------------------------------------------------------------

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


def extrair_candidatos(t: str) -> Tuple[List[str], List[str]]:
    """Listas 'classificacao: 1 – NOME – 7º colocado 2 – NOME – ...'."""
    padrao = re.compile(rf"(?<![\d/])\d{{1,3}}\s*[–-]\s*({NAME_UPPER})\s*[–-]\s*\d")
    nomes, alertas = [], []
    for m in padrao.finditer(t):
        nome = limpar_nome(m.group(1))
        ok, motivo = validar_nome(nome)
        if ok:
            nomes.append(nome)
        else:
            alertas.append(motivo)
    # confere quantidade de itens numerados x nomes extraidos
    pos = t.lower().find("ordem de classifica")
    if pos >= 0:
        itens = re.findall(r"(?<![\d/º])\b\d{1,3}\s*[–-]\s*[A-ZÀ-Þ]", t[pos:])
        if len(itens) != len(nomes):
            alertas.append(f"itens numerados ({len(itens)}) diferem dos nomes ({len(nomes)})")
    return _dedup(nomes), alertas


def extrair_pensao(t: str) -> Tuple[List[str], List[str]]:
    """Pensao por morte: o alvo e o SERVIDOR INSTITUIDOR (falecido)."""
    alertas = []
    m = re.search(
        rf"(?i:instituidora?)\s*,\s*(?:o|a)\s+(?i:sr\.?|sra\.?|senhora?)\s+(?P<n>{NAME_MIXED})", t
    )
    if not m:
        m = re.search(
            rf"(?i:servidora?\s+(?:inativ[oa]|ativ[oa]))\s+(?P<n>{NAME_MIXED})", t
        )
    if not m:
        return [], ["instituidor da pensao nao localizado"]
    nome = limpar_nome(m.group("n"))
    ok, motivo = validar_nome(nome)
    if not ok:
        return [], [motivo]
    return [nome], alertas


def extrair_lista_ou_comissao(t: str) -> Tuple[List[str], List[str]]:
    """Comissoes e listas de servidores (nomes em maiusculas apos 'composta'/':')."""
    pos = -1
    m = re.search(r"\bcomposta\b", t, re.I)
    if m:
        pos = m.start()
    else:
        pos = t.find(":")
    trecho = t[pos:] if pos >= 0 else t
    nomes, alertas = [], []
    for m in re.finditer(NAME_UPPER, trecho):
        bruto = limpar_nome(m.group(0))
        palavras = bruto.split()
        if len(palavras) > 8:
            alertas.append(f"sequencia de nomes sem separador: {bruto!r}")
            continue
        ok, motivo = validar_nome(bruto)
        if ok:
            nomes.append(bruto)
        # sequencias invalidas (ex.: siglas) sao ignoradas silenciosamente
    return _dedup(nomes), alertas


def extrair_plural(t: str, men: MencaoPessoa) -> Tuple[List[str], List[str]]:
    """'os Senhores A, B, C para...' / 'as Servidoras A e, B, ocupantes...'."""
    resto = t[men.inicio:]
    corte = re.search(
        r"\b(?:para|ocupantes?|lotad[oa]s?|a\s+partir|com\s+efeitos)\b", resto
    )
    seg = resto[: corte.start()] if corte else resto
    # descarta a palavra de tratamento inicial
    seg = RE_TRAT.sub(lambda m: m.group("nome"), seg, count=1)
    nomes, alertas = [], []
    uppercase = [m.group(0) for m in re.finditer(NAME_UPPER, seg)]
    if uppercase:
        candidatos = uppercase
    else:
        # fallback para nomes em caixa mista (menos seguro)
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
    """
    Designado (principal) x substituido (titular).
    Retorna (nomes, alertas, descricao) ou None se nao ha substituicao.
    """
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


# --------------------------------------------------------------------------
# 4. Orquestracao por portaria
# --------------------------------------------------------------------------

def _interpretar_servidores(texto: str) -> ResultadoServidor:
    res = ResultadoServidor()
    t = limpar_texto(texto)
    res.tipo = identificar_tipo(t)
    tl = t.lower()

    # --- atos sem identificacao individual -------------------------------
    if res.tipo == "vacancia":
        res.nomes, res.categoria = [], CAT_GERAL
        res.motivos.append("declaracao de vacancia de cargo, sem servidor identificado")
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
    elif re.search(r"pens[ãa]o", tl) and re.search(r"instituidor|falecid|vi[úu]v", tl):
        res.tipo += "/pensao"
        nomes, alertas = extrair_pensao(t)
        verificar_extras = False
        if res.tipo.startswith(("retificacao", "anulacao", "revogacao")) and nomes:
            alertas.append("retificacao de pensao: confirmar se o alvo e o instituidor")
    elif re.search(r"\bcomposta\b|relacionados\s+abaixo", tl) and res.tipo in (
        "nomeacao", "designacao"
    ):
        res.tipo += "/comissao"
        nomes, alertas = extrair_lista_ou_comissao(t)
        verificar_extras = False
    else:
        mencoes = localizar_mencoes(t)
        validas = [m for m in mencoes if m.valido]
        if not validas:
            res.categoria = CAT_GERAL if res.tipo.startswith("anulacao") else CAT_FALHA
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
            # menciona outras pessoas nao classificadas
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


def primeira_plural_cobre(nomes: List[str], extras: List[str]) -> bool:
    """Extras ja contidos na lista de nomes (plural) nao sao inconsistencia."""
    base = {n.upper() for n in nomes}
    return all(e.upper() in base for e in extras)




# ==========================================================================
# VERBOS (substitui verbos.py: verbo principal do ato)
# ==========================================================================
def _normalizar_verbo(s: str) -> str:
    """Maiusculas e sem acentos (1 char -> 1 char nao e exigido aqui)."""
    s = "".join(c for c in unicodedata.normalize("NFD", s)
                if unicodedata.category(c) != "Mn")
    return s.upper()


_VERBOS_ATO = [
    r"DECLARAR\s+VAGO", r"TORNAR\s+SEM\s+EFEITO", r"NOMEAR", r"EXONERAR",
    r"DEMITIR", r"RELOTAR", r"DESIGNAR", r"APLICAR", r"IMPUTAR", r"RETIFICAR",
    r"REVOGAR", r"INTERROMPER", r"DISPONIBILIZAR", r"PRORROGAR", r"CONCEDER",
    r"AUTORIZAR", r"SUSPENDER", r"DISTITUIR", r"DESTITUIR", r"DETERMINAR",
]
_RE_VERBO = re.compile(r"(?<![A-Z])(" + "|".join(_VERBOS_ATO) + r")(?![A-Z])")
_RE_ITEM_VERBO = re.compile(r"(?:^|[;.]\s*|\s)[B-Z]\s*[-–]\s*(" + "|".join(_VERBOS_ATO) + r")(?![A-Z])")


@dataclass
class ClassVerbo:
    verbos: List[str] = field(default_factory=list)
    confianca: str = "baixa"


def _canon_verbo(v: str) -> str:
    v = re.sub(r"\s+", " ", v)
    return "DESTITUIR" if v == "DISTITUIR" else v


def _classificar_verbos(texto: str) -> ClassVerbo:
    """Verbo(s) principal(is). 'alta' = verbo no inicio do ato; 'media' = apos
    preambulo (ex.: 'De conformidade com ..., DESIGNAR')."""
    t = re.sub(r"\s+", " ", _normalizar_verbo(texto)).strip()
    t = re.sub(r"^[A-Z]\s*[-–]\s*(?=[A-Z])", "", t)  # rotulo de item "a - "
    m = _RE_VERBO.search(t)
    if not m:
        return ClassVerbo()
    achados = [_canon_verbo(m.group(1))]
    for mi in _RE_ITEM_VERBO.finditer(t, m.end()):
        v = _canon_verbo(mi.group(1))
        if v not in achados:
            achados.append(v)
    conf = "alta" if m.start() == 0 else "media"
    return ClassVerbo(achados, conf)


# ==========================================================================
# CATEGORIAS (categorias.py)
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
]

# Verbo principal -> categoria direta (confianca alta)
POR_VERBO = {
    "NOMEAR": "Nomeação",
    "EXONERAR": "Exoneração",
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
    "PRORROGAR": "Prorrogação",
}

# Categorias PRIORITARIAS: decididas pelo verbo, valem mesmo que o assunto do
# ato seja de outra categoria (ex.: INTERROMPER licenca sem remuneracao ->
# Interrupcao; REVOGAR portaria de aposentadoria -> Tornar Sem Efeito).
PRIORITARIAS = {"Tornar Sem Efeito", "Interrupção"}

# Verbo + assunto exigido (texto sem acentos) -> categoria
POR_VERBO_E_ASSUNTO = {
    "SUSPENDER": [(r"APOSENTADORIA", "Suspensão de Aposentadoria")],
    "DESTITUIR": [(r"MEMBRO\s+DA\s+COMISSAO|COMISSAO", "Destituição de Membro de Comissão")],
    "DETERMINAR": [(r"ENQUADRAMENTO", "Reenquadramento")],
}

# Objeto do ato (texto sem acentos, maiusculo) -> categoria
# Ordem importa: padroes mais especificos primeiro.
POR_OBJETO: List[Tuple[str, str]] = [
    (r"FERIAS\s+PREMIO", "Férias Prêmio"),
    (r"ABONO\s+PERMANENCIA", "Abono Permanência"),
    (r"PENSAO\s+POR\s+MORTE", "Pensão Por Morte"),
    (r"LICENCA\s+PARA\s+ATIVIDADE\s+POLITICA", "Licença Atividade Política"),
    (r"LICENCA\s+SEM\s+REMUNERACAO", "Licença Sem Remuneração"),
    (r"LICENCA\s+POR\s+DOENCA\s+EM\s+PESSOA\s+DA\s+FAMILIA", "Licença Família"),
    (r"LICENCA\s+PARA\s+TRATAMENTO\s+DE\s+SUA\s+SAUDE", "Licença Saúde"),
    (r"REPOUSO\s+A\s+GESTANTE|LICENCA\s+REMUNERADA\s+A\s+GESTANTE", "Licença Gestante"),
    (r"LICENCA\s+A\s+ADOTANTE", "Licença Adoção"),
    (r"AVERBACAO", "Averbação"),
    (r"APOSTILAMENTO", "Apostilamento"),
    (r"AFASTAMENTO\s+TEMPORARIO", "Afastamento Temporário"),
    (r"APOSENTADORIA", "Aposentadoria"),
]

# Verbos cuja categoria vem do objeto
VERBOS_DE_OBJETO = {"CONCEDER", "AUTORIZAR"}
RE_COMISSAO = re.compile(
    r"COMPOR\w*\s+A\s+COMISSAO|^NOMEAR\s+COMISSAO|NOMEAR\s+COMISSAO\b|"
    r"^NOMEAR[^.]{0,80}COMISSAO\s+PERMANENTE", re.I
)


def _norm(s: str) -> str:
    return _normalizar_verbo(re.sub(r"\s+", " ", s))


def _por_objeto(texto_norm: str) -> Optional[str]:
    trecho = texto_norm[:300]
    for padrao, cat in POR_OBJETO:
        if re.search(padrao, trecho):
            return cat
    return None


def categorizar(texto: str) -> Dict[str, object]:
    """Retorna {'categoria', 'verbo', 'confianca', 'motivo'}."""
    c = _classificar_verbos(texto)
    saida = {"categoria": None, "verbo": None, "confianca": "baixa", "motivo": ""}
    if not c.verbos:
        saida["motivo"] = "verbo principal nao identificado"
        return saida
    verbo = c.verbos[0]
    saida["verbo"] = c.verbos if len(c.verbos) > 1 else verbo
    if len(c.verbos) > 1:
        saida["motivo"] = "multiplas acoes: categorizar manualmente"
        return saida

    t = _norm(texto)
    conf_verbo = c.confianca            # alta/media conforme verbos.py

    # Comissao: sobrepoe NOMEAR/DESIGNAR quando o ato constitui uma comissao
    if verbo in ("NOMEAR", "DESIGNAR") and RE_COMISSAO.search(t[:400]):
        saida.update(categoria="Constituir Comissão", confianca=conf_verbo)
        return saida

    if verbo in POR_VERBO:
        saida.update(categoria=POR_VERBO[verbo], confianca=conf_verbo)
        return saida

    if verbo in VERBOS_DE_OBJETO:
        cat = _por_objeto(t)
        if cat:
            saida.update(categoria=cat, confianca=conf_verbo)
        else:
            saida["motivo"] = f"{verbo} de objeto fora da lista de categorias"
        return saida

    if verbo in POR_VERBO_E_ASSUNTO:
        for padrao, cat in POR_VERBO_E_ASSUNTO[verbo]:
            if re.search(padrao, t[:400]):
                saida.update(categoria=cat, confianca=conf_verbo)
                return saida
        saida["motivo"] = f"{verbo} sobre assunto fora da lista de categorias"
        return saida

    saida["motivo"] = f"verbo {verbo} sem categoria correspondente"
    return saida




# ==========================================================================
# SECRETARIAS (identificar_secretarias.py)
# ==========================================================================
# --------------------------------------------------------------------------
# Configuração (cadastro de APOIO - a detecção não depende só dele)
# --------------------------------------------------------------------------
SIGLAS_CADASTRADAS = {
    "SEMS", "SEDUC", "SARH", "SEGOV", "SEMASCAD", "SEDES", "SEMEAR", "SEMCI",
    "SEPLAN", "SEFIN", "SELT", "SEMMA", "PGM", "DMTT",
}
# Tokens em caixa alta que nunca devem ser tratados como sigla desconhecida.
SIGLAS_IGNORADAS = {"CARGO", "SERVICO", "MATR", "NOME", "PERIODO", "GOZO"}

SUP = "A-ZÀ-ÖØ-Þ"
SLOW = "a-zà-öø-ÿ"
LETRA = "A-Za-zÀ-ÿ"

# Órgãos que não são "Secretaria ..." mas aparecem como denominações de órgãos.
ORGAOS = [
    r"Procuradoria\s+Geral\s+do\s+Munic[ií]pio",
    r"Departamento\s+Municipal\s+de\s+Transporte\s+e\s+Tr[aâ]nsito",
    r"C[aâ]mara\s+Municipal(?:\s+de\s+Tr[eê]s\s+Cora[cç][oõ]es)?",
    r"Fundo\s+de\s+Previd[eê]ncia(?:\s+(?:dos\s+Servidores\s+P[uú]blicos\s+do\s+"
    r"Munic[ií]pio|Municipal))?(?:\s+de\s+Tr[eê]s\s+Cora[cç][oõ]es)?",
]
RE_ORGAOS = [re.compile(p, re.I) for p in ORGAOS]

CONECT = r"(?i:de|do|da|dos|das|e)\b"
PAL_CAP = rf"[{SUP}][{SLOW}]*\.?(?![{SUP}{SLOW}])"
RE_SEC = re.compile(
    rf"(?<![{LETRA}])(?i:secretaria|sec\.)(?:\s+(?i:municipal))?\s+(?i:de|do|da|dos|das)\b"
    rf"((?:\s+(?:{CONECT}|{PAL_CAP}))+)"
)
# Variante em CAIXA ALTA (ambígua quando seguida de nome; sempre vai para revisão)
RE_SEC_CAPS = re.compile(
    rf"(?<![{LETRA}])SECRETARIA(?:\s+MUNICIPAL)?\s+D[EOA]S?(?:\s+(?:D[EOA]S?|E|[{SUP}]{{3,}})){{1,4}}(?![{LETRA}])"
)
RE_EQUIV = re.compile(rf"\s*([-–—(])\s*([A-Z]{{2,10}})\b(?!\s+[{SUP}]{{2,}})\)?")

# Padrões estruturais que revelam siglas (inclusive não cadastradas)
_TOK = r"([A-Za-z]{3,10})"
RE_ESTRUTURAIS = [
    re.compile(rf"lotad[oa]s?(?:\(a\))?\s+(?:n[ao]s?|à|a|em)\s+{_TOK}\b", re.I),
    re.compile(rf"\bd[ao]s?\s+{_TOK}\s+para\s+(?:a|o)\s+{_TOK}\b", re.I),
    re.compile(rf"\bpara\s+(?:a|o)\s+{_TOK}\b(?=\s*[,.]|\s+a\s+partir)", re.I),
    re.compile(rf"disposi[cç][aã]o\s+d[ao]\s+{_TOK}\b", re.I),
    re.compile(rf"responder\s+pel[ao]\s+{_TOK}\b", re.I),
    re.compile(rf"secret[aá]ri[oa]\s+(?:adjunt[oa]\s+)?d[aeo]s?\s+{_TOK}\b", re.I),
    re.compile(rf"ler-se\s+{_TOK}\s+no\s+local\s+onde\s+(?:est[aá]\s+)?escrit[oa]\s+{_TOK}\b", re.I),
]
RE_CORRECAO = re.compile(
    rf"ler-se\s+(?:a\s+|o\s+)?({_TOK[1:-1]})\s+no\s+local\s+onde\s+(?:est[aá]\s+)?escrit[oa]\s+(?:a\s+|o\s+)?({_TOK[1:-1]})\b",
    re.I,
)

# Nomes de pessoas (somente caixa alta, como nas portarias)
TOKEN_UP = rf"[{SUP}][{SUP}’'´\.]*(?![{SLOW}])"
NOME = rf"{TOKEN_UP}(?:\s+{TOKEN_UP})+"
LB = rf"(?<![{LETRA}’'])"
RE_NOME_TITULO = re.compile(
    rf"{LB}(?i:Sr\.?|Sr[ªa]\.?|Srta\.?|Senhor[a]?|Senhores|servidor[a]?e?s?|candidat[oa]s?)\s+({NOME})"
)
RE_NOME_MATRICULA = re.compile(rf"{LB}({NOME}),?\s+(?i:matr[ií]culas?)\b")
RE_NOME_LISTA = re.compile(rf"(?:^|\s)\d{{1,3}}\s*[–-]\s*({NOME})\s*[–-]\s*\d")
RE_NOME_TRACO = re.compile(rf"{LB}({NOME})\s*[–-]\s*$")
RE_ENTRE_NOMES = re.compile(r"^[\s,;]*(?:matr[ií]culas?\s*(?:n[ºo°]\.?\s*)?[\d\s,e]*)?[\s,;e]*$")

VERBOS = [
    "conceder", "exonerar", "nomear", "relotar", "demitir", "declarar",
    "retificar", "tornar", "designar", "autorizar", "aplicar", "revogar",
    "imputar", "disponibilizar", "prorrogar", "suspender", "distituir",
    "determinar", "interromper",
]

CONTEXTOS = {"lotacao", "origem_lotacao", "destino_lotacao", "designacao",
             "cargo", "mencao_administrativa", "outra"}
CONTEXTOS_COM_SERVIDOR = {"lotacao", "origem_lotacao", "destino_lotacao",
                          "designacao", "cargo"}


# --------------------------------------------------------------------------
# Utilidades de texto
# --------------------------------------------------------------------------
def normalizar_espacos(texto: str) -> str:
    return re.sub(r"\s+", " ", texto).strip()


def dobrar(texto: str) -> str:
    """minúsculas + sem acentos, preservando o comprimento (1 char -> 1 char)."""
    out = "".join(unicodedata.normalize("NFD", c)[0] for c in texto).lower()
    return out if len(out) == len(texto) else texto.lower()


def chave_canonica(m: "MencaoOrgao") -> str:
    return m.sigla.upper() if m.sigla else dobrar(m.nome or m.texto)


# --------------------------------------------------------------------------
# Modelo
# --------------------------------------------------------------------------
@dataclass
class MencaoOrgao:
    inicio: int
    fim: int
    texto: str
    sigla: Optional[str] = None
    nome: Optional[str] = None
    abreviado: bool = False
    cadastrada: bool = True
    caixa_alta: bool = False

    @property
    def identificacao(self) -> str:
        return self.sigla or self.nome or self.texto


@dataclass
class Pessoa:
    inicio: int
    fim: int
    nome: str


# --------------------------------------------------------------------------
# 1) Detecção de menções
# --------------------------------------------------------------------------
def _eh_sigla_valida(tok: str) -> bool:
    return tok.isupper() and tok not in SIGLAS_IGNORADAS


def _detectar_nomes_completos(texto: str) -> List[MencaoOrgao]:
    achados: List[MencaoOrgao] = []
    for m in RE_SEC.finditer(texto):
        grupo = m.group(1)
        palavras = grupo.split()
        if not any(p[0].isupper() and p.lower() not in {"de", "do", "da", "dos", "das", "e"}
                   for p in palavras):
            continue  # ex.: "secretaria de lotação" (expressão genérica, não é nome)
        fim = m.end()
        nome = texto[m.start():fim]
        while True:  # remove conectivos finais
            novo = re.sub(r"\s+(?i:de|do|da|dos|das|e)$", "", nome)
            if novo == nome:
                break
            nome = novo
        # ponto final de frase não faz parte do nome; só abreviações curtas ("Adm.")
        if nome.endswith(".") and len(nome.split()[-1]) > 4:
            nome = nome[:-1]
        fim = m.start() + len(nome)
        mencao = MencaoOrgao(m.start(), fim, nome, nome=nome,
                        abreviado=bool(re.search(r"\b[{0}][{1}]{{0,3}}\.".format(SUP, SLOW), nome)))
        eq = RE_EQUIV.match(texto, fim)
        if eq and _eh_sigla_valida(eq.group(2)):
            mencao.sigla = eq.group(2)
            mencao.fim = eq.end()
            mencao.texto = texto[mencao.inicio:mencao.fim]
            mencao.cadastrada = eq.group(2) in SIGLAS_CADASTRADAS
        achados.append(mencao)
    for m in RE_SEC_CAPS.finditer(texto):
        achados.append(MencaoOrgao(m.start(), m.end(), m.group(0), nome=m.group(0),
                              caixa_alta=True))
    return achados


def _detectar_orgaos(texto: str) -> List[MencaoOrgao]:
    achados = []
    for rx in RE_ORGAOS:
        for m in rx.finditer(texto):
            achados.append(MencaoOrgao(m.start(), m.end(), m.group(0), nome=m.group(0)))
    return achados


def _detectar_siglas(texto: str) -> List[MencaoOrgao]:
    achados: Dict[int, MencaoOrgao] = {}
    # a) siglas cadastradas em caixa alta, em qualquer posição
    for m in re.finditer(rf"(?<![{LETRA}])[A-Z]{{3,10}}(?![{LETRA}])", texto):
        if m.group(0) in SIGLAS_CADASTRADAS:
            achados[m.start()] = MencaoOrgao(m.start(), m.end(), m.group(0), sigla=m.group(0))
    # b) padrões estruturais (aceitam cadastradas em qualquer grafia e
    #    desconhecidas em caixa alta)
    for rx in RE_ESTRUTURAIS:
        for m in rx.finditer(texto):
            for g in range(1, (rx.groups or 0) + 1):
                tok = m.group(g)
                ini, fim = m.span(g)
                if ini in achados:
                    continue
                if tok.upper() in SIGLAS_CADASTRADAS:
                    achados[ini] = MencaoOrgao(ini, fim, tok, sigla=tok.upper())
                elif (_eh_sigla_valida(tok)
                      and not re.match(rf"\s+[{SUP}]{{2,}}", texto[fim:])):
                    achados[ini] = MencaoOrgao(ini, fim, tok, sigla=tok, cadastrada=False)
    return list(achados.values())


def detectar_mencoes(texto: str) -> List[MencaoOrgao]:
    todas = _detectar_nomes_completos(texto) + _detectar_orgaos(texto) + _detectar_siglas(texto)
    todas.sort(key=lambda m: (m.inicio, -(m.fim - m.inicio)))
    mantidas: List[MencaoOrgao] = []
    for m in todas:
        if mantidas and m.inicio < mantidas[-1].fim:
            continue  # sobreposta (ex.: sigla dentro de "Secretaria ... - SIGLA")
        mantidas.append(m)
    return mantidas


# --------------------------------------------------------------------------
# 2) Pessoas
# --------------------------------------------------------------------------
def detectar_pessoas(texto: str) -> Tuple[List[Pessoa], List[Pessoa]]:
    """Retorna (todas_as_pessoas, pessoas_de_lista_numerada_de_candidatos)."""
    achados: Dict[int, Pessoa] = {}  # chave: fim do nome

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
    # remove nomes contidos em outros (evita duplicidade por regex distintas)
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
# 3) Classificação do contexto
# --------------------------------------------------------------------------
def classificar(texto: str, dobrado: str, m: MencaoOrgao,
                correcoes: Dict[int, Tuple[str, str]]) -> Tuple[str, Optional[str], Optional[str]]:
    """Retorna (contexto, detalhe, servidor_forcado)."""
    if m.inicio in correcoes:
        ctx, det = correcoes[m.inicio]
        return ctx, det, None

    ini = m.inicio
    cauda = dobrado[max(0, ini - 70):ini]
    janela = dobrado[max(0, ini - 170):ini].rsplit(";", 1)[-1]
    clausula = janela.rsplit(",", 1)[-1]
    relot = "relot" in dobrado

    # relotação
    if relot and re.search(r"\bd[ao]s?\s+$", cauda):
        return "origem_lotacao", None, None
    if relot and re.search(r"\bpara\s+(?:a|o|à|ao)?\s*$", cauda):
        return "destino_lotacao", None, None
    # cargo de Secretário (ex.: "Secretário adjunto do SEMASCAD")
    if re.search(r"secretari[oa]\s+(?:adjunt[oa]\s+)?(?:municipal\s+)?d[aeo]s?\s+$", cauda):
        return "cargo", None, None
    # referência administrativa
    if (re.search(r"(?:elaborad|expedid|emitid|encaminhad|fornecid|lavrad)[oa]s?\s+"
                  r"(?:pel[ao]s?|por)\s+(?:a\s+|o\s+)?$", cauda)
            or re.search(r"solicita[cç][aã]o\s+d[oa]\s+$", cauda)
            or re.search(r"recebimento desta portaria|assinada pel", janela)):
        return "mencao_administrativa", None, None
    # à disposição
    if re.search(r"disposicao\s+d[ao]\s+$", cauda):
        return "outra", "a_disposicao", None
    # lotação
    if re.search(r"lotad[oa]s?(?:\(a\))?\s+(?:n[ao]s?|a|em)?\s*$", cauda):
        return "lotacao", None, None
    # designação
    if (re.search(r"responder\s+pel[ao]\s+(?:diretoria\s+d[aeo]\s+)?$", cauda)
            or re.search(r"sob\s+(?:a\s+)?responsabilidade\s+d[ao]\s+$", cauda)):
        return "designacao", None, None
    if m.nome and not m.sigla:
        mt = RE_NOME_TRACO.search(texto[max(0, ini - 90):ini])
        if mt:
            nome = normalizar_espacos(mt.group(1))
            return "designacao", None, nome
    # retorno ao órgão de origem
    if re.search(r"retornand|voltando", janela) and re.search(r"\b[aà]\s+$", cauda):
        return "outra", "retorno_ao_orgao_de_origem", None
    # cargo/função
    if re.search(r"\bd[aeo]s?\s+$", cauda) and re.search(r"\bcargo\b|funcao", clausula):
        return "cargo", None, None
    return "outra", None, None


def detectar_correcoes(texto: str, mencoes: List[MencaoOrgao]) -> Dict[int, Tuple[str, str]]:
    """'devendo ler-se X no local onde está escrito Y': X = corrigida, Y = anterior."""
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
# 4) Associação servidor <-> secretaria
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
    # em "cargo", o servidor costuma vir logo depois: "...SEMCI, o servidor FULANO"
    if contexto == "cargo" and seguintes:
        i = seguintes[0]
        if m.fim <= pessoas[i].inicio <= m.fim + 45:
            return [p.nome for p in _cadeia(pessoas, i, dobrado, +1)]
    if anteriores:
        return [p.nome for p in _cadeia(pessoas, anteriores[-1], dobrado, -1)]
    if seguintes:
        return [p.nome for p in _cadeia(pessoas, seguintes[0], dobrado, +1)]
    return []


def _fmt_servidor(nome: Optional[str]) -> Optional[str]:
    return f"**{nome}**" if nome else None


# --------------------------------------------------------------------------
# 5) Orquestração por portaria
# --------------------------------------------------------------------------
def _analisar_secretarias(texto: str, cadastro_global: Optional[Dict[str, str]] = None
                            ) -> Tuple[List[dict], List[str]]:
    """Retorna (lista de secretarias, motivos para revisão manual)."""
    texto = normalizar_espacos(texto)
    dobrado = dobrar(texto)
    mencoes = detectar_mencoes(texto)
    if not mencoes:
        return [], []
    pessoas, lista = detectar_pessoas(texto)
    correcoes = detectar_correcoes(texto, mencoes)
    tabela = "matr nome cargo" in dobrado

    equiv: Dict[str, str] = {}
    for m in mencoes:  # equivalências estabelecidas no próprio texto
        if m.sigla and m.nome and not m.abreviado:
            equiv[m.sigla.upper()] = m.nome

    revisao: List[str] = []
    saida: List[dict] = []
    vistos = set()
    for m in mencoes:
        contexto, detalhe, forcado = classificar(texto, dobrado, m, correcoes)
        servidores = associar_servidores(m, contexto, forcado, pessoas, lista, dobrado)

        nome_completo: Optional[str] = None
        if m.nome and not m.abreviado and not m.caixa_alta:
            nome_completo = m.nome
        elif m.sigla:
            nome_completo = equiv.get(m.sigla.upper()) or (cadastro_global or {}).get(m.sigla.upper())
        if m.abreviado:
            revisao.append(f"denominacao_abreviada_sem_equivalencia: {m.nome}")
        if m.caixa_alta:
            revisao.append(f"denominacao_em_caixa_alta_ambigua: {m.nome}")
        if not m.cadastrada:
            revisao.append(f"sigla_nao_cadastrada: {m.sigla}")
        if contexto == "outra" and not detalhe:
            revisao.append(f"contexto_indefinido: {m.identificacao}")

        if not servidores and contexto in CONTEXTOS_COM_SERVIDOR:
            revisao.append(("tabela_com_multiplos_servidores" if tabela
                            else f"servidor_nao_identificado: {m.identificacao}"))
        for serv in (servidores or [None]):
            chave = (chave_canonica(m), contexto, detalhe, serv)
            if chave in vistos:
                continue
            vistos.add(chave)
            item = {
                "identificacao": m.identificacao,
                "nome_completo": nome_completo,
                "contexto": contexto,
                "servidor": _fmt_servidor(serv),
            }
            if detalhe:
                item["detalhe"] = detalhe
            saida.append(item)
    return saida, sorted(set(revisao))




def derivar_cadastro_global(resultado: dict) -> Dict[str, str]:
    """Equivalências sigla -> nome estabelecidas explicitamente nos textos
    ("Secretaria ... - SIGLA"). Só entram siglas com um único nome."""
    achados: Dict[str, set] = {}
    for texto in resultado.values():
        if not isinstance(texto, str):
            continue
        for m in _detectar_nomes_completos(normalizar_espacos(texto)):
            if m.sigla and m.nome and not m.abreviado:
                achados.setdefault(m.sigla.upper(), set()).add(m.nome)
    return {s: next(iter(n)) for s, n in achados.items() if len(n) == 1}




# ==========================================================================
# API de identificacao (uma por responsabilidade)
# ==========================================================================
def formatar_valor(nomes: List[str]):
    if not nomes:
        return None
    marc = [f"**{n}**" for n in nomes]
    return marc[0] if len(marc) == 1 else marc


def chave_ordenacao(k: str):
    m = re.match(r"(\d+)-(\d+)$", k)
    return (int(m.group(2)), int(m.group(1))) if m else (0, 0)


def identificar_servidores(texto: str):
    """str (um servidor) | list[str] (varios) | None."""
    return formatar_valor(_interpretar_servidores(texto).nomes)


def identificar_categoria(texto: str) -> Optional[str]:
    return categorizar(texto)["categoria"]


def _sigla_por_nome(cadastro_global: Optional[Dict[str, str]]) -> Dict[str, str]:
    return {dobrar(n): s for s, n in (cadastro_global or {}).items()}


def identificar_secretarias(texto: str, cadastro_global: Optional[Dict[str, str]] = None
                            ) -> List[str]:
    """Lista de siglas/identificacoes, sem repeticao, na ordem da 1a ocorrencia."""
    itens, _ = _analisar_secretarias(texto, cadastro_global)
    inv = _sigla_por_nome(cadastro_global)
    saida: List[str] = []
    vistos = set()
    for it in itens:
        ident = it["identificacao"]
        if not ident.isupper():  # nome por extenso: usa a sigla se for conhecida
            ident = inv.get(dobrar(it.get("nome_completo") or ident), ident)
        k = ident.upper() if ident.isupper() else dobrar(ident)
        if k in vistos:
            continue
        vistos.add(k)
        saida.append(ident)
    return saida


def interpretar_portaria(texto: str, cadastro_global: Optional[Dict[str, str]] = None
                         ) -> Tuple[dict, List[str]]:
    """Consolida os tres resultados. Retorna (registro, erros_parciais).
    Falha em uma identificacao nao impede as demais."""
    registro = {"servidor": None, "categoria": None, "secretarias": []}
    erros: List[str] = []
    for campo, fn in (("servidor", identificar_servidores),
                      ("categoria", identificar_categoria),
                      ("secretarias", lambda t: identificar_secretarias(t, cadastro_global))):
        try:
            registro[campo] = fn(texto)
        except Exception as exc:
            erros.append(f"{campo}: {type(exc).__name__}: {exc}")
    return registro, erros


# ==========================================================================
# Arquivo, saida e relatorio
# ==========================================================================
def processar_arquivo(caminho_entrada: Path) -> Tuple[Dict[str, dict], Dict[str, List[str]]]:
    with open(caminho_entrada, "r", encoding="utf-8-sig") as f:
        dados = json.load(f)
    if not isinstance(dados, dict):
        raise ValueError("Resultado.JSON deve conter um dicionario {numero-ano: texto}.")
    try:
        cadastro = derivar_cadastro_global(dados)
    except Exception:
        cadastro = {}
    saida: Dict[str, dict] = {}
    erros: Dict[str, List[str]] = {}
    for chave, texto in dados.items():
        if not isinstance(texto, str) or not texto.strip():
            saida[chave] = {"servidor": None, "categoria": None, "secretarias": []}
            erros[chave] = ["conteudo vazio ou nao textual"]
            continue
        try:
            registro, errs = interpretar_portaria(texto, cadastro)
        except Exception as exc:
            registro = {"servidor": None, "categoria": None, "secretarias": []}
            errs = [f"{type(exc).__name__}: {exc}"]
        saida[chave] = registro
        if errs:
            erros[chave] = errs
    return saida, erros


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


def imprimir_relatorio(dados: Dict[str, dict], erros: Dict[str, List[str]], destino: Path) -> None:
    total = len(dados)
    sem_serv = [k for k, v in dados.items() if v["servidor"] is None]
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
    print(f"Categorias identificadas ...............: {total - len(sem_cat)}")
    print(f"Sem categoria ..........................: {len(sem_cat)}")
    print(f"Com secretaria identificada ............: {total - len(sem_sec)}")
    print(f"Sem secretaria identificada ............: {len(sem_sec)}")
    print(f"Com mais de uma secretaria .............: {len(varias)}")
    print(f"Erros de processamento .................: {len(erros)}")
    if cont:
        print("-" * 64)
        print("Portarias por categoria:")
        for nome, q in sorted(cont.items(), key=lambda x: -x[1]):
            print(f"  {nome:<36} {q}")
    for titulo, lista in (("Sem servidor", sem_serv), ("Sem categoria", sem_cat)):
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
    args = ap.parse_args(argv)
    entrada = Path(args.arquivo.strip().strip('"')).expanduser()
    if not entrada.is_file():
        print(f"Arquivo nao encontrado: {entrada}", file=sys.stderr)
        return 1
    try:
        dados, erros = processar_arquivo(entrada)
        destino = entrada.parent / NOME_ARQ_SAIDA
        salvar_resultado(dados, destino)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    imprimir_relatorio(dados, erros, destino)
    return 0


if __name__ == "__main__":
    sys.exit(main())
