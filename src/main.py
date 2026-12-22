#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Extrator de informações de Portarias (.doc / .docx)

Lê todos os arquivos .doc e .docx de uma pasta, identifica o número e o ano
da portaria pelo cabeçalho do documento, extrai o texto do ato administrativo
(entre "RESOLVE:" e "Dado e passado") e grava tudo em "Resultado.JSON" na
própria pasta informada.

Uso:
    python src/main.py "caminho/da/pasta"
    python src/main.py "caminho/da/pasta" --renomear

Dependências:
    pip install python-docx            # leitura de .docx (versão >= 1.0)
    pip install pywin32                # opcional, Windows: lê .doc via Microsoft Word

Leitura de .doc (formato binário OLE, não é XML), tentada nesta ordem:
    1. Microsoft Word via COM (Windows, requer Word + pywin32)
    2. LibreOffice em modo headless (soffice)
    3. antiword
    4. catdoc
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# Configurações
# --------------------------------------------------------------------------- #

SUPPORTED_EXTENSIONS = {".doc", ".docx"}
OUTPUT_FILENAME = "Extraido.JSON"

# O cabeçalho "PORTARIA Nº xxx/aaaa" é procurado apenas no início do texto,
# para não confundir com referências a outras portarias no corpo do ato.
HEADER_SEARCH_LIMIT = 1000

EXTERNAL_TOOL_TIMEOUT = 180  # segundos

# --------------------------------------------------------------------------- #
# Expressões regulares
# --------------------------------------------------------------------------- #

# PORTARIA N.º 020/2008 | Nº | N° | No | N. | (sem "N") ... com espaços variáveis.
_RE_HEADER = re.compile(
    r"\bPORTARIA\s*"
    r"(?:N\s*\.?\s*[\u00ba\u00b0\u02dao]?\s*\.?)?"  # "N", "N.", "Nº", "N°", "No", "N.º"
    r"\s*(\d{1,6})\s*/\s*(\d{2}|\d{4})\b",
    re.IGNORECASE,
)
_RE_FILENAME_ID = re.compile(
    r"\bPORTAR(?:IA|AI)\s*"
    r"(?:N\s*\.?\s*[\u00ba\u00b0\u02dao]?\s*\.?)?"
    r"\s*(\d{1,6})\s*[_./-]\s*(\d{2}|\d{4})(?!\d)",
    re.IGNORECASE,
)

# Alguns documentos antigos têm erro de digitação no marcador ("RESMLVE:").
_RE_RESOLVE = re.compile(r"\bRES[OM0]LVE\s*:", re.IGNORECASE)
_RE_END = re.compile(r"\bDado\s+e\s+passado\b", re.IGNORECASE)

_RE_INVISIBLE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u00ad]")
# Controles que não são espaço em branco (inclui \x07 = fim de célula do Word).
_RE_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
_RE_WHITESPACE = re.compile(r"\s+")

# Assinaturas de arquivo (magic numbers)
_OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")  # .doc binário (e docx criptografado)
_ZIP_MAGIC = b"PK"  # .docx (Open XML)
_RTF_MAGIC = b"{\\rtf"


# --------------------------------------------------------------------------- #
# Exceções e estruturas de dados
# --------------------------------------------------------------------------- #

class DocumentError(Exception):
    """Problema conhecido em um documento (mensagem pronta para o relatório)."""


class ToolUnavailable(Exception):
    """Ferramenta de extração indisponível neste computador."""


@dataclass(frozen=True)
class Portaria:
    numero: int
    ano: int
    texto: str

    @property
    def chave(self) -> str:
        return f"{self.numero}-{self.ano}"


@dataclass
class Report:
    total: int = 0
    ignored: List[str] = field(default_factory=list)
    errors: List[Tuple[str, str]] = field(default_factory=list)  # (arquivo, motivo)
    duplicates: List[Tuple[str, str, str]] = field(default_factory=list)  # (chave, mantido, ignorado)


# --------------------------------------------------------------------------- #
# Normalização e interpretação do texto
# --------------------------------------------------------------------------- #

def normalize_text(raw: str) -> str:
    """Remove caracteres invisíveis/de controle e colapsa espaços, tabs e quebras."""
    raw = _RE_INVISIBLE.sub("", raw)
    raw = _RE_CONTROL.sub(" ", raw)
    return _RE_WHITESPACE.sub(" ", raw).strip()


def extract_identification(text: str) -> Tuple[int, int]:
    """Retorna (numero, ano) a partir do cabeçalho da portaria."""
    match = _RE_HEADER.search(text[:HEADER_SEARCH_LIMIT])
    if not match:
        raise DocumentError("número/ano da portaria não identificados no cabeçalho")
    numero = int(match.group(1))
    ano_texto = match.group(2)
    ano = int(ano_texto)
    if len(ano_texto) == 2:
        # Portarias antigas usam ano abreviado (ex.: 041/96).
        ano += 1900 if ano >= 50 else 2000
    return numero, ano


def extract_filename_identification(filename: str) -> Optional[Tuple[int, int]]:
    """Lê número/ano do nome arquivado, que é mais confiável em alguns .DOC antigos."""
    match = _RE_FILENAME_ID.search(filename)
    if not match:
        return None
    numero = int(match.group(1))
    ano_texto = match.group(2)
    ano = int(ano_texto)
    if len(ano_texto) == 2:
        ano += 1900 if ano >= 50 else 2000
    return numero, ano


def extract_act_text(text: str) -> str:
    """Retorna o texto entre 'RESOLVE:' e 'Dado e passado' (marcadores excluídos)."""
    resolves = list(_RE_RESOLVE.finditer(text))
    if not resolves:
        raise DocumentError("marcador 'RESOLVE:' não encontrado")

    # Primeira ocorrência de RESOLVE: que seja seguida por 'Dado e passado'.
    for start in resolves:
        end = _RE_END.search(text, start.end())
        if end:
            body = text[start.end():end.start()].strip()
            if not body:
                raise DocumentError("texto vazio entre 'RESOLVE:' e 'Dado e passado'")
            return body

    raise DocumentError("marcador 'Dado e passado' não encontrado após 'RESOLVE:'")


def parse_portaria(text: str) -> Portaria:
    """Interpreta o texto já normalizado de um documento."""
    numero, ano = extract_identification(text)
    return Portaria(numero=numero, ano=ano, texto=extract_act_text(text))


# --------------------------------------------------------------------------- #
# Leitura de .docx
# --------------------------------------------------------------------------- #

def extract_docx_text(path: Path) -> str:
    """Lê um .docx preservando a ordem do documento (parágrafos e tabelas)."""
    try:
        from docx import Document
        from docx.oxml.ns import qn
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise DocumentError(
            "biblioteca 'python-docx' não instalada (pip install python-docx)"
        ) from exc

    def iter_text(element, parent):
        for child in element.iterchildren():
            if child.tag == qn("w:p"):
                yield Paragraph(child, parent).text
            elif child.tag == qn("w:tbl"):
                for row in child.iterchildren(qn("w:tr")):
                    for cell in row.iterchildren(qn("w:tc")):
                        yield from iter_text(cell, parent)
            elif child.tag == qn("w:sdt"):  # controles de conteúdo
                content = child.find(qn("w:sdtContent"))
                if content is not None:
                    yield from iter_text(content, parent)

    try:
        document = Document(str(path))
        return "\n".join(iter_text(document.element.body, document))
    except Exception as exc:  # zip inválido, XML quebrado, pacote ausente etc.
        raise DocumentError(
            f"arquivo corrompido ou ilegível como .docx ({type(exc).__name__}: {exc})"
        ) from exc


# --------------------------------------------------------------------------- #
# Leitura de .doc (formato binário legado)
# --------------------------------------------------------------------------- #

class LegacyDocExtractor:
    """Extrai texto de .doc usando as ferramentas locais disponíveis."""

    def __init__(self) -> None:
        self._word_app = None
        self._word_unavailable = False
        self._soffice: Optional[str] = None
        self._soffice_checked = False
        self._profile_dir: Optional[tempfile.TemporaryDirectory] = None

    # -- ciclo de vida ------------------------------------------------------ #

    def close(self) -> None:
        self._quit_word()
        if self._profile_dir is not None:
            try:
                self._profile_dir.cleanup()
            except OSError:
                pass
            self._profile_dir = None

    # -- interface pública -------------------------------------------------- #

    def extract(self, path: Path) -> str:
        methods = (
            ("Microsoft Word", self._via_word),
            ("LibreOffice", self._via_libreoffice),
            ("antiword", lambda p: self._via_cli("antiword", ["-m", "UTF-8.txt"], p)),
            ("catdoc", lambda p: self._via_cli("catdoc", ["-d", "utf-8"], p)),
        )
        failures: List[str] = []
        read_something = False

        for name, method in methods:
            try:
                text = method(path)
            except ToolUnavailable:
                continue
            except Exception as exc:
                failures.append(f"{name}: {exc}")
                continue
            if text and text.strip():
                return text
            read_something = True  # a ferramenta leu o arquivo, mas não havia texto

        if read_something:
            return ""
        if failures:
            raise DocumentError("falha ao ler .doc (" + "; ".join(failures) + ")")
        raise DocumentError(
            "nenhuma ferramenta para ler .doc disponível "
            "(instale Microsoft Word + pywin32, LibreOffice, antiword ou catdoc)"
        )

    # -- Microsoft Word (COM) ---------------------------------------------- #

    def _via_word(self, path: Path) -> str:
        if os.name != "nt" or self._word_unavailable:
            raise ToolUnavailable()
        try:
            import win32com.client  # type: ignore
        except ImportError:
            self._word_unavailable = True
            raise ToolUnavailable()

        if self._word_app is None:
            try:
                app = win32com.client.DispatchEx("Word.Application")
            except Exception:
                self._word_unavailable = True
                raise ToolUnavailable()
            app.Visible = False
            app.DisplayAlerts = 0  # wdAlertsNone
            try:
                app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable (sem macros)
            except Exception:
                pass
            self._word_app = app

        doc = None
        try:
            doc = self._word_app.Documents.Open(
                FileName=str(path.resolve()),
                ConfirmConversions=False,
                ReadOnly=True,
                AddToRecentFiles=False,
                NoEncodingDialog=True,
                OpenAndRepair=True,
            )
            return doc.Content.Text
        except Exception:
            self._quit_word()  # instância pode estar em estado ruim; recria no próximo
            raise
        finally:
            if doc is not None:
                try:
                    doc.Close(False)  # wdDoNotSaveChanges
                except Exception:
                    pass

    def _quit_word(self) -> None:
        if self._word_app is not None:
            try:
                self._word_app.Quit(False)
            except Exception:
                pass
            self._word_app = None

    # -- LibreOffice -------------------------------------------------------- #

    def _get_soffice(self) -> Optional[str]:
        if self._soffice_checked:
            return self._soffice
        self._soffice_checked = True

        for name in ("soffice", "libreoffice"):
            found = shutil.which(name)
            if found:
                self._soffice = found
                return found

        candidates: List[Path] = []
        if os.name == "nt":
            for var in ("ProgramFiles", "ProgramFiles(x86)"):
                base = os.environ.get(var)
                if base:
                    candidates.append(Path(base) / "LibreOffice" / "program" / "soffice.exe")
        else:
            candidates.append(Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"))

        for candidate in candidates:
            if candidate.is_file():
                self._soffice = str(candidate)
                break
        return self._soffice

    def _via_libreoffice(self, path: Path) -> str:
        exe = self._get_soffice()
        if exe is None:
            raise ToolUnavailable()

        # Perfil próprio e temporário: evita conflito com uma instância aberta do LibreOffice.
        if self._profile_dir is None:
            self._profile_dir = tempfile.TemporaryDirectory(prefix="portarias_lo_profile_")
        profile_uri = Path(self._profile_dir.name).as_uri()

        with tempfile.TemporaryDirectory(prefix="portarias_lo_out_") as out_dir:
            cmd = [
                exe,
                f"-env:UserInstallation={profile_uri}",
                "--headless",
                "--norestore",
                "--convert-to", "txt:Text (encoded):UTF8",
                "--outdir", out_dir,
                str(path),
            ]
            proc = subprocess.run(cmd, capture_output=True, timeout=EXTERNAL_TOOL_TIMEOUT)
            outputs = list(Path(out_dir).glob("*.txt"))
            if not outputs:
                detail = proc.stderr.decode("utf-8", errors="replace").strip()
                raise DocumentError(detail or "a conversão não gerou arquivo de saída")
            return outputs[0].read_text(encoding="utf-8-sig", errors="replace")

    # -- antiword / catdoc -------------------------------------------------- #

    @staticmethod
    def _via_cli(tool: str, args: List[str], path: Path) -> str:
        exe = shutil.which(tool)
        if exe is None:
            raise ToolUnavailable()
        proc = subprocess.run([exe, *args, str(path)], capture_output=True,
                              timeout=EXTERNAL_TOOL_TIMEOUT)
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", errors="replace").strip()
            raise DocumentError(detail or f"código de saída {proc.returncode}")
        return proc.stdout.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# Pipeline por documento
# --------------------------------------------------------------------------- #

def detect_format(path: Path) -> str:
    """Identifica o formato real pelo conteúdo (a extensão pode estar errada)."""
    with open(path, "rb") as fh:
        head = fh.read(16)
    if not head:
        raise DocumentError("arquivo vazio (0 bytes)")
    if head.startswith(_ZIP_MAGIC):
        return "zip"
    if head.startswith(_OLE_MAGIC):
        return "ole"
    if head.lstrip().startswith(_RTF_MAGIC):
        return "rtf"
    return "unknown"


def extract_text(path: Path, legacy: LegacyDocExtractor) -> str:
    """Extrai o texto bruto escolhendo o método conforme o formato real do arquivo."""
    fmt = detect_format(path)
    if fmt == "zip":
        return extract_docx_text(path)
    if fmt in ("ole", "rtf"):
        return legacy.extract(path)
    # Formato não reconhecido: decide pela extensão e deixa o leitor reportar o erro.
    if path.suffix.lower() == ".docx":
        return extract_docx_text(path)
    return legacy.extract(path)


def process_document(path: Path, legacy: LegacyDocExtractor) -> Portaria:
    text = normalize_text(extract_text(path, legacy))
    if not text:
        raise DocumentError("documento vazio ou sem texto extraível")
    # Muitos arquivos de 1996 têm cabeçalho danificado/extraído fora de ordem;
    # o nome arquivado preserva corretamente a identificação nesses casos.
    identificacao = extract_filename_identification(path.name)
    if identificacao is None:
        identificacao = extract_identification(text)
    numero, ano = identificacao
    return Portaria(numero=numero, ano=ano, texto=extract_act_text(text))


# --------------------------------------------------------------------------- #
# Pasta, JSON e relatório
# --------------------------------------------------------------------------- #

def list_documents(folder: Path, report: Report) -> List[Path]:
    """Lista .doc/.docx da pasta (sem subpastas), ignorando arquivos temporários '~$'."""
    documents: List[Path] = []
    for item in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file() or item.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        if item.name.startswith("~$"):  # arquivo de bloqueio do Word
            report.ignored.append(item.name)
            continue
        documents.append(item)
    return documents


def process_folder(folder: Path, legacy: LegacyDocExtractor
                   ) -> Tuple[Dict[str, Tuple[str, str]], Report]:
    """Processa todos os documentos. Retorna {(ano, numero): (arquivo, texto)} e o relatório."""
    report = Report()
    entries: Dict[str, Tuple[str, str]] = {}
    seen: Dict[Tuple[int, int], str] = {}

    documents = list_documents(folder, report)
    report.total = len(documents)

    for path in documents:
        try:
            portaria = process_document(path, legacy)
        except DocumentError as exc:
            report.errors.append((path.name, str(exc)))
            print(f"[ERRO] {path.name}: {exc}", flush=True)
            continue
        except Exception as exc:  # nunca interrompe os demais documentos
            reason = f"erro inesperado ({type(exc).__name__}: {exc})"
            report.errors.append((path.name, reason))
            print(f"[ERRO] {path.name}: {reason}", flush=True)
            continue

        key = (portaria.ano, portaria.numero)
        output_key = portaria.chave
        if key in seen:
            kept = seen[key]
            report.duplicates.append((portaria.chave, kept, path.name))
            print(f"[DUP]  {path.name}: chave {portaria.chave} já extraída de '{kept}'", flush=True)
            duplicate_index = 1
            output_key = f"{portaria.chave}-({duplicate_index})"
            duplicate_index += 1
            while output_key in entries:
                output_key = f"{portaria.chave}-({duplicate_index})"
                duplicate_index += 1
        else:
            seen[key] = path.name

        entries[output_key] = (path.name, portaria.texto)
        print(f"[OK]   {path.name} -> {output_key}", flush=True)

    return entries, report


def build_output(entries: Dict[str, Tuple[str, str]]) -> Dict[str, str]:
    """Monta o dicionário final 'numero-ano' -> texto, ordenado por ano e número."""
    return {key: texto for key, (_, texto) in entries.items()}


def write_json(data: Dict[str, str], destination: Path) -> None:
    """Grava o JSON de forma atômica, garantindo que o arquivo final seja sempre válido."""
    temp = destination.with_name(destination.name + ".tmp")
    try:
        with open(temp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=4)
            fh.write("\n")
        os.replace(temp, destination)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def print_report(report: Report, success: int, output: Path, write_error: Optional[str]) -> None:
    line = "=" * 64
    print(f"\n{line}\nRESUMO DO PROCESSAMENTO\n{line}")
    print(f"Documentos encontrados ........ {report.total}")
    print(f"Processados com sucesso ....... {success}")
    print(f"Com erro ...................... {len(report.errors)}")
    print(f"Identificações duplicadas ..... {len(report.duplicates)}")

    if report.errors:
        print("\nArquivos com problemas:")
        for name, reason in report.errors:
            print(f"  - {name}: {reason}")

    if report.duplicates:
        print("\nDuplicidades (o primeiro arquivo foi mantido; o segundo foi descartado):")
        for key, kept, discarded in report.duplicates:
            print(f"  - chave {key}: '{kept}' (mantido) x '{discarded}' (descartado)")

    if report.ignored:
        print("\nArquivos temporários ignorados: " + ", ".join(report.ignored))

    print()
    if write_error:
        print(f"FALHA ao gravar '{output}': {write_error}")
    else:
        print(f"Arquivo gerado: {output}")


# --------------------------------------------------------------------------- #
# Modo --renomear
# --------------------------------------------------------------------------- #

INTERPRETED_FILENAME = "Interpretado.JSON"
MAX_FILENAME_LENGTH = 255
LOWERCASE_NAME_WORDS = frozenset({"de", "do", "da", "dos", "das"})
ROMAN_NUMERALS = frozenset({"II", "III", "IV"})
_RE_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RE_INTERPRETED_KEY = re.compile(r"^\s*(\d{1,6})\s*-\s*(\d{4})\s*$")
_RE_RENAMED_STEM = re.compile(r"^(\d{1,6})-(\d{4})(?: - .*)?$", re.DOTALL)


class RenameSetupError(Exception):
    """Não é possível iniciar o --renomear (Interpretado.JSON ausente ou inválido)."""


@dataclass
class RenameResult:
    original: str
    new: Optional[str]
    status: str
    detail: str = ""


def _capitalize_word(lower_word: str) -> str:
    result: List[str] = []
    capitalize_next = True
    for ch in lower_word:
        if capitalize_next and ch.isalpha():
            result.append(ch.upper())
            capitalize_next = False
        else:
            result.append(ch)
            if ch in "-’'":
                capitalize_next = True
            elif ch.isalnum():
                capitalize_next = False
    return "".join(result)


def clean_filename_part(text: str) -> str:
    text = text.replace("*", "")
    text = _RE_INVALID_FILENAME_CHARS.sub("-", text)
    return " ".join(text.split())


def format_person_name(raw: str) -> str:
    words = " ".join(raw.replace("*", "").split()).split(" ")
    formatted: List[str] = []
    for index, word in enumerate(words):
        lower = word.lower()
        if index > 0 and lower in LOWERCASE_NAME_WORDS:
            formatted.append(lower)
        elif word.upper() in ROMAN_NUMERALS:
            formatted.append(word.upper())
        else:
            formatted.append(_capitalize_word(lower))
    return clean_filename_part(" ".join(formatted))


def _as_text_list(value) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, str)]
    return []


def build_new_filename(numero: int, ano: int, entry: dict, suffix: str) -> str:
    parts: List[str] = [f"Portaria nº {numero}-{ano}"]
    categoria = entry.get("categoria")
    categoria = clean_filename_part(categoria) if isinstance(categoria, str) else ""
    servidores = [n for n in (format_person_name(s) for s in _as_text_list(entry.get("servidor"))) if n]
    secretarias = [s for s in (clean_filename_part(s) for s in _as_text_list(entry.get("secretarias"))) if s]
    if categoria:
        parts.append(categoria)
    if len(servidores) > 1:
        parts.append("Servidores")
    elif servidores:
        parts.append(servidores[0])
    if secretarias:
        parts.append(", ".join(secretarias))
    return " - ".join(parts).rstrip(" .") + suffix


def _filename_too_long(name: str) -> bool:
    if len(name) > MAX_FILENAME_LENGTH:
        return True
    return os.name != "nt" and len(os.fsencode(name)) > MAX_FILENAME_LENGTH


def find_interpreted_file(folder: Path) -> Optional[Path]:
    exact = folder / INTERPRETED_FILENAME
    if exact.is_file():
        return exact
    for item in folder.iterdir():
        if item.is_file() and item.name.lower() == INTERPRETED_FILENAME.lower():
            return item
    return None


def load_interpreted(path: Path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise RenameSetupError(f"não foi possível ler '{path.name}': {exc}") from exc
    if not isinstance(data, dict):
        raise RenameSetupError(f"'{path.name}' não contém um objeto JSON no nível principal")
    index: Dict[Tuple[int, int], object] = {}
    ambiguous = set()
    invalid_keys: List[str] = []
    for key, entry in data.items():
        match = _RE_INTERPRETED_KEY.match(str(key))
        if not match:
            invalid_keys.append(str(key))
            continue
        ident = (int(match.group(1)), int(match.group(2)))
        if ident in index:
            ambiguous.add(ident)
            continue
        index[ident] = entry
    return index, ambiguous, invalid_keys


def identify_for_rename(path: Path, legacy: LegacyDocExtractor) -> Tuple[int, int]:
    identificacao = extract_filename_identification(path.name)
    if identificacao is not None:
        return identificacao
    match = _RE_RENAMED_STEM.match(path.stem)
    if match:
        return int(match.group(1)), int(match.group(2))
    text = normalize_text(extract_text(path, legacy))
    if not text:
        raise DocumentError("documento vazio ou sem texto extraível")
    return extract_identification(text)


def _destination_taken(source: Path, destination: Path, taken_lower: set) -> bool:
    if destination.name.lower() in taken_lower:
        return True
    if os.path.lexists(destination):
        try:
            return not os.path.samefile(source, destination)
        except OSError:
            return True
    return False


def rename_one(path: Path, ident: Optional[Tuple[int, int]], error: Optional[str],
               index: dict, ambiguous: set, taken_lower: set) -> RenameResult:
    original = path.name
    if ident is None:
        return RenameResult(original, None, "IGNORADO",
                            f"número/ano não identificados com segurança: {error}")
    numero, ano = ident
    chave = f"{numero}-{ano}"
    if ident in ambiguous:
        return RenameResult(original, None, "IGNORADO",
                            f"mais de uma entrada para '{chave}' em {INTERPRETED_FILENAME}")
    entry = index.get(ident)
    if entry is None:
        return RenameResult(original, None, "IGNORADO",
                            f"nenhuma entrada '{chave}' em {INTERPRETED_FILENAME}")
    if not isinstance(entry, dict):
        return RenameResult(original, None, "IGNORADO",
                            f"entrada '{chave}' em {INTERPRETED_FILENAME} tem formato inválido")
    new_name = build_new_filename(numero, ano, entry, path.suffix)
    if _filename_too_long(new_name):
        return RenameResult(original, new_name, "IGNORADO",
                            f"nome de destino excede o limite de {MAX_FILENAME_LENGTH} caracteres "
                            f"({len(new_name)}); nada foi omitido nem truncado")
    if new_name == original:
        return RenameResult(original, new_name, "JA_CORRETO", "o arquivo já possui o nome esperado")
    destination = path.with_name(new_name)
    own = original.lower()
    taken_lower.discard(own)
    if _destination_taken(path, destination, taken_lower):
        taken_lower.add(own)
        return RenameResult(original, new_name, "IGNORADO",
                            "já existe um arquivo com o nome de destino (não sobrescrito)")
    try:
        os.rename(path, destination)
    except OSError as exc:
        taken_lower.add(own)
        return RenameResult(original, new_name, "ERRO", f"{type(exc).__name__}: {exc}")
    taken_lower.add(new_name.lower())
    return RenameResult(original, new_name, "RENOMEADO")


def print_rename_report(results: List[RenameResult], report: Report,
                        invalid_keys: List[str], interpreted: Path) -> None:
    line = "=" * 64
    count = lambda s: sum(1 for r in results if r.status == s)  # noqa: E731
    print(f"\n{line}\nRESUMO DA RENOMEAÇÃO\n{line}")
    print(f"Documentos encontrados ........ {report.total}")
    print(f"Renomeados .................... {count('RENOMEADO')}")
    print(f"Já com o nome correto ......... {count('JA_CORRETO')}")
    print(f"Não renomeados (ignorados) .... {count('IGNORADO')}")
    print(f"Com erro ao renomear .......... {count('ERRO')}")
    ignored = [r for r in results if r.status in ("IGNORADO", "ERRO")]
    if ignored:
        print("\nArquivos não renomeados:")
        for r in ignored:
            print(f"  - {r.original}: {r.detail}")
    if invalid_keys:
        print(f"\nChaves de {interpreted.name} com formato inesperado (ignoradas): "
              + ", ".join(invalid_keys))
    if report.ignored:
        print("\nArquivos temporários ignorados: " + ", ".join(report.ignored))


def run_rename(folder: Path) -> int:
    interpreted_file = find_interpreted_file(folder)
    if interpreted_file is None:
        print(f"Erro: '{INTERPRETED_FILENAME}' não encontrado em '{folder}'.", file=sys.stderr)
        return 1
    try:
        index, ambiguous, invalid_keys = load_interpreted(interpreted_file)
    except RenameSetupError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    report = Report()
    documents = list_documents(folder, report)
    report.total = len(documents)
    identified: List[Tuple[Path, Optional[Tuple[int, int]], Optional[str]]] = []
    legacy = LegacyDocExtractor()
    try:
        for path in documents:
            try:
                identified.append((path, identify_for_rename(path, legacy), None))
            except DocumentError as exc:
                identified.append((path, None, str(exc)))
            except Exception as exc:
                identified.append((path, None, f"erro inesperado ({type(exc).__name__}: {exc})"))
    finally:
        legacy.close()
    try:
        taken_lower = {item.name.lower() for item in folder.iterdir()}
    except OSError as exc:
        print(f"Erro ao listar a pasta '{folder}': {exc}", file=sys.stderr)
        return 1
    results: List[RenameResult] = []
    for path, ident, error in identified:
        result = rename_one(path, ident, error, index, ambiguous, taken_lower)
        results.append(result)
        if result.status == "RENOMEADO":
            print(f"[RENOMEADO] {result.original} -> {result.new}", flush=True)
        elif result.status == "JA_CORRETO":
            print(f"[JA OK]     {result.original}", flush=True)
        else:
            tag = "[ERRO]     " if result.status == "ERRO" else "[IGNORADO] "
            target = f" (destino: {result.new})" if result.new else ""
            print(f"{tag}{result.original}{target}: {result.detail}", flush=True)
    print_rename_report(results, report, invalid_keys, interpreted_file)
    return 2 if any(r.status == "ERRO" for r in results) else 0


# --------------------------------------------------------------------------- #
# Programa principal
# --------------------------------------------------------------------------- #

def _configure_console_encoding() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def main(argv: Optional[List[str]] = None) -> int:
    _configure_console_encoding()

    parser = argparse.ArgumentParser(
        description="Extrai número, ano e texto de portarias (.doc/.docx) para Resultado.JSON."
    )
    parser.add_argument("folder", help="pasta que contém os documentos .doc e .docx")
    parser.add_argument(
        "--renomear", action="store_true",
        help="renomeia os documentos com base no Interpretado.JSON da pasta "
             "(não executa a interpretação das portarias)",
    )
    args = parser.parse_args(argv)

    # strip('"') evita o problema do Windows com "C:\\pasta\\" (a barra escapa a aspa final).
    folder = Path(args.folder.strip().strip('"')).expanduser()
    if not folder.is_dir():
        print(f"Erro: a pasta '{folder}' não existe ou não é um diretório.", file=sys.stderr)
        return 1

    if args.renomear:
        return run_rename(folder)

    legacy = LegacyDocExtractor()
    try:
        entries, report = process_folder(folder, legacy)
    finally:
        legacy.close()

    output_path = folder / OUTPUT_FILENAME
    write_error: Optional[str] = None
    try:
        write_json(build_output(entries), output_path)
    except OSError as exc:
        write_error = str(exc)

    print_report(report, len(entries), output_path, write_error)
    return 2 if write_error else 0


if __name__ == "__main__":
    sys.exit(main())
