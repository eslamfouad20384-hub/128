# EGX DAILY CANDLE COLLECTOR — Investing.com primary source
# Standalone Streamlit utility. No DataCedar dependency/API key required.
# Investing.com does not publish an official public API; this utility uses its
# public historical-data endpoint and page metadata. Availability can change.

import io
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="EGX Daily Candle Collector", page_icon="📈", layout="wide")
st.title("📈 EGX DAILY CANDLE COLLECTOR")
st.caption("جلب شموع الإغلاق اليومية لأسهم EGX من Investing.com — مع التحقق من التاريخ وعدم اختلاق البيانات.")

# Exactly 201 unique symbols from the user's saved EGX universe file.
DEFAULT_SYMBOLS = """COMI
MFPC
PHDC
ORAS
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
SAIB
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
FAITA
MAAL
GGCC
NDRL
EFIC
RTVC
RUBX
PRMH
UNIP
ICLE
MEGM
EASB
APSW
MOED
KWIN
RMDA
OIH
SPHT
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
GPPL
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
TRTO
CAED
CSAG
ICFC
ELKA
ATLC
COSG
AMPI
COPR
OCPH"""

ALIASES = {"GLAXO": "BIOC"}
BASE = "https://www.investing.com"
API_BASE = "https://api.investing.com/api/financialdata/historical/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "domain-id": "www",
    "Referer": BASE + "/",
    "X-Requested-With": "XMLHttpRequest",
}
REQUIRED = ["date", "open", "high", "low", "close", "volume"]


def normalize_symbol(value: str) -> str:
    s = str(value).strip().upper()
    for suffix in [".EGX", ".CA", ".EG"]:
        if s.endswith(suffix):
            s = s[:-len(suffix)]
    s = "".join(ch for ch in s if ch.isalnum() or ch in "_-")
    return ALIASES.get(s, s)


def read_symbols(uploaded, pasted: str) -> List[str]:
    vals: List[str] = []
    if uploaded is not None:
        try:
            uploaded.seek(0)
            if uploaded.name.lower().endswith(".csv"):
                df = pd.read_csv(uploaded)
                col = next((c for c in df.columns if str(c).strip().lower() in ["symbol", "ticker", "code", "الرمز"]), df.columns[0])
                vals.extend(df[col].dropna().astype(str).tolist())
            else:
                vals.extend(uploaded.getvalue().decode("utf-8-sig").replace(",", "\n").splitlines())
        except Exception as exc:
            st.error(f"تعذر قراءة ملف الأسهم: {exc}")
    vals.extend(pasted.replace(",", "\n").replace(";", "\n").splitlines())
    out, seen = [], set()
    for raw in vals:
        sym = normalize_symbol(raw)
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
    return out


def _walk_for_instrument_id(obj: Any, symbol: str) -> Optional[str]:
    """Find an instrument ID only in an object explicitly matching the requested ticker."""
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
    """Resolve an exact Investing.com quote through its searchTopBar service.

    The old implementation relied only on __NEXT_DATA__ in the HTML search
    page. Investing.com frequently renders that page without the expected
    embedded JSON, causing every ticker to fail. The searchTopBar POST is the
    service used by the site's own search UI and returns quote pairId values.
    We accept only an exact ticker match with Egypt/EGX context; no ID guessing.
    """
    session = requests.Session()
    headers = dict(HEADERS)
    headers.update({
        "Origin": BASE,
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/plain, */*",
    })

    # Establish cookies first; some Investing endpoints reject a cold POST.
    try:
        session.get(BASE + "/", headers=HEADERS, timeout=20)
    except requests.RequestException:
        pass

    searches = [symbol]
    # GLAXO is normalized to BIOC before reaching this function.
    for query in searches:
        response = session.post(
            BASE + "/search/service/searchTopBar",
            data={"search_text": query},
            headers=headers,
            timeout=25,
        )
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("استجابة بحث Investing.com ليست JSON؛ قد يكون هناك حظر أو تغيير في الخدمة.") from exc

        quotes = payload.get("quotes", []) if isinstance(payload, dict) else []
        exact = []
        for item in quotes:
            if not isinstance(item, dict):
                continue
            item_symbol = str(item.get("symbol") or "").strip().upper()
            if item_symbol not in {symbol.upper(), symbol.upper() + ".CA", symbol.upper() + ".EG"}:
                continue
            exchange = " ".join(str(item.get(k) or "") for k in ("exchange", "flag", "type", "url", "description")).lower()
            # Require a clear Egypt / EGX clue so a same-ticker foreign listing
            # can never silently be selected.
            if not any(token in exchange for token in ("egypt", "cairo", "egx", "egyptian")):
                continue
            pair_id = item.get("pairId") or item.get("pair_id") or item.get("instrument_id")
            if pair_id is not None and str(pair_id).strip().isdigit():
                exact.append(str(pair_id).strip())
        exact = list(dict.fromkeys(exact))
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            raise RuntimeError(f"نتائج Investing.com أعادت أكثر من رقم مطابق للسهم {symbol} في مصر؛ يلزم حسم يدوي من خريطة IDs.")

    # Last-resort page metadata parser, still requiring an exact symbol match.
    for url in (f"{BASE}/search/?q={quote(symbol)}", f"{BASE}/search/?q={quote(symbol + ' Egypt')}"):
        response = session.get(url, headers=HEADERS, timeout=25)
        response.raise_for_status()
        html = response.text
        scripts = re.findall(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html, re.S | re.I)
        for raw in scripts:
            try:
                found = _walk_for_instrument_id(json.loads(raw), symbol)
                if found:
                    return found
            except (ValueError, TypeError):
                continue
    raise RuntimeError(f"تعذر تحديد Investing instrument ID للرمز {symbol}. البحث لم يرجع تطابقاً مصرياً مؤكداً؛ لم يتم تخمين رقم الأداة.")


def to_number(value: Any) -> Optional[float]:
    if value is None or value == "" or value == "-":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(",", "").replace(" ", "")
    mult = 1.0
    if s[-1:].upper() == "K":
        mult, s = 1_000.0, s[:-1]
    elif s[-1:].upper() == "M":
        mult, s = 1_000_000.0, s[:-1]
    elif s[-1:].upper() == "B":
        mult, s = 1_000_000_000.0, s[:-1]
    try:
        return float(s) * mult
    except Exception:
        return None


def normalize_investing_row(row: Dict[str, Any], symbol: str) -> Optional[Dict[str, Any]]:
    aliases = {
        "date": ["rowDate", "rowDateTimestamp", "date", "datetime", "timestamp"],
        "open": ["last_open", "open", "o"],
        "high": ["last_max", "high", "h"],
        "low": ["last_min", "low", "l"],
        "close": ["last_close", "close", "price", "last", "c"],
        "volume": ["volume", "vol", "v"],
    }
    lower = {str(k).lower(): v for k, v in row.items()}
    out: Dict[str, Any] = {"symbol": symbol}
    for dest, keys in aliases.items():
        val = next((lower[k.lower()] for k in keys if k.lower() in lower and lower[k.lower()] is not None), None)
        if val is None:
            return None
        out[dest] = val
    try:
        raw_date = out["date"]
        if isinstance(raw_date, (int, float)) or str(raw_date).strip().isdigit():
            n = int(float(raw_date))
            unit = "ms" if n > 10**11 else "s"
            dt = pd.to_datetime(n, unit=unit, utc=True, errors="coerce")
        else:
            dt = pd.to_datetime(raw_date, utc=True, errors="coerce", dayfirst=False)
        if pd.isna(dt):
            return None
        out["date"] = dt.date().isoformat()
        for col in ["open", "high", "low", "close", "volume"]:
            out[col] = to_number(out[col])
            if out[col] is None:
                return None
        if min(out[k] for k in ["open", "high", "low", "close"]) <= 0 or out["volume"] < 0:
            return None
        if out["high"] < max(out["open"], out["close"], out["low"]):
            return None
        if out["low"] > min(out["open"], out["close"], out["high"]):
            return None
        return out
    except Exception:
        return None


def fetch_investing(symbol: str, instrument_id: Optional[str] = None, timeout: int = 30) -> Dict[str, Any]:
    iid = str(instrument_id or resolve_investing_id(symbol))
    end = date.today()
    start = end - timedelta(days=18)
    url = API_BASE + quote(iid, safe="")
    params = {
        "start-date": start.isoformat(),
        "end-date": end.isoformat(),
        "time-frame": "Daily",
        "add-missing-rows": "false",
    }
    response = requests.get(url, headers=HEADERS, params=params, timeout=timeout)
    if response.status_code in (401, 403, 429):
        raise RuntimeError(f"Investing.com رفض الطلب ({response.status_code}) — قد يكون حظر مؤقت أو تغيير في واجهة المصدر.")
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("data", payload) if isinstance(payload, dict) else payload
    if isinstance(rows, dict):
        rows = rows.get("data", rows.get("historical", []))
    if not isinstance(rows, list):
        raise RuntimeError("استجابة Investing.com غير متوقعة.")
    parsed = [normalize_investing_row(x, symbol) for x in rows if isinstance(x, dict)]
    parsed = [x for x in parsed if x]
    if not parsed:
        raise RuntimeError("المصدر لم يرجع شموع OHLCV مكتملة؛ لم يتم إنشاء بيانات بديلة.")
    return {"bars": parsed, "instrument_id": iid, "raw": payload}


def read_id_map(uploaded) -> Dict[str, str]:
    if uploaded is None:
        return {}
    try:
        df = pd.read_csv(uploaded)
        lower = {str(c).strip().lower(): c for c in df.columns}
        sc = next((lower[x] for x in ["symbol", "ticker", "code"] if x in lower), None)
        ic = next((lower[x] for x in ["instrument_id", "pair_id", "id"] if x in lower), None)
        if not sc or not ic:
            return {}
        return {normalize_symbol(r[sc]): str(r[ic]).strip() for _, r in df.iterrows() if pd.notna(r[sc]) and pd.notna(r[ic])}
    except Exception:
        return {}


with st.sidebar:
    st.header("إعدادات الجمع")
    expected_date = st.date_input("تاريخ الجلسة المطلوب", value=date.today())
    batch_size = st.slider("عدد الأسهم في كل دفعة", 5, 30, 20, 5)
    workers = st.slider("عدد الاتصالات المتوازية", 1, 6, 4, 1)
    st.caption("التحميل المتوازي يسرّع الدفعة. ابدأ بـ4 اتصالات؛ لو ظهر حظر أو 429 قلّلها إلى 2.")
    st.caption("Investing.com لا يوفّر API عاماً رسمياً؛ الاتصال يعتمد على واجهة البيانات العامة وقد تتغير أو ترفض بعض الطلبات.")
    st.caption("لا يحتاج البرنامج مفتاح DataCedar أو API Key.")

tab1, tab2, tab3 = st.tabs(["جمع شموع Investing.com", "خريطة أرقام الأدوات", "عن البرنامج"])

with tab1:
    st.subheader("قائمة الأسهم — 201 رمز")
    uploaded_symbols = st.file_uploader("ارفع TXT أو CSV لقائمة الرموز (اختياري)", type=["txt", "csv"], key="symbols")
    pasted = st.text_area("قائمة الرموز", value=DEFAULT_SYMBOLS, height=260)
    symbols = read_symbols(uploaded_symbols, pasted)
    st.write(f"عدد الرموز: **{len(symbols)}** | عدد الرموز الفريدة: **{len(set(symbols))}**")
    st.caption("GLAXO يتم تحويله تلقائياً إلى BIOC على Investing.com.")
    id_file = st.file_uploader("خريطة Investing IDs اختيارية (CSV: symbol,instrument_id)", type=["csv"], key="idmap")
    uploaded_id_map = read_id_map(id_file)

    # Keep the work queue and completed results across Streamlit reruns.
    signature = (tuple(symbols), expected_date.isoformat())
    if st.session_state.get("collector_signature") != signature:
        st.session_state["collector_signature"] = signature
        st.session_state["collector_queue"] = list(symbols)
        st.session_state["collector_cursor"] = 0
        st.session_state["collector_results"] = {}
        st.session_state["collector_errors"] = {}
        st.session_state["collector_id_map_dict"] = dict(uploaded_id_map)

    # Newly uploaded IDs supplement, but never overwrite, IDs already discovered.
    st.session_state.setdefault("collector_id_map_dict", {}).update(uploaded_id_map)
    queue = st.session_state.get("collector_queue", [])
    cursor = int(st.session_state.get("collector_cursor", 0))
    results_map = st.session_state.get("collector_results", {})
    errors_map = st.session_state.get("collector_errors", {})
    total = len(queue)

    if total:
        st.progress(min(cursor / total, 1.0), text=f"التقدم: {cursor} من {total} سهم")
    c1, c2, c3 = st.columns(3)
    c1.metric("تم تحميلها بنجاح", len(results_map))
    c2.metric("فشل التحميل", len(errors_map))
    c3.metric("المتبقي في الدفعة الحالية", max(total - cursor, 0))

    col_a, col_b = st.columns(2)
    with col_a:
        start_all = st.button(
            "🚀 بدء تحميل كل الأسهم تلقائيًا",
            type="primary",
            disabled=(cursor >= total or not symbols),
            use_container_width=True,
        )
    with col_b:
        retry_failed = st.button(
            "إعادة محاولة الأسهم الفاشلة",
            disabled=not bool(errors_map),
            use_container_width=True,
        )

    if retry_failed:
        failed_symbols = list(errors_map.keys())
        st.session_state["collector_queue"] = failed_symbols
        st.session_state["collector_cursor"] = 0
        st.session_state["collector_errors"] = {}
        st.rerun()

    def collect_one(sym: str, known_iid: Optional[str]):
        # Network I/O only: Streamlit session state is accessed on the main thread.
        iid = known_iid
        if not iid:
            iid = resolve_investing_id(sym)
        response = fetch_investing(sym, iid)
        bars = response["bars"]
        newest = max(bars, key=lambda x: x["date"]).copy()
        newest["source"] = "Investing.com"
        newest["instrument_id"] = response["instrument_id"]
        newest["requested_session"] = expected_date.isoformat()
        newest["session_match"] = newest["date"] == expected_date.isoformat()
        newest["status"] = "OK" if newest["session_match"] else "DATE_MISMATCH"
        return sym, str(iid), newest

    if start_all:
        queue_now = list(st.session_state["collector_queue"])
        initial_cursor = int(st.session_state["collector_cursor"])
        progress = st.progress(
            min(initial_cursor / max(len(queue_now), 1), 1.0),
            text=f"بدء التحميل التلقائي: {initial_cursor} من {len(queue_now)}",
        )
        status = st.empty()
        completed_total = initial_cursor

        # Process all remaining batches in this single button press.
        # Commit each result immediately so successful symbols are retained.
        while st.session_state["collector_cursor"] < len(st.session_state["collector_queue"]):
            current_cursor = int(st.session_state["collector_cursor"])
            current_queue = st.session_state["collector_queue"]
            batch = current_queue[current_cursor:current_cursor + batch_size]
            if not batch:
                break

            id_map_snapshot = dict(st.session_state["collector_id_map_dict"])
            status.info(
                f"جاري تحميل الدفعة: {current_cursor + 1} إلى "
                f"{current_cursor + len(batch)} من {len(current_queue)}"
            )

            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    pool.submit(collect_one, sym, id_map_snapshot.get(sym)): sym
                    for sym in batch
                }
                for future in as_completed(futures):
                    sym = futures[future]
                    try:
                        done_symbol, iid, newest = future.result()
                        st.session_state["collector_id_map_dict"][done_symbol] = iid
                        st.session_state["collector_results"][done_symbol] = newest
                        st.session_state["collector_errors"].pop(done_symbol, None)
                    except Exception as exc:
                        st.session_state["collector_errors"][sym] = str(exc)

                    completed_total += 1
                    progress.progress(
                        min(completed_total / max(len(current_queue), 1), 1.0),
                        text=f"تم فحص {completed_total} من {len(current_queue)} سهم",
                    )
                    status.info(
                        f"اكتمل {completed_total - initial_cursor} من "
                        f"{len(current_queue) - initial_cursor} في التشغيل الحالي — آخر سهم: {sym}"
                    )

            st.session_state["collector_cursor"] = current_cursor + len(batch)

        final_success = len(st.session_state["collector_results"])
        final_errors = len(st.session_state["collector_errors"])
        progress.progress(1.0, text="انتهى التحميل التلقائي")
        status.success(
            f"انتهى التحميل. إجمالي الشموع الناجحة المحفوظة: {final_success} — "
            f"الأسهم التي فشل تحميلها: {final_errors}"
        )

    if cursor >= total and total:
        st.success("اكتمل المرور على قائمة الأسهم. لو فيه أسهم فشلت، تقدر تعيد محاولتها لوحدها.")

    # Render all accumulated results after every batch; successful symbols are never re-fetched.
    result_rows = list(st.session_state.get("collector_results", {}).values())
    error_rows = [{"symbol": k, "error": v} for k, v in st.session_state.get("collector_errors", {}).items()]
    df = pd.DataFrame(result_rows)
    errs = pd.DataFrame(error_rows)
    if not df.empty:
        df = df.sort_values("symbol").reset_index(drop=True)
        matches = int(df["session_match"].fillna(False).sum())
        m1, m2, m3 = st.columns(3)
        m1.metric("شموع مطابقة للتاريخ", f"{matches} / {len(df)}")
        m2.metric("إجمالي الشموع المحملة", len(df))
        m3.metric("فشل التحميل", len(errs))
        st.dataframe(df, use_container_width=True, hide_index=True)
        st.download_button("تحميل CSV", df.to_csv(index=False).encode("utf-8-sig"), f"egx_investing_candles_{expected_date}.csv", "text/csv")
        st.download_button("تحميل JSON", df.to_json(orient="records", force_ascii=False, indent=2).encode("utf-8"), f"egx_investing_candles_{expected_date}.json", "application/json")
        xbuf = io.BytesIO()
        with pd.ExcelWriter(xbuf, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Daily Candles")
            if not errs.empty:
                errs.to_excel(writer, index=False, sheet_name="Errors")
            pd.DataFrame([{"symbol": k, "instrument_id": v} for k, v in st.session_state.get("collector_id_map_dict", {}).items()]).to_excel(writer, index=False, sheet_name="Investing IDs")
        st.download_button("تحميل Excel", xbuf.getvalue(), f"egx_investing_candles_{expected_date}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        bad = df[~df["session_match"].fillna(False)]
        if not bad.empty:
            st.warning("بعض الأسهم لم تُرجع شمعة بتاريخ الجلسة المطلوبة. تم عرض أحدث شمعة منشورة مع DATE_MISMATCH، وليس اعتبارها شمعة اليوم.")
    if not errs.empty:
        st.error(f"فشل تحميل {len(errs)} سهم")
        st.dataframe(errs, use_container_width=True, hide_index=True)
        st.download_button("تحميل تقرير الأخطاء", errs.to_csv(index=False).encode("utf-8-sig"), "egx_investing_errors.csv", "text/csv")

with tab2:
    st.subheader("خريطة أرقام الأدوات على Investing.com")
    st.write("أرقام الأدوات instrument_id ليست هي رموز EGX. البرنامج يحاول اكتشاف الرقم تلقائياً من صفحة البحث، ويصدر الأرقام التي نجح في اكتشافها لتسهيل إعادة استخدامها.")
    known = [{"symbol": k, "instrument_id": v} for k, v in st.session_state.get("collector_id_map_dict", {}).items()]
    if known:
        id_df = pd.DataFrame(known).drop_duplicates(subset=["symbol"])
        st.dataframe(id_df, use_container_width=True, hide_index=True)
        st.download_button("تحميل خريطة IDs CSV", id_df.to_csv(index=False).encode("utf-8-sig"), "investing_instrument_ids.csv", "text/csv")
    else:
        st.info("بعد أول تشغيل ناجح، هتظهر هنا أرقام الأدوات اللي اتعرفت تلقائياً.")

with tab3:
    st.markdown("""
    **وظيفة البرنامج**
    - أداة مستقلة لا تعدّل مشروع EGX AI PRO MAX الرئيسي.
    - تستخدم Investing.com كمصدر أساسي للشموع اليومية.
    - قائمة افتراضية ثابتة تضم 201 رمز فريد من قائمتك المحفوظة.
    - جلاكسو GLAXO يتحول إلى BIOC وفق رمز Investing.com.
    - تتحقق من OHLCV وتاريخ الشمعة، وتعرض DATE_MISMATCH عند اختلاف التاريخ.
    - لا تملأ أي قيمة ناقصة ولا تنشئ شمعة غير موجودة.
    - التحميل المتوازي بعدد اتصالات قابل للتعديل (الافتراضي 4) لتقليل وقت الانتظار.
    - التحميل على دفعات قابلة للاستكمال، مع حفظ نتائج الجلسة داخل Streamlit.
    - عدم إعادة تحميل الأسهم الناجحة عند الضغط على "الدفعة التالية".
    - إعادة محاولة الأسهم الفاشلة فقط.
    - تصدير CSV وExcel وJSON وتقرير الأخطاء وخريطة أرقام الأدوات.

    **تنبيه تقني**
    Investing.com لا يعلن عن API عام رسمي؛ الكود يستخدم واجهة البيانات العامة وصفحات البحث. ممكن يحصل تغيير أو حظر مؤقت، وممكن بعض الرموز تحتاج خريطة instrument_id يدوية. لذلك لازم اختبار الاتصال الفعلي قبل الاعتماد التشغيلي الكامل على كل الـ201 سهم.
    """)

st.divider()
st.caption("EGX DAILY CANDLE COLLECTOR — Investing.com / 201 EGX Symbols")
