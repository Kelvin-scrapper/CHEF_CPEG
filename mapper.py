"""
CHEF_CPEG mapper — CPEG Caisse de prévoyance de l'État de Genève

Responsibility: EXTRACT + TRANSFORM.
  Opens the annual report PDF (pdfplumber), extracts:
    - Total assets (TOTAL ACTIF) from the Bilan page
    - Asset allocation table from the "Présentation des placements par catégorie" section
      Columns: Allocation effective (current year) | Allocation effective (previous year) | Cible (target)
  Produces a 2-header-row output DataFrame with one row per year.

Raw PDF layout (53 pages, French):
  Bilan page:  "TOTAL ACTIF {cur_value} {prev_value}"  (values use apostrophe thousands separator)
  Allocation table page: text table with "Classe d'actifs | 31.12.YYYY | 31.12.YYYY-1 | Cible | Min.-max."
    Values use comma decimal: "3,7%" → 3.7
    "Autres placements alternatifs" label splits across two lines; numbers on the following line.

Output: 2 header rows (codes, descriptions) + one data row per year, sorted ascending.
38 series → loaded from headers.json
"""

import json
import logging
import os
import re
from datetime import datetime

import pandas as pd
import pdfplumber

if hasattr(__import__("sys").stdout, "reconfigure"):
    __import__("sys").stdout.reconfigure(encoding="utf-8", errors="replace")

with open(os.path.join(os.path.dirname(__file__), "headers.json"), encoding="utf-8") as _f:
    COLUMN_HEADERS = json.load(_f)

# Codes that have an actual allocation entry but no target allocation entry in headers.json
_ACTUAL_CODES  = {c for c in COLUMN_HEADERS["codes"] if c and "ACTUALALLOCATION" in c}
_TARGET_CODES  = {c for c in COLUMN_HEADERS["codes"] if c and "TARGETALLOCATION" in c}
# Asset-class tokens present in actual but missing from target (e.g. "OTHERASSETS")
_NO_TARGET_CLASSES = {
    c.split(".")[1] for c in _ACTUAL_CODES
    if c.replace("ACTUALALLOCATION", "TARGETALLOCATION") not in _TARGET_CODES
}
# The one LEVEL series code (total assets)
_TOTAL_CODE = next((c for c in COLUMN_HEADERS["codes"] if c and "LEVEL" in c), None)

# ── French label → asset class code ──────────────────────────────────────────

def _match_label(line: str):
    s = line.lower()
    if "liquidit" in s:                                     return "BILLS"
    if "simultan" in s:                                     return "STLOANS"
    if "obligations en chf" in s:                           return "DOMESTICBONDSLOCALFX"
    if "gouvernementales" in s:                             return "FOREIGNGOVTBONDS"
    if "entreprises" in s:                                  return "FOREIGNCORPORATEBONDS"
    if "obligations" in s and "pays" in s:                  return "EMERGINGMARKETBONDS"
    if "rendement" in s:                                    return "HIGHYIELDBONDS"
    if "actions suisse" in s:                               return "DOMESTICEQUITIES"
    if "actions europe" in s:                               return "EUROPEEQUITIES"
    if "actions" in s and ("rique" in s or "am" in s and "nord" in s): return "AMERICAEQUITIES"
    if "pacifiques" in s:                                   return "PASIFICEQUITIES"
    if "actions" in s and "pays" in s:                      return "EMERGINGMARKETEQUITIES"
    if "private equity" in s:                               return "PRIVATEEQUITY"
    if "infrastructures" in s:                              return "INFRASTRUCTURE"
    if "placements alternatifs" in s:                       return "OTHER"
    if "immobilier direct" in s:                            return "DOMESTICREALESTATE"
    if "immobilier indirect" in s:                          return "INDIRECTREALESTATE"
    if "hypoth" in s:                                       return "MORTGAGES"
    if "autres actifs" in s:                                return "OTHERASSETS"
    return None


def _parse_pct(s: str):
    """'3,7%' or '16%' or '0,0' → float, or None on failure."""
    try:
        return float(s.strip().replace("%", "").replace(",", ".").strip())
    except ValueError:
        return None


# ── PDF extraction ────────────────────────────────────────────────────────────

def _extract_total_assets(pdf) -> dict:
    """
    Scan for the Bilan page and return {str(year): float} for TOTAL ACTIF.
    Handles apostrophe thousands separator: "22'829'819'624" → 22829819624.0
    """
    for page in pdf.pages:
        text = page.extract_text() or ""
        if "TOTAL ACTIF" not in text:
            continue
        year_matches = re.findall(r"31\.12\.(\d{4})", text)
        years = [int(y) for y in year_matches[:2]]
        for line in text.split("\n"):
            if "TOTAL ACTIF" in line:
                rest = line.split("ACTIF", 1)[1]
                raw = re.findall(r"[\d']+", rest)
                values = []
                for n in raw:
                    clean = n.replace("'", "")
                    if len(clean) >= 6:
                        try:
                            values.append(float(clean))
                        except ValueError:
                            pass
                result = {}
                for i, yr in enumerate(years):
                    if i < len(values):
                        result[str(yr)] = values[i]
                if result:
                    return result
    return {}


def _extract_allocation_table(pdf) -> tuple:
    """
    Find the allocation table page and return (year_cur, year_prev, rows).
    rows = {asset_code: [actual_cur, actual_prev, target_or_None]}
    """
    for page in pdf.pages:
        text = page.extract_text() or ""
        if "Classe d" not in text or "Allocation effective" not in text:
            continue
        if "Allocation strat" not in text:
            continue
        return _parse_allocation_text(text)
    return None, None, {}


def _parse_allocation_text(text: str) -> tuple:
    lines = text.split("\n")

    # Detect year header: "... 31.12.2024 31.12.2023 Cible ..."
    year_cur = year_prev = None
    start_idx = None
    for i, line in enumerate(lines):
        m = re.findall(r"31\.12\.(\d{4})", line)
        if len(m) >= 2:
            year_cur, year_prev = int(m[0]), int(m[1])
            start_idx = i + 1
            break

    if start_idx is None:
        logging.warning("[mapper] Allocation table header not found")
        return None, None, {}

    rows = {}
    pending_label = None

    for line in lines[start_idx:]:
        # Stop at the next major section
        if "Exposition mon" in line:
            break
        # Skip parenthetical subtitle lines (Insurance-Linked Securities)
        if line.strip().startswith("(") and "%" not in line:
            continue

        # Extract percentage values from the line
        pct_tokens = re.findall(r"-?\d+[,\.]\d+%?|-?\d+%", line)
        parsed = []
        for tok in pct_tokens:
            v = _parse_pct(tok)
            if v is not None:
                parsed.append(v)

        code = _match_label(line)

        if code and parsed:
            # Label and values on the same line
            rows[code] = parsed[:3]   # [actual_cur, actual_prev, target]
            pending_label = None
        elif code and not parsed:
            # Label only — values on the next line
            pending_label = code
        elif pending_label and parsed:
            rows[pending_label] = parsed[:3]
            pending_label = None

    return year_cur, year_prev, rows


# ── Mapping to RMP codes ──────────────────────────────────────────────────────

def _build_period_data(year_cur: int, year_prev: int, alloc_rows: dict,
                       totals: dict) -> dict:
    """
    Return {period_str: {rmp_code: value}} for both years.
    Current year gets actual + target.  Previous year gets actual only.
    """
    periods = {}

    for yr, col_idx, include_target in [
        (year_cur,  0, True),
        (year_prev, 1, False),
    ]:
        period = str(yr)
        data = {}

        total = totals.get(period)
        if total is not None and _TOTAL_CODE:
            data[_TOTAL_CODE] = total

        for code, vals in alloc_rows.items():
            actual_code = f"CPEG.{code}.ACTUALALLOCATION.NONE.A.1@CPEG"
            target_code = f"CPEG.{code}.TARGETALLOCATION.NONE.A.1@CPEG"

            if col_idx < len(vals) and vals[col_idx] is not None:
                data[actual_code] = vals[col_idx]

            if include_target and code not in _NO_TARGET_CLASSES and len(vals) > 2 and vals[2] is not None:
                data[target_code] = vals[2]

        periods[period] = data

    return periods


# ── Output row assembly ───────────────────────────────────────────────────────

def _record_to_row(period: str, data: dict) -> list:
    codes = COLUMN_HEADERS["codes"]
    row = [period] + [None] * (len(codes) - 1)
    for i, code in enumerate(codes[1:], start=1):
        val = data.get(code)
        if val is not None:
            try:
                row[i] = float(val)
            except (ValueError, TypeError):
                row[i] = val
    return row


# ── Public interface ──────────────────────────────────────────────────────────

def map_to_output(pdf_path: str, existing_path: str = None) -> pd.DataFrame:
    """
    Extract data from the PDF and merge into existing history.

    pdf_path:      path to downloaded CPEG annual report PDF
    existing_path: path to existing DATA xlsx (rows 0/1 = headers, row 2+ = data)

    Returns DataFrame with 2 header rows + date-sorted data rows.
    """
    existing_rows: dict = {}
    if existing_path and os.path.exists(existing_path):
        ex = pd.read_excel(existing_path, header=None)
        for _, r in ex.iloc[2:].iterrows():
            period = str(r.iloc[0]) if pd.notna(r.iloc[0]) else None
            if period:
                existing_rows[period] = list(r)
        print(f"[mapper] Loaded {len(existing_rows)} existing rows from {existing_path}")

    with pdfplumber.open(pdf_path) as pdf:
        totals = _extract_total_assets(pdf)
        year_cur, year_prev, alloc_rows = _extract_allocation_table(pdf)

    if year_cur is None:
        year_cur = datetime.utcnow().year
        print(f"[mapper] WARNING: Could not detect year, using {year_cur}")

    print(f"[mapper] Report year: {year_cur} (comparison: {year_prev})")
    print(f"[mapper] Total assets: {totals}")
    print(f"[mapper] Asset classes extracted: {len(alloc_rows)}")

    new_periods = _build_period_data(year_cur, year_prev, alloc_rows, totals)

    for period, data in new_periods.items():
        existing_rows[period] = _record_to_row(period, data)

    sorted_rows = [existing_rows[d] for d in sorted(existing_rows)]
    all_rows = [COLUMN_HEADERS["codes"], COLUMN_HEADERS["descriptions"]] + sorted_rows
    return pd.DataFrame(all_rows)


def build_metadata_rows() -> list:
    """Return list of metadata dicts for each series — used by main.py for META xlsx."""
    codes = COLUMN_HEADERS["codes"][1:]
    descs = COLUMN_HEADERS["descriptions"][1:]
    rows = []
    for code, desc in zip(codes, descs):
        unit = "CHF" if "LEVEL" in code else "%"
        rows.append({
            "CODE":              code,
            "DESCRIPTION":       desc,
            "FREQUENCY":         "Annual",
            "UNIT":              unit,
            "SOURCE_NAME":       "CPEG",
            "SOURCE_URL":        "https://www.cpeg.ch/documents/",
            "DATASET":           "CHEF_CPEG",
            "NEXT_RELEASE_DATE": "",
        })
    return rows
