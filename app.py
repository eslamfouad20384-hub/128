
# -*- coding: utf-8 -*-
"""
EGX INVESTING DAILY CANDLES PRO
Independent Investing.com historical candles downloader.
No API key. No dependency on EGX AI PRO MAX.
"""

import os
import re
import csv
import json
import time
import random
import logging
import threading
from datetime import datetime, date, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote, urljoin

import requests
import pandas as pd
from bs4 import BeautifulSoup


# =====================================================
# 1. SETTINGS
# =====================================================

APP_NAME = "EGX INVESTING DAILY CANDLES PRO"

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")

os.makedirs(DATA_DIR, exist_ok=True)

STOCKS_FILE = os.path.join(ROOT, "stocks.txt")
MAPPING_FILE = os.path.join(DATA_DIR, "investing_mapping.csv")

ALL_FILE = os.path.join(DATA_DIR, "EGX_DAILY_CANDLES.csv")
LATEST_FILE = os.path.join(DATA_DIR, "LATEST_CANDLES.csv")
FAILED_FILE = os.path.join(DATA_DIR, "FAILED_STOCKS.csv")
PROGRESS_FILE = os.path.join(DATA_DIR, "progress.json")
LOG_FILE = os.path.join(DATA_DIR, "download.log")

WORKERS = 2
MAX_RETRIES = 3
TIMEOUT = 30
LOOKBACK_YEARS = 5

AJAX_URL = (
    "https://www.investing.com/instruments/HistoricalDataAjax"
)

SEARCH_URL = "https://www.investing.com/search/?q="

LOCK = threading.Lock()

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": "https://www.investing.com",
}


# =====================================================
# 2. LOGGING
# =====================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler()
    ]
)

log = logging.getLogger(APP_NAME)


# =====================================================
# 3. FILE INITIALIZATION
# =====================================================

def initialize_files():

    if not os.path.exists(STOCKS_FILE):

        with open(
            STOCKS_FILE,
            "w",
            encoding="utf-8"
        ) as f:

            f.write(
                "COMI\nCANA\nBIOC\nMFPC\n"
                "PHDC\nORAS\nHDBK\nEFIH\n"
            )

    if not os.path.exists(MAPPING_FILE):

        pd.DataFrame(
            columns=[
                "Ticker",
                "Slug",
                "Curr_ID",
                "Header"
            ]
        ).to_csv(
            MAPPING_FILE,
            index=False,
            encoding="utf-8-sig"
        )


def load_stocks():

    with open(
        STOCKS_FILE,
        "r",
        encoding="utf-8"
    ) as f:

        stocks = [
            x.strip().upper()
            for x in f
            if x.strip() and not x.strip().startswith("#")
        ]

    return list(dict.fromkeys(stocks))


def load_mapping():

    if not os.path.exists(MAPPING_FILE):
        return {}

    try:

        df = pd.read_csv(MAPPING_FILE).fillna("")

        result = {}

        for _, row in df.iterrows():

            ticker = str(row["Ticker"]).strip().upper()

            if ticker:

                result[ticker] = {
                    "slug": str(row["Slug"]).strip(),
                    "curr_id": str(row["Curr_ID"]).strip(),
                    "header": str(row["Header"]).strip()
                }

        return result

    except Exception:

        return {}


def save_mapping(mapping):

    rows = []

    for ticker, item in mapping.items():

        rows.append({
            "Ticker": ticker,
            "Slug": item.get("slug", ""),
            "Curr_ID": item.get("curr_id", ""),
            "Header": item.get("header", "")
        })

    pd.DataFrame(rows).to_csv(
        MAPPING_FILE,
        index=False,
        encoding="utf-8-sig"
    )


# =====================================================
# 4. PROGRESS
# =====================================================

def load_progress():

    if not os.path.exists(PROGRESS_FILE):
        return {}

    try:

        with open(
            PROGRESS_FILE,
            "r",
            encoding="utf-8"
        ) as f:

            return json.load(f)

    except Exception:

        return {}


def save_progress(progress):

    with LOCK:

        temp = PROGRESS_FILE + ".tmp"

        with open(
            temp,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                progress,
                f,
                ensure_ascii=False,
                indent=2
            )

        os.replace(temp, PROGRESS_FILE)


# =====================================================
# 5. HTTP SESSION
# =====================================================

def new_session():

    session = requests.Session()

    session.headers.update(HEADERS)

    return session


# =====================================================
# 6. INVESTING SEARCH
# =====================================================

def discover_instrument(session, ticker):

    """
    Attempts to find the instrument page from Investing search.
    Search results must be checked before relying on them.
    """

    url = SEARCH_URL + quote(ticker)

    response = session.get(
        url,
        timeout=TIMEOUT
    )

    if response.status_code in (403, 429):
        raise RuntimeError(
            f"Investing search blocked: HTTP {response.status_code}"
        )

    response.raise_for_status()

    soup = BeautifulSoup(
        response.text,
        "lxml"
    )

    candidates = []

    for a in soup.find_all("a", href=True):

        href = a["href"]

        text = a.get_text(" ", strip=True).upper()

        if "/equities/" not in href.lower():
            continue

        if "historical-data" in href.lower():
            continue

        if ticker in text:

            candidates.insert(
                0,
                (href, text)
            )

        else:

            candidates.append(
                (href, text)
            )

    if not candidates:

        raise RuntimeError(
            "No matching equity page found in Investing search"
        )

    # Prefer exact ticker text, otherwise first candidate.
    page_url, title = candidates[0]

    page_url = urljoin(
        "https://www.investing.com",
        page_url
    )

    return page_url, title


# =====================================================
# 7. EXTRACT INSTRUMENT ID
# =====================================================

def extract_instrument_id(html):

    patterns = [
        r'pair_id\s*=\s*["\']?(\d+)',
        r'"pairId"\s*:\s*["\']?(\d+)',
        r'"pair_id"\s*:\s*["\']?(\d+)',
        r'data-instrument-id=["\'](\d+)',
        r'"instrumentId"\s*:\s*["\']?(\d+)',
    ]

    for pattern in patterns:

        match = re.search(
            pattern,
            html,
            re.IGNORECASE
        )

        if match:
            return match.group(1)

    return None


def resolve_stock(session, ticker, mapping):

    existing = mapping.get(ticker, {})

    curr_id = existing.get("curr_id", "")
    slug = existing.get("slug", "")
    header = existing.get("header", "")

    if curr_id:

        return {
            "ticker": ticker,
            "curr_id": curr_id,
            "slug": slug,
            "header": header or ticker + " Historical Data"
        }

    page_url, title = discover_instrument(
        session,
        ticker
    )

    response = session.get(
        page_url,
        timeout=TIMEOUT
    )

    response.raise_for_status()

    curr_id = extract_instrument_id(
        response.text
    )

    if not curr_id:

        raise RuntimeError(
            "Instrument ID not found in page HTML"
        )

    slug = page_url.rstrip("/").split("/")[-1]

    header = (
        title.strip()
        if title.strip()
        else ticker + " Historical Data"
    )

    mapping[ticker] = {
        "slug": slug,
        "curr_id": curr_id,
        "header": header
    }

    save_mapping(mapping)

    return {
        "ticker": ticker,
        "curr_id": curr_id,
        "slug": slug,
        "header": header
    }


# =====================================================
# 8. NUMBER PARSING
# =====================================================

def parse_number(value):

    if value is None:
        return None

    value = str(value).strip()

    value = value.replace(",", "")
    value = value.replace("−", "-")

    value = re.sub(
        r"[^0-9.+-]",
        "",
        value
    )

    try:
        return float(value)

    except Exception:
        return None


def parse_volume(value):

    if value is None:
        return None

    value = str(value).strip().upper()

    multiplier = 1

    if value.endswith("K"):

        multiplier = 1_000
        value = value[:-1]

    elif value.endswith("M"):

        multiplier = 1_000_000
        value = value[:-1]

    elif value.endswith("B"):

        multiplier = 1_000_000_000
        value = value[:-1]

    result = parse_number(value)

    if result is None:
        return None

    return result * multiplier


# =====================================================
# 9. HISTORICAL AJAX REQUEST
# =====================================================

def fetch_history_chunk(
    session,
    instrument,
    start_date,
    end_date
):

    ticker = instrument["ticker"]

    curr_id = instrument["curr_id"]

    referer = (
        "https://www.investing.com/equities/"
        + instrument["slug"]
    )

    headers = {
        "Referer": referer,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "text/html, */*",
    }

    payload = {

        "curr_id": curr_id,

        "smlID": str(
            random.randint(1_000_000, 99_999_999)
        ),

        "header": instrument["header"],

        "st_date": start_date.strftime("%m/%d/%Y"),

        "end_date": end_date.strftime("%m/%d/%Y"),

        "interval_sec": "Daily",

        "sort_col": "date",

        "sort_ord": "DESC",

        "action": "historical_data"

    }

    response = session.post(
        AJAX_URL,
        data=payload,
        headers=headers,
        timeout=TIMEOUT
    )

    if response.status_code in (403, 429):

        raise RuntimeError(
            f"Historical request blocked: HTTP {response.status_code}"
        )

    response.raise_for_status()

    try:

        data = response.json()

        html = data.get(
            "html",
            data.get("historyRows", "")
        )

    except Exception:

        html = response.text

    if not html:

        return []

    soup = BeautifulSoup(
        html,
        "lxml"
    )

    table = soup.find(
        "table",
        id="curr_table"
    )

    if table is None:
        table = soup.find("table")

    if table is None:
        return []

    output = []

    for tr in table.select("tbody tr"):

        cells = tr.find_all("td")

        if len(cells) < 6:
            continue

        values = []

        for cell in cells:

            raw = cell.get("data-real-value")

            if raw is None:
                raw = cell.get_text(" ", strip=True)

            values.append(raw)

        try:

            # Investing often provides Unix timestamps in data-real-value.
            raw_date = values[0]

            if str(raw_date).isdigit():

                timestamp = int(raw_date)

                if timestamp > 10**11:
                    timestamp = timestamp / 1000

                candle_date = datetime.fromtimestamp(
                    timestamp
                ).date()

            else:

                candle_date = pd.to_datetime(
                    raw_date,
                    errors="coerce"
                ).date()

            row = {

                "Ticker": ticker,

                "Date": candle_date.isoformat(),

                "Close": parse_number(values[1]),

                "Open": parse_number(values[2]),

                "High": parse_number(values[3]),

                "Low": parse_number(values[4]),

                "Volume": parse_volume(values[5]),

                "Source": "Investing.com"

            }

            if validate_candle(row):
                output.append(row)

        except Exception:

            continue

    return output


# =====================================================
# 10. CANDLE VALIDATION
# =====================================================

def validate_candle(row):

    try:

        o = float(row["Open"])
        h = float(row["High"])
        l = float(row["Low"])
        c = float(row["Close"])

        if min(o, h, l, c) <= 0:
            return False

        if h < max(o, c, l):
            return False

        if l > min(o, c, h):
            return False

        volume = row.get("Volume")

        if volume is not None and pd.notna(volume):

            if float(volume) < 0:
                return False

        return True

    except Exception:

        return False


# =====================================================
# 11. DOWNLOAD ONE STOCK
# =====================================================

def download_stock(ticker, mapping):

    try:

        session = new_session()

        instrument = resolve_stock(
            session,
            ticker,
            mapping
        )

        end_date = date.today()

        start_date = end_date - timedelta(
            days=365 * LOOKBACK_YEARS
        )

        all_rows = []

        # Divide the requested period into 12-month chunks.
        chunk_end = end_date

        while chunk_end >= start_date:

            chunk_start = max(
                start_date,
                chunk_end - timedelta(days=364)
            )

            rows = fetch_history_chunk(
                session,
                instrument,
                chunk_start,
                chunk_end
            )

            all_rows.extend(rows)

            chunk_end = chunk_start - timedelta(days=1)

            time.sleep(
                random.uniform(1.5, 3.0)
            )

        # Unique candle per ticker/date.
        unique = {}

        for row in all_rows:

            unique[
                (row["Ticker"], row["Date"])
            ] = row

        rows = list(unique.values())

        rows.sort(
            key=lambda x: x["Date"]
        )

        if not rows:

            raise RuntimeError(
                "No valid historical candles returned"
            )

        return {
            "ticker": ticker,
            "status": "success",
            "rows": rows,
            "error": ""
        }

    except Exception as exc:

        return {
            "ticker": ticker,
            "status": "failed",
            "rows": [],
            "error": str(exc)
        }


# =====================================================
# 12. SAVE DATA SAFELY
# =====================================================

def save_candles(rows):

    if not rows:
        return

    new_df = pd.DataFrame(rows)

    with LOCK:

        if os.path.exists(ALL_FILE):

            old_df = pd.read_csv(ALL_FILE)

            new_df = pd.concat(
                [old_df, new_df],
                ignore_index=True
            )

        new_df["Date"] = pd.to_datetime(
            new_df["Date"],
            errors="coerce"
        )

        new_df = new_df.dropna(
            subset=[
                "Ticker",
                "Date",
                "Open",
                "High",
                "Low",
                "Close"
            ]
        )

        new_df = new_df.drop_duplicates(
            subset=["Ticker", "Date"],
            keep="last"
        )

        new_df = new_df.sort_values(
            ["Ticker", "Date"]
        )

        new_df["Date"] = (
            new_df["Date"].dt.strftime("%Y-%m-%d")
        )

        temp = ALL_FILE + ".tmp"

        new_df.to_csv(
            temp,
            index=False,
            encoding="utf-8-sig"
        )

        os.replace(temp, ALL_FILE)


# =====================================================
# 13. LATEST CANDLE EXPORT
# =====================================================

def export_latest():

    if not os.path.exists(ALL_FILE):
        return

    df = pd.read_csv(ALL_FILE)

    if df.empty:
        return

    df["Date"] = pd.to_datetime(
        df["Date"],
        errors="coerce"
    )

    latest = (
        df.sort_values("Date")
        .groupby("Ticker", as_index=False)
        .tail(1)
        .sort_values("Ticker")
    )

    latest["Date"] = (
        latest["Date"].dt.strftime("%Y-%m-%d")
    )

    # This is the latest available candle, not a claim
    # that every stock has today's completed session.
    latest.to_csv(
        LATEST_FILE,
        index=False,
        encoding="utf-8-sig"
    )


# =====================================================
# 14. MAIN ENGINE
# =====================================================

def main():

    initialize_files()

    stocks = load_stocks()

    mapping = load_mapping()

    progress = load_progress()

    log.info("=" * 55)

    log.info(
        "%s",
        APP_NAME
    )

    log.info(
        "Stocks loaded: %d",
        len(stocks)
    )

    log.info(
        "Workers: %d",
        WORKERS
    )

    log.info("=" * 55)

    if not stocks:

        log.error("No stocks found in stocks.txt")

        return

    failures = []

    success_count = 0

    # Process all requested stocks.
    with ThreadPoolExecutor(
        max_workers=WORKERS
    ) as executor:

        futures = {

            executor.submit(
                download_stock,
                ticker,
                mapping
            ): ticker

            for ticker in stocks

        }

        for future in as_completed(futures):

            ticker = futures[future]

            try:

                result = future.result()

            except Exception as exc:

                result = {
                    "ticker": ticker,
                    "status": "failed",
                    "rows": [],
                    "error": str(exc)
                }

            if result["status"] == "success":

                save_candles(
                    result["rows"]
                )

                success_count += 1

                progress[ticker] = {

                    "status": "success",

                    "rows": len(result["rows"]),

                    "last_date": max(
                        x["Date"]
                        for x in result["rows"]
                    ),

                    "updated_at": datetime.now().isoformat()

                }

                log.info(
                    "SUCCESS %s | %d candles | Last: %s",
                    ticker,
                    len(result["rows"]),
                    progress[ticker]["last_date"]
                )

            else:

                failures.append({

                    "Ticker": ticker,

                    "Error": result["error"]

                })

                progress[ticker] = {

                    "status": "failed",

                    "error": result["error"],

                    "updated_at": datetime.now().isoformat()

                }

                log.error(
                    "FAILED %s | %s",
                    ticker,
                    result["error"]
                )

            save_progress(progress)

    export_latest()

    pd.DataFrame(
        failures,
        columns=["Ticker", "Error"]
    ).to_csv(
        FAILED_FILE,
        index=False,
        encoding="utf-8-sig"
    )

    log.info("=" * 55)

    log.info(
        "FINISHED | SUCCESS: %d | FAILED: %d",
        success_count,
        len(failures)
    )

    log.info(
        "ALL DATA: %s",
        ALL_FILE
    )

    log.info(
        "LATEST: %s",
        LATEST_FILE
    )

    log.info(
        "FAILED: %s",
        FAILED_FILE
    )

    log.info("=" * 55)


# =====================================================
# 15. START
# =====================================================

if __name__ == "__main__":

    main()
