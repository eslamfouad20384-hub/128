# EGX DAILY CANDLE COLLECTOR — Investing.com primary source
# Standalone Streamlit utility. Selectable daily-candle history window.
# Investing.com has no official public API; its public endpoints may change or block requests.

import io
import json
import re
import time
import random
from email.utils import parsedate_to_datetime
from datetime import timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="EGX Daily Candle Collector", page_icon="📈", layout="wide")
st.title("📈 EGX DAILY CANDLE COLLECTOR")
st.caption("جلب الشموع اليومية التاريخية لأسهم EGX من Investing.com — اختر المدة واحفظ كل الشموع المتاحة.")

DEFAULT_SYMBOLS = """COMI
MFPC
PHDC
ORAS
ACAP
ACTF
AIDC
AIHC
ALRA
AMII
BONY
BQDC
CPME
CRST
DCCC
DGTZ
ECAP
EGBE
FAITA
FCMD
GGRN
GOUR
GPIM
GPPL
GTEX
HALN
ICLE
IEEC
KORA
KRDI
MCRO
MEGM
MLIC
NAPR
NARE
NDRL
PHGC
POCO
QNBE
SAIB
SEIGA
SPHT
TANM
TAQA
TRTO
TWSA
TYCN
UBEE
VALU
VLMR
VLMRA
HDBK
EFIH
AMES
INEG
BTFH
BIOC
CLHO
MBSC
MTIE
EGTS
EGSA
MHOT
EGBE
IFAP
PRDC
MIPH
MPCI
MOIN
ISMQ
AXPH
PHTV
CPCI
NINH
SPIN
ENGC
CNFN
SVCE
KABO
OFH
GSSC
WCDF
MFSC
ACGC
UEFM
KZPC
ADCI
INFI
ASCM
ZEOT
SMFR
ETRS
CIRA
EDFM
MILS
GBCO
SCTS
HRHO
TMGH
FWRY
SWDY
ETEL
AMOC
HELI
EAST
EFID
JUFO
ABUK
EMFD
CCAP
CICH
OCDI
ORHD
MASR
ADIB
SAUD
CIEB
FAIT
AFDI
CANA
EXPA
ARCC
AJWA
MICH
SUGR
POUL
DOMT
ISMA
UEGC
FERC
MAAL
GGCC
EFIC
RTVC
RUBX
PRMH
UNIP
ICLE
EASB
APSW
MOED
KWIN
RMDA
OIH
SDTI
GTWL
CFGH
NAHO
ACAMD
CEFM
ASPI
SCFM
CERA
DEIN
MBEG
SIPC
NHPS
ROTO
RAKT
EEII
CCRS
AREH
EPCO
GRCA
GIHD
ELWA
MMAT
NEDA
EPPK
GMCI
ADPC
OBRI
RREI
RKAZ
SEIG
SNFC
WKOL
LUTS
AIFI
AMIA
DTPP
EALR
EBSC
EGREF
EHDR
ELNA
EOSB
FIRE
FNAR
ICID
IDRE
LCSW
MOSC
OLFI
SKPC
AMER
TALM
ALUM
ORWE
SPMD
ZMID
MENA
DAPH
RAYA
EGAL
MPRC
AFMC
NCCW
SCEM
ARAB
GDWA
ELEC
IRON
ATQA
EGCH
ALCN
MPCO
ELSH
MEPA
ODIN
EGAS
RACC
PRCL
BINV
MCQE
MOIL
NIPH
ISPH
DSCW
AALR
UNIT
PHAR
CAED
CSAG
ICFC
ELKA
ATLC
COSG
AMPI
COPR
OCPH"""

ALIASES = {"GLAXO": "BIOC", "BIOC": "BIOC"}
BASE = "https://www.investing.com"
API_BASE = "https://api.investing.com/api/financialdata/historical/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "domain-id": "www",
    "Referer": BASE + "/",
    "X-Requested-With": "XMLHttpRequest",
}

TRANSIENT_STATUS = {429, 500, 502, 503, 504}


def request_with_retry(method: str, url: str, *, max_attempts: int = 5, **kwargs):
    """Retry temporary network/rate-limit failures with exponential backoff."""
    timeout = kwargs.pop("timeout", 35)
    session = kwargs.pop("session", None)
    requester = session if session is not None else requests
    last_error = None
    for attempt in range(max_attempts):
        try:
            response = requester.request(method, url, timeout=timeout, **kwargs)
            if response.status_code not in TRANSIENT_STATUS:
                return response
            retry_after = response.headers.get("Retry-After")
            wait = None
            if retry_after:
                try:
                    wait = max(0.0, min(float(retry_after), 90.0))
                except ValueError:
                    try:
                        retry_dt = parsedate_to_datetime(retry_after)
                        if retry_dt.tzinfo is None:
                            retry_dt = retry_dt.replace(tzinfo=timezone.utc)
                        wait = max(0.0, min((retry_dt - pd.Timestamp.now(tz="UTC").to_pydatetime()).total_seconds(), 90.0))
                    except Exception:
                        wait = None
            if attempt == max_attempts - 1:
                response.raise_for_status()
            delay = wait if wait is not None else min(4 * (2 ** attempt), 45) + random.uniform(0.2, 1.2)
            time.sleep(delay)
            continue
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = exc
            if attempt == max_attempts - 1:
                raise RuntimeError(f"مشكلة اتصال بعد {max_attempts} محاولات: {exc}") from exc
            time.sleep(min(3 * (2 ** attempt), 30) + random.uniform(0.2, 1.0))
    if last_error:
        raise last_error
    raise RuntimeError("فشل الطلب بعد تكرار المحاولات.")


def normalize_symbol(value: str) -> str:
    s = str(value).strip().upper()
    for suffix in (".EGX", ".CA", ".EG"):
        if s.endswith(suffix):
            s = s[:-len(suffix)]
            break
    s = "".join(ch for ch in s if ch.isalnum() or ch in "_-")
    return ALIASES.get(s, s)


def read_symbols(uploaded, pasted: str) -> List[str]:
    vals: List[str] = []
    if uploaded is not None:
        try:
            uploaded.seek(0)
            if uploaded.name.lower().endswith(".csv"):
                df = pd.read_csv(uploaded)
                if df.empty or len(df.columns) == 0:
                    raise ValueError("ملف CSV فارغ.")
                col = next((c for c in df.columns if str(c).strip().lower() in ["symbol", "ticker", "code", "الرمز"]), df.columns[0])
                vals.extend(df[col].dropna().astype(str).tolist())
            else:
                vals.extend(uploaded.getvalue().decode("utf-8-sig").replace(",", "\n").replace(";", "\n").splitlines())
        except Exception as exc:
            st.error(f"تعذر قراءة ملف الأسهم: {exc}")
    vals.extend((pasted or "").replace(",", "\n").replace(";", "\n").splitlines())
    out, seen = [], set()
    for raw in vals:
        sym = normalize_symbol(raw)
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
    return out


def _walk_for_instrument_id(obj: Any, symbol: str) -> Optional[str]:
    if isinstance(obj, dict):
        sym = str(obj.get("symbol") or obj.get("ticker") or obj.get("pair_symbol") or "").upper()
        if sym in {symbol, symbol + ".CA", symbol + ".EG"}:
            for key in ("pairId", "pair_id", "instrument_id", "instrumentId", "id"):
                val = obj.get(key)
                if val is not None and str(val).isdigit():
                    return str(val)
        for value in obj.values():
            found = _walk_for_instrument_id(value, symbol)
            if found:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = _walk_for_instrument_id(value, symbol)
            if found:
                return found
    return None


@st.cache_data(ttl=86400, show_spinner=False)
def resolve_investing_id(symbol: str) -> str:
    session = requests.Session()
    headers = dict(HEADERS)
    headers.update({"Origin": BASE, "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
    try:
        request_with_retry("GET", BASE + "/", headers=HEADERS, timeout=20, max_attempts=3, session=session)
    except requests.RequestException:
        pass
    response = request_with_retry("POST", BASE + "/search/service/searchTopBar", data={"search_text": symbol}, headers=headers, timeout=25, max_attempts=4, session=session)
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("استجابة بحث Investing.com ليست JSON؛ قد يكون هناك حظر أو تغيير بالخدمة.") from exc
    quotes = payload.get("quotes", []) if isinstance(payload, dict) else []
    exact = []
    for item in quotes:
        if not isinstance(item, dict):
            continue
        item_symbol = str(item.get("symbol") or "").strip().upper()
        if item_symbol not in {symbol.upper(), symbol.upper() + ".CA", symbol.upper() + ".EG"}:
            continue
        exchange = " ".join(str(item.get(k) or "") for k in ("exchange", "flag", "type", "url", "description")).lower()
        if not any(token in exchange for token in ("egypt", "cairo", "egx", "egyptian")):
            continue
        pair_id = item.get("pairId") or item.get("pair_id") or item.get("instrument_id")
        if pair_id is not None and str(pair_id).strip().isdigit():
            exact.append(str(pair_id).strip())
    exact = list(dict.fromkeys(exact))
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise RuntimeError(f"نتائج البحث أعادت أكثر من رقم أداة مطابق للسهم {symbol}؛ يلزم حسم يدوي.")
    for url in (f"{BASE}/search/?q={quote(symbol)}", f"{BASE}/search/?q={quote(symbol + ' Egypt')}"):
        page = request_with_retry("GET", url, headers=HEADERS, timeout=25, max_attempts=4, session=session)
        page.raise_for_status()
        scripts = re.findall(r'<script[^>]+id=[\"\']__NEXT_DATA__[\"\'][^>]*>(.*?)</script>', page.text, re.S | re.I)
        for raw in scripts:
            try:
                found = _walk_for_instrument_id(json.loads(raw), symbol)
                if found:
                    return found
            except (ValueError, TypeError):
                continue
    raise RuntimeError(f"تعذر تحديد Investing instrument ID للرمز {symbol} بتطابق مصري مؤكد؛ لم يتم تخمين الرقم.")


def to_number(value: Any) -> Optional[float]:
    if value is None or value == "" or (isinstance(value, str) and value.strip() in {"-", "—", "N/A", "NA"}):
        return None
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    s = str(value).strip().replace(",", "").replace(" ", "")
    mult = 1.0
    if s[-1:].upper() == "K": mult, s = 1_000.0, s[:-1]
    elif s[-1:].upper() == "M": mult, s = 1_000_000.0, s[:-1]
    elif s[-1:].upper() == "B": mult, s = 1_000_000_000.0, s[:-1]
    try:
        return float(s) * mult
    except (TypeError, ValueError):
        return None


def parse_investing_date(raw_date: Any):
    if isinstance(raw_date, (int, float)) or str(raw_date).strip().isdigit():
        n = int(float(raw_date))
        dt = pd.to_datetime(n, unit="ms" if n > 10**11 else "s", utc=True, errors="coerce")
        if pd.isna(dt): return None
        return dt.tz_convert("Africa/Cairo").date()
    text_date = str(raw_date).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text_date):
        try: return date.fromisoformat(text_date)
        except ValueError: return None
    dt = pd.to_datetime(text_date, errors="coerce", dayfirst=False)
    if pd.isna(dt): return None
    if getattr(dt, "tzinfo", None) is not None: dt = dt.tz_convert("Africa/Cairo")
    return dt.date()


def normalize_investing_row(row: Dict[str, Any], symbol: str) -> Optional[Dict[str, Any]]:
    aliases = {
        "date": ["rowDate", "rowDateTimestamp", "date", "datetime", "timestamp"],
        "open": ["last_open", "open", "o"], "high": ["last_max", "high", "h"],
        "low": ["last_min", "low", "l"], "close": ["last_close", "close", "price", "last", "c"],
        "volume": ["volume", "vol", "v"],
    }
    lower = {str(k).lower(): v for k, v in row.items()}
    out: Dict[str, Any] = {"symbol": symbol}
    for dest, keys in aliases.items():
        val = next((lower[k.lower()] for k in keys if k.lower() in lower and lower[k.lower()] is not None), None)
        if val is None: return None
        out[dest] = val
    try:
        parsed_date = parse_investing_date(out["date"])
        if parsed_date is None: return None
        out["date"] = parsed_date.isoformat()
        for col in ("open", "high", "low", "close", "volume"):
            out[col] = to_number(out[col])
            if out[col] is None: return None
        if min(out[k] for k in ("open", "high", "low", "close")) <= 0 or out["volume"] < 0: return None
        if out["high"] < max(out["open"], out["close"], out["low"]): return None
        if out["low"] > min(out["open"], out["close"], out["high"]): return None
        return out
    except Exception:
        return None


def fetch_investing(symbol: str, instrument_id: Optional[str], start_date: date, end_date: date, timeout: int = 35) -> Dict[str, Any]:
    iid = str(instrument_id or resolve_investing_id(symbol))
    url = API_BASE + quote(iid, safe="")
    params = {"start-date": start_date.isoformat(), "end-date": end_date.isoformat(), "time-frame": "Daily", "add-missing-rows": "false"}
    response = request_with_retry("GET", url, headers=HEADERS, params=params, timeout=timeout, max_attempts=5)
    if response.status_code in (401, 403, 429):
        raise RuntimeError(f"Investing.com رفض الطلب ({response.status_code}) — حظر مؤقت أو تغيير بالواجهة.")
    response.raise_for_status()
    try: payload = response.json()
    except ValueError as exc: raise RuntimeError("استجابة بيانات Investing.com ليست JSON صالحاً.") from exc
    rows = payload.get("data", payload) if isinstance(payload, dict) else payload
    if isinstance(rows, dict): rows = rows.get("data", rows.get("historical", []))
    if not isinstance(rows, list): raise RuntimeError("استجابة Investing.com غير متوقعة.")
    parsed = [normalize_investing_row(x, symbol) for x in rows if isinstance(x, dict)]
    parsed = [x for x in parsed if x and start_date.isoformat() <= x["date"] <= end_date.isoformat()]
    parsed.sort(key=lambda x: x["date"])
    if not parsed: raise RuntimeError("المصدر لم يرجع شموع يومية مكتملة داخل الفترة المختارة.")
    # Remove duplicate dates safely; never manufacture missing sessions.
    dedup = {x["date"]: x for x in parsed}
    bars = [dedup[k] for k in sorted(dedup)]
    return {"bars": bars, "instrument_id": iid}


def read_id_map(uploaded) -> Dict[str, str]:
    if uploaded is None: return {}
    try:
        uploaded.seek(0); df = pd.read_csv(uploaded)
        lower = {str(c).strip().lower(): c for c in df.columns}
        sc = next((lower[x] for x in ("symbol", "ticker", "code") if x in lower), None)
        ic = next((lower[x] for x in ("instrument_id", "pair_id", "id") if x in lower), None)
        if not sc or not ic: return {}
        result = {}
        for _, row in df.iterrows():
            if pd.notna(row[sc]) and pd.notna(row[ic]):
                sym, iid = normalize_symbol(row[sc]), str(row[ic]).strip()
                if sym and iid.isdigit(): result[sym] = iid
        return result
    except Exception: return {}


with st.sidebar:
    st.header("إعدادات الجمع")
    period_label = st.selectbox("مدة الشموع اليومية", ["شهر", "3 شهور", "6 شهور", "سنة", "سنتين", "3 سنين", "5 سنين", "تحديد فترة يدوياً"], index=3)
    expected_date = st.date_input("حتى تاريخ", value=date.today())
    period_days = {"شهر": 30, "3 شهور": 90, "6 شهور": 183, "سنة": 365, "سنتين": 730, "3 سنين": 1095, "5 سنين": 1825}
    if period_label == "تحديد فترة يدوياً":
        default_start = expected_date - timedelta(days=365)
        custom_dates = st.date_input("من / إلى", value=(default_start, expected_date))
        if isinstance(custom_dates, (tuple, list)) and len(custom_dates) == 2:
            start_date, end_date = custom_dates
        else:
            start_date, end_date = default_start, expected_date
    else:
        end_date = expected_date
        start_date = expected_date - timedelta(days=period_days[period_label])
    if start_date > end_date:
        st.error("تاريخ البداية لازم يكون قبل تاريخ النهاية.")
    st.caption(f"الفترة الفعلية: {start_date} إلى {end_date}")
    batch_size = st.slider("عدد الأسهم في كل دفعة", 2, 12, 6, 2)
    workers = st.slider("عدد الاتصالات المتوازية", 1, 3, 2, 1)
    st.caption("الإعداد الافتراضي اتصالان فقط مع إعادة المحاولة تلقائياً. لو ظهر 429 متكرر، اختار اتصالاً واحداً وانتظر قبل إعادة المحاولة.")
    st.caption("Investing.com لا يوفّر API عاماً رسمياً؛ التغطية والحد الأقصى للتاريخ يعتمدان على المصدر.")

tab1, tab2, tab3 = st.tabs(["جمع الشموع التاريخية", "خريطة أرقام الأدوات", "عن البرنامج"])
with tab1:
    st.subheader("قائمة الأسهم")
    uploaded_symbols = st.file_uploader("ارفع TXT أو CSV لقائمة الرموز (اختياري)", type=["txt", "csv"], key="symbols")
    pasted = st.text_area("قائمة الرموز", value=DEFAULT_SYMBOLS, height=260)
    symbols = read_symbols(uploaded_symbols, pasted)
    st.write(f"عدد الرموز: **{len(symbols)}** | عدد الرموز الفريدة: **{len(set(symbols))}**")
    st.caption("GLAXO يتحول تلقائياً إلى BIOC على Investing.com. يمكن إدخال الرموز مع أو بدون .CA.")
    id_file = st.file_uploader("خريطة Investing IDs اختيارية (CSV: symbol,instrument_id)", type=["csv"], key="idmap")
    uploaded_id_map = read_id_map(id_file)

    signature = (tuple(symbols), start_date.isoformat(), end_date.isoformat())
    if st.session_state.get("collector_signature") != signature:
        st.session_state["collector_signature"] = signature
        st.session_state["collector_queue"] = list(symbols)
        st.session_state["collector_cursor"] = 0
        st.session_state["collector_results"] = {}
        st.session_state["collector_errors"] = {}
        st.session_state["collector_id_map_dict"] = dict(uploaded_id_map)
    st.session_state.setdefault("collector_id_map_dict", {}).update(uploaded_id_map)
    st.session_state.setdefault("collector_queue", list(symbols))
    st.session_state.setdefault("collector_cursor", 0)
    st.session_state.setdefault("collector_results", {})
    st.session_state.setdefault("collector_errors", {})

    queue = st.session_state["collector_queue"]
    cursor = int(st.session_state["collector_cursor"])
    results_map = st.session_state["collector_results"]
    errors_map = st.session_state["collector_errors"]
    total = len(queue)
    if total: st.progress(min(cursor / total, 1.0), text=f"تقدم الأسهم: {cursor} من {total}")
    total_bars = sum(len(v.get("bars", [])) for v in results_map.values())
    c1, c2, c3 = st.columns(3)
    c1.metric("أسهم نجح تحميلها", len(results_map))
    c2.metric("إجمالي الشموع اليومية", total_bars)
    c3.metric("أسهم فشل تحميلها", len(errors_map))
    col_a, col_b = st.columns(2)
    with col_a:
        start_all = st.button("🚀 بدء تحميل كل الشموع للفترة المختارة", type="primary", disabled=(cursor >= total or not symbols or start_date > end_date), use_container_width=True)
    with col_b:
        retry_failed = st.button("إعادة محاولة الأسهم الفاشلة", disabled=not bool(errors_map), use_container_width=True)
    if retry_failed:
        st.session_state["collector_queue"] = list(errors_map.keys())
        st.session_state["collector_cursor"] = 0
        st.session_state["collector_errors"] = {}
        st.rerun()

    def collect_one(sym: str, known_iid: Optional[str], d1: date, d2: date):
        response = fetch_investing(sym, known_iid, d1, d2)
        bars = response["bars"]
        for bar in bars:
            bar["source"] = "Investing.com"
            bar["instrument_id"] = response["instrument_id"]
        return sym, response["instrument_id"], bars

    if start_all:
        initial_cursor = int(st.session_state["collector_cursor"])
        progress = st.progress(min(initial_cursor / max(len(queue), 1), 1.0), text="بدء التحميل")
        status = st.empty()
        while st.session_state["collector_cursor"] < len(st.session_state["collector_queue"]):
            current_cursor = int(st.session_state["collector_cursor"])
            current_queue = st.session_state["collector_queue"]
            batch = current_queue[current_cursor:current_cursor + batch_size]
            if not batch: break
            id_snapshot = dict(st.session_state["collector_id_map_dict"])
            status.info(f"جاري تحميل الأسهم {current_cursor + 1} إلى {current_cursor + len(batch)} من {len(current_queue)}")
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(collect_one, sym, id_snapshot.get(sym), start_date, end_date): sym for sym in batch}
                for future in as_completed(futures):
                    sym = futures[future]
                    try:
                        done_symbol, iid, bars = future.result()
                        st.session_state["collector_id_map_dict"][done_symbol] = iid
                        st.session_state["collector_results"][done_symbol] = {"bars": bars, "instrument_id": iid}
                        st.session_state["collector_errors"].pop(done_symbol, None)
                    except Exception as exc:
                        st.session_state["collector_errors"][sym] = str(exc)
                    completed = current_cursor + 1 + sum(1 for f in futures if f.done()) - 1
                    progress.progress(min((current_cursor + sum(1 for f in futures if f.done())) / max(len(current_queue), 1), 1.0), text=f"تم فحص {current_cursor + sum(1 for f in futures if f.done())} من {len(current_queue)} سهم")
                    status.info(f"اكتمل تحميل: {sym}")
            st.session_state["collector_cursor"] = current_cursor + len(batch)
            # Short cooldown between batches reduces request bursts and temporary throttling.
            if st.session_state["collector_cursor"] < len(st.session_state["collector_queue"]):
                time.sleep(2.0)
        progress.progress(1.0, text="انتهى التحميل")
        status.success("انتهى تحميل الدفعات.")

    cursor = int(st.session_state["collector_cursor"])
    total = len(st.session_state["collector_queue"])
    if cursor >= total and total: st.success("اكتمل المرور على قائمة الأسهم. تقدر تعيد محاولة الأسهم الفاشلة.")

    result_rows = []
    for sym, item in st.session_state["collector_results"].items():
        result_rows.extend(item.get("bars", []))
    error_rows = [{"symbol": k, "error": v} for k, v in st.session_state["collector_errors"].items()]
    df = pd.DataFrame(result_rows)
    errs = pd.DataFrame(error_rows)
    if not df.empty:
        df = df.drop_duplicates(subset=["symbol", "date"]).sort_values(["symbol", "date"]).reset_index(drop=True)
        coverage = df.groupby("symbol").agg(candles=("date", "count"), first_date=("date", "min"), last_date=("date", "max")).reset_index()
        m1, m2, m3 = st.columns(3)
        m1.metric("إجمالي الشموع", f"{len(df):,}")
        m2.metric("أسهم لها بيانات", df["symbol"].nunique())
        m3.metric("أخطاء", len(errs))
        st.subheader("ملخص التغطية لكل سهم")
        st.dataframe(coverage, use_container_width=True, hide_index=True)
        with st.expander("عرض كل الشموع اليومية"):
            st.dataframe(df, use_container_width=True, hide_index=True)
        st.download_button("تحميل كل الشموع CSV", df.to_csv(index=False).encode("utf-8-sig"), f"egx_investing_daily_{start_date}_{end_date}.csv", "text/csv")
        st.download_button("تحميل كل الشموع JSON", df.to_json(orient="records", force_ascii=False, indent=2).encode("utf-8"), f"egx_investing_daily_{start_date}_{end_date}.json", "application/json")
        xbuf = io.BytesIO()
        with pd.ExcelWriter(xbuf, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Daily Candles")
            coverage.to_excel(writer, index=False, sheet_name="Coverage")
            if not errs.empty: errs.to_excel(writer, index=False, sheet_name="Errors")
            ids = pd.DataFrame([{"symbol": k, "instrument_id": v} for k, v in st.session_state["collector_id_map_dict"].items()])
            ids.to_excel(writer, index=False, sheet_name="Investing IDs")
        st.download_button("تحميل Excel شامل", xbuf.getvalue(), f"egx_investing_daily_{start_date}_{end_date}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if not errs.empty:
        st.error(f"فشل تحميل {len(errs)} سهم")
        st.dataframe(errs, use_container_width=True, hide_index=True)
        st.download_button("تحميل تقرير الأخطاء", errs.to_csv(index=False).encode("utf-8-sig"), "egx_investing_errors.csv", "text/csv")

with tab2:
    st.subheader("خريطة أرقام الأدوات على Investing.com")
    known = [{"symbol": k, "instrument_id": v} for k, v in st.session_state.get("collector_id_map_dict", {}).items()]
    if known:
        id_df = pd.DataFrame(known).drop_duplicates(subset=["symbol"])
        st.dataframe(id_df, use_container_width=True, hide_index=True)
        st.download_button("تحميل خريطة IDs CSV", id_df.to_csv(index=False).encode("utf-8-sig"), "investing_instrument_ids.csv", "text/csv")
    else: st.info("بعد أول تشغيل ناجح هتظهر هنا أرقام الأدوات التي تم التعرف عليها.")
with tab3:
    st.markdown("""
**وظيفة البرنامج**
- اختيار مدة الشموع اليومية: شهر، 3 أو 6 شهور، سنة، سنتين، 3 أو 5 سنين، أو فترة يدوية.
- تحميل جميع الشموع اليومية داخل الفترة، وليس آخر شمعة فقط.
- تصدير CSV وExcel وJSON، مع ملخص عدد الشموع وأول وآخر تاريخ لكل سهم.
- التحقق من OHLCV وإزالة تكرار التاريخ دون اختلاق بيانات.
- دعم إعادة محاولة الأسهم الفاشلة وخريطة instrument_id يدوية.
- إعادة محاولة تلقائية للأخطاء المؤقتة والمهل الزمنية مع انتظار تصاعدي، وتقليل الضغط على الموقع.
- GLAXO يتحول إلى BIOC.

**تنبيه:** لا يوجد API عام رسمي معلن من Investing.com. نجاح فترة طويلة يعتمد على توفر تاريخ السهم واستجابة الموقع، وقد يفرض الموقع حظراً مؤقتاً. لا تعتبر عدم وجود شموع دليلاً وحده على عدم قيد السهم.
""")
st.divider()
st.caption("EGX DAILY CANDLE COLLECTOR — Investing.com / Historical Daily Candles")
