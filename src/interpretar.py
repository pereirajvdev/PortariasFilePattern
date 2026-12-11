#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interpretador de servidores das portarias.

Uso:
    python src/interpretar.py "folder" [--maiusculas]

Le  <folder>/Resultado.JSON  e gera  <folder>/Interpretado.JSON  com o(s)
nome(s) do(s) servidor(es) diretamente relacionados ao ato de cada portaria.

Estrategia (100% local, sem servicos externos):
  1. Normaliza o texto e identifica o TIPO de ato (verbo + estrutura).
  2. Seleciona um EXTRATOR por estrutura (tabela, lista de candidatos,
     pensao, comissao/lista, plural, substituicao, singular).
  3. Cada extrator localiza candidatos a nome e atribui um PAPEL
     (principal, substituido, instituidor...), em vez de pegar "o primeiro nome".
  4. Valida os nomes (formato, siglas, autoridades) e detecta inconsistencias
     (outras pessoas citadas que nao foram classificadas).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# --------------------------------------------------------------------------
# Configuracao
# --------------------------------------------------------------------------

# Em atos de substituicao, incluir tambem o servidor substituido (titular)?
# O substituto (designado) sempre vem primeiro na lista.
INCLUIR_SUBSTITUIDO = True

NOME_ARQ_ENTRADA = "Resultado.JSON"
NOME_ARQ_SAIDA = "Interpretado.JSON"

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
class Resultado:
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
class Mencao:
    inicio: int
    trat: str
    nome: str
    plural: bool
    valido: bool


def localizar_mencoes(t: str) -> List[Mencao]:
    """Todas as pessoas introduzidas por tratamento/qualificacao."""
    saida = []
    for m in RE_TRAT.finditer(t):
        nome = limpar_nome(m.group("nome"))
        trat = m.group("trat").lower()
        plural = bool(re.match(r"(srs|sras|senhores|senhoras|servidores|servidoras)", trat))
        ok, _ = validar_nome(nome)
        saida.append(Mencao(m.start(), trat, nome, plural, ok))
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


def extrair_plural(t: str, men: Mencao) -> Tuple[List[str], List[str]]:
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
    t: str, mencoes: List[Mencao]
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

def interpretar_portaria(texto: str) -> Resultado:
    res = Resultado()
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


# --------------------------------------------------------------------------
# 5. Saida
# --------------------------------------------------------------------------

def formatar_valor(nomes: List[str], maiusculas: bool = False):
    if not nomes:
        return None
    marc = [f"**{(n.upper() if maiusculas else n)}**" for n in nomes]
    return marc[0] if len(marc) == 1 else marc


def localizar_entrada(pasta: Path) -> Path:
    alvo = pasta / NOME_ARQ_ENTRADA
    if alvo.exists():
        return alvo
    for p in pasta.iterdir():
        if p.name.lower() == NOME_ARQ_ENTRADA.lower():
            return p
    raise FileNotFoundError(f"{NOME_ARQ_ENTRADA} nao encontrado em {pasta}")


def chave_ordenacao(k: str):
    m = re.match(r"(\d+)-(\d+)$", k)
    return (int(m.group(2)), int(m.group(1))) if m else (0, 0)


def processar(pasta: Path, maiusculas: bool = False) -> Dict:
    entrada = localizar_entrada(pasta)
    with open(entrada, "r", encoding="utf-8-sig") as f:
        dados: Dict[str, str] = json.load(f)

    saida: Dict[str, object] = {}
    um, varios, nulos = [], [], []
    inconsistentes: Dict[str, List[str]] = {}
    revisao: Dict[str, str] = {}
    gerais: List[str] = []

    for chave, texto in dados.items():
        try:
            r = interpretar_portaria(texto)
        except Exception as exc:  # erro individual nao interrompe o lote
            saida[chave] = None
            nulos.append(chave)
            revisao[chave] = f"erro de processamento: {exc}"
            continue

        saida[chave] = formatar_valor(r.nomes, maiusculas)
        if not r.nomes:
            nulos.append(chave)
            if r.categoria == CAT_GERAL:
                gerais.append(chave)
            else:
                revisao[chave] = "; ".join(r.motivos + r.alertas)
        elif len(r.nomes) == 1:
            um.append(chave)
        else:
            varios.append(chave)
        if r.alertas and r.nomes:
            inconsistentes[chave] = r.alertas
            revisao.setdefault(chave, "; ".join(r.alertas))

    destino = entrada.parent / NOME_ARQ_SAIDA
    with open(destino, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, indent=4)

    return {
        "total": len(dados), "um": um, "varios": varios, "nulos": nulos,
        "gerais": gerais, "inconsistentes": inconsistentes, "revisao": revisao,
        "destino": destino,
    }


def imprimir_relatorio(rel: Dict) -> None:
    print("=" * 60)
    print("RELATORIO DE PROCESSAMENTO")
    print("=" * 60)
    print(f"Portarias analisadas .................: {rel['total']}")
    print(f"Com um servidor identificado .........: {len(rel['um'])}")
    print(f"Com multiplos servidores .............: {len(rel['varios'])}")
    print(f"Sem identificacao segura (null) ......: {len(rel['nulos'])}")
    print(f"   - sem identificacao individual ....: {len(rel['gerais'])}")
    print(f"   - a revisar ........................: "
          f"{len([k for k in rel['nulos'] if k not in rel['gerais']])}")
    print(f"Possiveis inconsistencias ............: {len(rel['inconsistentes'])}")
    print(f"Arquivo gerado: {rel['destino']}")
    if rel["revisao"]:
        print("-" * 60)
        print("Portarias que precisam de revisao manual:")
        for k in sorted(rel["revisao"], key=chave_ordenacao):
            print(f"  {k}: {rel['revisao'][k]}")
    if rel["gerais"]:
        print("-" * 60)
        print("Sem identificacao individual (ato geral):")
        print("  " + ", ".join(sorted(rel["gerais"], key=chave_ordenacao)))


def main(argv: Optional[List[str]] = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Interpreta servidores das portarias.")
    ap.add_argument("folder", help="pasta que contem Resultado.JSON")
    ap.add_argument("--maiusculas", action="store_true",
                    help="grava os nomes em maiusculas (padrao: grafia original)")
    args = ap.parse_args(argv)
    pasta = Path(args.folder)
    if not pasta.is_dir():
        print(f"Pasta nao encontrada: {pasta}", file=sys.stderr)
        return 1
    try:
        rel = processar(pasta, args.maiusculas)
    except Exception as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    imprimir_relatorio(rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
