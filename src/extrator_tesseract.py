"""Extrai o texto de todos os PDFs de uma pasta com o Tesseract OCR do projeto.

Uso:
    python src/main.py "C:\\caminho\\para\\pasta"
"""

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import pypdfium2 as pdfium
except ImportError:
    sys.exit("[ERRO] Dependências ausentes. Execute: pip install -r requirements.txt")

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
PASTA_TESSERACT = RAIZ_PROJETO / "tesseract"
NOME_RESULTADO = "Extraido.JSON"
IDIOMA = "por"
DPI = 300
MAX_PIXELS = 40_000_000        # reduz a resolução apenas em páginas gigantes
TEMPO_LIMITE_PAGINA = 300      # segundos
SEPARADOR_PAGINAS = "\n\n"


class ErroDocumento(Exception):
    """Falha que impede a extração completa de um documento."""


def validar_pasta(caminho: str) -> tuple[Path, list[Path]]:
    """Valida a pasta informada e devolve seus PDFs em ordem alfabética."""
    pasta = Path(caminho).expanduser()
    if not pasta.is_dir():
        raise ValueError(f"A pasta não existe ou não é um diretório: {pasta}")

    try:
        pdfs = sorted(
            (p for p in pasta.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"),
            key=lambda p: p.name.casefold(),
        )
    except OSError as erro:
        raise ValueError(f"Não foi possível ler a pasta: {erro}") from erro

    if not pdfs:
        raise ValueError(f"Nenhum arquivo PDF encontrado em: {pasta}")
    return pasta, pdfs


def executar_tesseract(executavel: Path, argumentos: list[str], entrada: bytes = b"") -> str:
    """Executa o Tesseract do projeto e devolve a saída como texto.

    O diretório de trabalho é a pasta do Tesseract, o que permite informar o
    tessdata por caminho relativo (evita problemas com acentos no caminho).
    """
    ambiente = os.environ.copy()
    ambiente.pop("TESSDATA_PREFIX", None)  # ignora instalações globais

    try:
        processo = subprocess.run(
            [str(executavel), *argumentos],
            input=entrada,
            capture_output=True,
            cwd=PASTA_TESSERACT,
            env=ambiente,
            timeout=TEMPO_LIMITE_PAGINA,
            check=False,
        )
    except subprocess.TimeoutExpired as erro:
        raise ErroDocumento("o Tesseract excedeu o tempo limite") from erro
    except OSError as erro:
        raise ErroDocumento(f"não foi possível executar o Tesseract: {erro}") from erro

    if processo.returncode != 0:
        detalhe = processo.stderr.decode("utf-8", errors="replace").strip()
        raise ErroDocumento(
            f"o Tesseract falhou (código {processo.returncode}): {detalhe}"
        )
    return processo.stdout.decode("utf-8", errors="replace")


def configurar_tesseract() -> Path:
    """Localiza o executável e o idioma do projeto e testa o funcionamento."""
    executavel = PASTA_TESSERACT / "tesseract.exe"
    modelo = PASTA_TESSERACT / "tessdata" / f"{IDIOMA}.traineddata"

    for arquivo in (executavel, modelo):
        if not arquivo.is_file():
            raise RuntimeError(f"Arquivo não encontrado: {arquivo}")

    try:
        idiomas = executar_tesseract(
            executavel, ["--tessdata-dir", "tessdata", "--list-langs"]
        )
    except ErroDocumento as erro:
        raise RuntimeError(str(erro)) from erro

    if IDIOMA not in idiomas.split():
        raise RuntimeError(f"O Tesseract não reconheceu o idioma '{IDIOMA}'.")
    return executavel


def converter_pagina(documento: "pdfium.PdfDocument", indice: int) -> bytes:
    """Converte uma página do PDF em uma imagem PNG em tons de cinza."""
    try:
        pagina = documento[indice]
        largura, altura = pagina.get_size()  # em pontos (1/72 de polegada)
        escala = min(DPI / 72, (MAX_PIXELS / (largura * altura)) ** 0.5)
        imagem = pagina.render(scale=escala, grayscale=True).to_pil()
        buffer = io.BytesIO()
        dpi_real = round(escala * 72)
        imagem.save(buffer, format="PNG", dpi=(dpi_real, dpi_real))
        pagina.close()
        return buffer.getvalue()
    except Exception as erro:
        raise ErroDocumento(f"falha ao converter a página {indice + 1}: {erro}") from erro


def processar_pdf(caminho: Path, tesseract: Path) -> str:
    """Extrai o texto de todas as páginas de um PDF.

    Qualquer página com falha invalida o documento, para que o JSON nunca
    contenha um conteúdo incompleto.
    """
    try:
        documento = pdfium.PdfDocument(caminho)
        documento.init_forms()  # inclui campos preenchidos de formulários
        total = len(documento)
    except Exception as erro:
        raise ErroDocumento(f"falha ao ler o PDF: {erro}") from erro

    try:
        paginas = []
        for indice in range(total):
            print(f"  Página {indice + 1}/{total}...", flush=True)
            imagem = converter_pagina(documento, indice)
            texto = executar_tesseract(
                tesseract,
                ["stdin", "stdout", "--tessdata-dir", "tessdata",
                 "-l", IDIOMA, "--oem", "1", "--psm", "3"],
                imagem,
            )
            paginas.append(texto.replace("\r\n", "\n").replace("\f", "").strip())
    finally:
        documento.close()

    if not any(paginas):
        raise ErroDocumento("nenhum texto foi reconhecido no documento")
    return SEPARADOR_PAGINAS.join(paginas)


def gerar_json(pasta: Path, resultados: dict[str, str]) -> Path:
    """Grava o Extraido.JSON em UTF-8, sem deixar arquivo pela metade."""
    destino = pasta / NOME_RESULTADO
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=pasta, suffix=".tmp", delete=False
        ) as arquivo:
            temporario = Path(arquivo.name)
            json.dump(resultados, arquivo, ensure_ascii=False, indent=4)
        os.replace(temporario, destino)
    finally:
        if temporario and temporario.exists():
            temporario.unlink()
    return destino


def main() -> int:
    """Coordena a extração. Retorna 0 (sucesso), 1 (houve erros) ou 2 (não iniciou)."""
    # Evita falhas ao exibir nomes com caracteres que o terminal não suporta.
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(description="Extrai texto de PDFs com OCR.")
    parser.add_argument("pasta", help="pasta que contém os arquivos PDF")
    argumentos = parser.parse_args()

    try:
        pasta, pdfs = validar_pasta(argumentos.pasta)
        tesseract = configurar_tesseract()
    except (ValueError, RuntimeError) as erro:
        print(f"[ERRO] {erro}")
        return 2

    print("Iniciando extração de documentos...\n")
    resultados: dict[str, str] = {}
    erros = 0

    for numero, pdf in enumerate(pdfs, start=1):
        print(f"[{numero}/{len(pdfs)}] Processando: {pdf.name}", flush=True)
        try:
            resultados[pdf.stem] = processar_pdf(pdf, tesseract)
            print("[OK] Extração concluída.\n")
        except Exception as erro:  # um documento com problema não interrompe o lote
            erros += 1
            print(f"[ERRO] Não foi possível processar o documento: {erro}\n")

    codigo = 1 if erros else 0
    if resultados:
        try:
            gerar_json(pasta, resultados)
            print(f"{NOME_RESULTADO} gerado com sucesso.\n")
        except OSError as erro:
            print(f"[ERRO] Não foi possível gravar o {NOME_RESULTADO}: {erro}\n")
            codigo = 1
    else:
        print(f"Nenhum documento extraído. O {NOME_RESULTADO} não foi criado nem alterado.\n")

    print(f"Documentos processados: {len(pdfs)}")
    print(f"Documentos extraídos: {len(resultados)}")
    print(f"Documentos com erro: {erros}")
    return codigo


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nExecução interrompida pelo usuário.")
