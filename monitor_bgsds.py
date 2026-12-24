"""Uso: python monitor_bgsds.py --data 23/12/2026
Acrescente --telegram para enviar o PDF com o resumo da consulta manual.
Sem argumentos, processa pendências e envia os PDFs com os resumos ao Telegram.
Dependências: python -m pip install requests beautifulsoup4 PyPDF2
"""
import argparse
import time
import os
import re
from datetime import datetime
from html import escape
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from PyPDF2 import PdfReader

URL = "https://www.sds.pe.gov.br/boletim-geral"
PASTA = Path(__file__).resolve().parent
LAST_ID_FILE = PASTA / "last_bgsds_id.txt"
KEYWORDS = ["dominguez", "agostinho"]
MESES = "JAN FEV MAR ABR MAI JUN JUL AGO SET OUT NOV DEZ".split()


def parse_data(texto):
    m = re.search(r"DE\s*(\d{1,2})\s*([A-Z]{3})\s*(\d{4})", texto.upper())
    if m:
        try:
            return datetime(int(m[3]), MESES.index(m[2]) + 1, int(m[1]))
        except ValueError:
            pass
    return None


def consulta_sds(url, leitura):
    """Repete apenas downloads em caso de falha temporária."""
    esperas = (5, 15, 30)
    total = len(esperas) + 1
    for tentativa in range(1, total + 1):
        print(f"SDS — tentativa {tentativa}/{total}: {url}", flush=True)
        try:
            resp = requests.get(url, timeout=(25, leitura))
            if resp.status_code not in (408, 429, 500, 502, 503, 504):
                resp.raise_for_status()
                return resp
            motivo = f"HTTP {resp.status_code}"
            espera_servidor = resp.headers.get("Retry-After")
        except requests.exceptions.SSLError:
            raise
        except (requests.Timeout, requests.ConnectionError,
                requests.exceptions.ChunkedEncodingError) as erro:
            motivo = type(erro).__name__
            espera_servidor = None
        if tentativa == total:
            raise RuntimeError(f"SDS sem resposta válida após {total} tentativas ({motivo}). "
                               "Verifique o acesso pelo GitHub Actions e execute novamente.")
        pausa = esperas[tentativa - 1]
        if espera_servidor:
            if not espera_servidor.isdigit() or int(espera_servidor) > 120:
                raise RuntimeError(f"SDS pediu para aguardar ({espera_servidor}). Tente mais tarde.")
            pausa = max(pausa, int(espera_servidor))
        print(f"Falha na SDS ({motivo}). Nova tentativa em {pausa} s.", flush=True)
        time.sleep(pausa)


def lista_boletins():
    resp = consulta_sds(URL, 60)
    resp.raise_for_status()
    links = {}
    for a in BeautifulSoup(resp.text, "html.parser").select("a[href]"):
        titulo = a.get_text(" ", strip=True)
        if "BGSDS" not in titulo.upper():
            continue
        data = parse_data(titulo)
        if data:
            url = urljoin(URL, a["href"].strip()).replace(" ", "%20")
            url = re.sub(r"^https?://(?:www\.)?sds\.pe\.gov\.br/",
                         "https://www.sds.pe.gov.br/", url)
            links[url] = (data, titulo, url)
    return sorted(links.values(), key=lambda item: item[0])


def carrega_ultimo():
    if LAST_ID_FILE.exists():
        return datetime.fromisoformat(LAST_ID_FILE.read_text(encoding="utf-8-sig").strip())
    return None


def envia_telegram(mensagem, arquivo):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise RuntimeError("Configure TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID.")
    try:
        with arquivo.open("rb") as pdf:
            resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendDocument",
                data={"chat_id": chat, "caption": mensagem, "parse_mode": "HTML"},
                files={"document": (arquivo.name, pdf, "application/pdf")},
                timeout=180,
            )
        resposta = resp.json()
        if not resp.ok or not resposta.get("ok") or not resposta.get("result", {}).get("document"):
            detalhe = resposta.get("description", "Documento não confirmado")
            raise RuntimeError(f"Telegram recusou {arquivo.name}: {detalhe}")
        print("Anexo confirmado pelo Telegram:", arquivo.name,
              "ID da mensagem:", resposta["result"].get("message_id"))
    except (requests.RequestException, ValueError):
        raise RuntimeError("Falha no envio ao Telegram. Confira a conexão e as credenciais.") from None


def processa(item, enviar):
    data, titulo, url = item
    print(titulo, url)
    resp = consulta_sds(url, 120)
    resp.raise_for_status()
    pdf = PdfReader(BytesIO(resp.content))
    nome = re.sub(r'[^\w .-]', '_', titulo)
    if not nome.lower().endswith(".pdf"):
        nome += ".pdf"
    pasta = PASTA / "boletins"
    pasta.mkdir(exist_ok=True)
    arquivo = pasta / nome
    arquivo.write_bytes(resp.content)
    print("PDF salvo em", arquivo)
    texto = "\n".join(p.extract_text() or "" for p in pdf.pages).casefold()
    linhas = ["<b>Relatório do Boletim Geral da SDS/PE</b>", escape(titulo),
              f'<a href="{escape(url)}">Abrir PDF</a>']
    if not texto.strip():
        linhas.append("⚠️ PDF sem texto extraível. Confira o arquivo manualmente.")
    else:
        for palavra in KEYWORDS:
            status = "✅ encontrada" if palavra.casefold() in texto else "❌ não encontrada"
            linhas.append(f"• {escape(palavra)}: {status}")
    print("\n".join(linhas[3:]))
    if enviar:
        envia_telegram("\n".join(linhas), arquivo)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", help="Consulta manual em DD/MM/AAAA, sem alterar o TXT")
    parser.add_argument("--telegram", action="store_true", help="Enviar também na consulta manual")
    args = parser.parse_args()
    alvo = datetime.strptime(args.data, "%d/%m/%Y") if args.data else None
    print("Consultando a lista de boletins da SDS...", flush=True)
    boletins = lista_boletins()
    if not boletins:
        raise RuntimeError("Nenhum boletim identificado na página da SDS.")
    if alvo:
        selecionados = [b for b in boletins if b[0] == alvo]
        if not selecionados:
            raise RuntimeError(f"Nenhum boletim encontrado para {args.data}.")
        for item in selecionados:
            processa(item, args.telegram)
        return

    ultima = carrega_ultimo()
    print("Última data no TXT:", ultima)
    print("Data mais recente no site:", boletins[-1][0])
    # Na primeira execução, limita a busca ao dia mais recente.
    pendentes = [b for b in boletins if (b[0] > ultima if ultima else b[0] == boletins[-1][0])]
    print("Boletins pendentes:", len(pendentes))
    if not pendentes:
        print("Nenhuma atualização.")
    for dia in sorted({b[0] for b in pendentes}):
        for item in pendentes:
            if item[0] == dia:
                processa(item, True)
        # Só avança após concluir todos os envios do dia.
        LAST_ID_FILE.write_text(dia.isoformat(), encoding="utf-8")
        print("TXT atualizado para", dia.isoformat())


if __name__ == "__main__":
    try:
        main()
    except Exception as erro:
        raise SystemExit(f"Erro: {erro}") from None
