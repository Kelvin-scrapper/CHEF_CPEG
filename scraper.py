"""
CHEF_CPEG scraper — CPEG Caisse de prévoyance de l'État de Genève

Responsibility: DOWNLOAD ONLY.
  Fetches the latest "CPEG - Etats Financiers YYYY" annual report PDF
  from https://www.cpeg.ch/documents/ and saves it to downloads/.

Source: https://www.cpeg.ch/documents/

Usage:
  cd CHEF_CPEG
  python -c "import scraper; print(scraper.fetch_data())"
"""

import os
import re
from datetime import datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

PAGE_URL = "https://www.cpeg.ch/documents/"


def _find_latest_pdf_url() -> str:
    """Scan PAGE_URL for 'Etats Financiers' links and return the one with the highest year."""
    resp = requests.get(PAGE_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    candidates = []
    for a in soup.find_all("a", href=True):
        text = a.get_text(strip=True)
        href = a["href"]
        if "etats financiers" in text.lower() or "rapactivite" in href.lower():
            m = re.search(r"20\d{2}", text)
            year = int(m.group()) if m else 0
            full_url = urljoin(PAGE_URL, href)
            candidates.append((year, full_url))

    if not candidates:
        raise RuntimeError("[scraper] No 'Etats Financiers' PDF links found on page")

    candidates.sort(reverse=True)
    return candidates[0][1]


def fetch_data(downloads_dir: str = "downloads") -> str:
    """
    Download the latest CPEG annual financial report PDF.

    Saves to downloads_dir and returns the absolute file path.
    """
    os.makedirs(downloads_dir, exist_ok=True)
    abs_dir = os.path.abspath(downloads_dir)

    pdf_url = _find_latest_pdf_url()
    print(f"[scraper] PDF URL: {pdf_url}")

    year_match = re.search(r"20\d{2}", pdf_url)
    year = year_match.group() if year_match else datetime.utcnow().strftime("%Y")
    timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    filename = os.path.join(abs_dir, f"cpeg_etats_financiers_{year}_{timestamp}.pdf")

    resp = requests.get(pdf_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    if resp.status_code != 200:
        raise RuntimeError(f"[scraper] Download failed: HTTP {resp.status_code}")

    with open(filename, "wb") as f:
        f.write(resp.content)
    print(f"[scraper] Saved: {filename} ({len(resp.content):,} bytes)")
    return filename
