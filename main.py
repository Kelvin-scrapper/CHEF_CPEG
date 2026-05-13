"""
CHEF_CPEG main — CPEG Caisse de prévoyance de l'État de Genève

Outputs:
  output/CHEF_CPEG_DATA_YYYYMMDD.xlsx
  output/CHEF_CPEG_META_YYYYMMDD.xlsx
  output/CHEF_CPEG_YYYYMMDD.ZIP

Usage:
  cd CHEF_CPEG
  python main.py
  python main.py --seed path/to/existing_data.xlsx
"""

import argparse
import os
import zipfile
from datetime import datetime, timezone

import openpyxl
import pandas as pd

import mapper
import scraper

OUTPUT_DIR    = "output"
DOWNLOADS_DIR = "downloads"
OUTPUT_PREFIX = "CHEF_CPEG"


def _datestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d")


def _apply_number_format(filepath: str) -> None:
    wb = openpyxl.load_workbook(filepath)
    ws = wb.active
    for row in ws.iter_rows(min_row=3, min_col=2):
        for cell in row:
            if isinstance(cell.value, (int, float)):
                cell.number_format = "#,##0.##"
    wb.save(filepath)


def _save_data(df: pd.DataFrame, datestamp: str) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, f"{OUTPUT_PREFIX}_DATA_{datestamp}.xlsx")
    df.to_excel(path, index=False, header=False)
    _apply_number_format(path)
    print(f"[main] DATA saved: {path}")
    return path


def _save_metadata(datestamp: str) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, f"{OUTPUT_PREFIX}_META_{datestamp}.xlsx")
    rows = mapper.build_metadata_rows()
    pd.DataFrame(rows).to_excel(path, index=False)
    print(f"[main] META saved: {path}")
    return path


def _create_zip(data_path: str, meta_path: str, datestamp: str) -> str:
    zip_path = os.path.join(OUTPUT_DIR, f"{OUTPUT_PREFIX}_{datestamp}.ZIP")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(data_path, arcname=os.path.basename(data_path))
        zf.write(meta_path, arcname=os.path.basename(meta_path))
    print(f"[main] ZIP saved: {zip_path}")
    return zip_path


def run(seed_path: str = None) -> None:
    datestamp = _datestamp()

    pdf_path = scraper.fetch_data(DOWNLOADS_DIR)

    existing_path = seed_path
    if existing_path is None:
        # Auto-detect the latest DATA file in output/
        if os.path.isdir(OUTPUT_DIR):
            data_files = sorted(
                f for f in os.listdir(OUTPUT_DIR)
                if f.startswith(OUTPUT_PREFIX + "_DATA_") and f.endswith(".xlsx")
            )
            if data_files:
                existing_path = os.path.join(OUTPUT_DIR, data_files[-1])
                print(f"[main] Using existing data: {existing_path}")

    df = mapper.map_to_output(pdf_path, existing_path)

    data_path = _save_data(df, datestamp)
    meta_path = _save_metadata(datestamp)
    _create_zip(data_path, meta_path, datestamp)


def main() -> None:
    parser = argparse.ArgumentParser(description="CHEF_CPEG pipeline")
    parser.add_argument(
        "--seed",
        metavar="PATH",
        default=None,
        help="Path to existing DATA xlsx to merge history into",
    )
    args = parser.parse_args()
    run(seed_path=args.seed)


if __name__ == "__main__":
    main()
