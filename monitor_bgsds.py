"""Uso: python bgsds.py --data 23/12/2026
Acrescente --telegram para enviar o resumo da consulta manual.
Sem argumentos, processa pendências e envia os resumos ao Telegram.
Dependências: python -m pip install requests beautifulsoup4 PyPDF2
"""
import argparse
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


def lista_boletins():
    resp = requests.get(URL, timeout=60)
    resp.raise_for_status()
    links = {}
