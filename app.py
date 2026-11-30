# EGX DAILY CANDLE COLLECTOR
# Standalone Streamlit utility: fetches daily OHLCV bars from DataCedar,
# validates the requested session date, and exports CSV/XLSX/JSON.
# EGX0 is supported as a manual CSV import fallback (its download URLs are
# generated dynamically by the website, so this app does not guess them).

import io
import json
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional

import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="EGX Daily Candle Collector", page_icon="📈", layout="wide")

st.title("📈 EGX DAILY CANDLE COLLECTOR")
st.caption("أداة مستقلة لجلب والتحقق من شموع الإغلاق اليومية للبورصة المصرية — لا تتصل بمشروع EGX AI PRO MAX.")

DEFAULT_SYMBOLS = """COMI
CANA
GLAXO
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
PHT"""

REQUIRED = ["date", "open", "high", "low", "close", "volume"]

def normalize_symbol(value: str) -> str:
    s = str(value).strip().upper()
    for suffix in [".EGX", ".CA", ".EG"]:
        if s.endswith(suffix):
            s = s[:-len(suffix)]
    return "".join(ch for ch in s if ch.isalnum() or ch in "_-")

def parse_bar(row: Dict[str, Any], symbol: str) -> Optional[Dict[str, Any]]:
    # Accommodate common API field names without fabricating missing values.
    aliases = {
        "date": ["date", "datetime", "timestamp", "time", "session", "ts_ms"],
        "open": ["open", "o"],
        "high": ["high", "h"],
        "low": ["low", "l"],
        "close": ["close", "c", "adj_close"],
        "volume": ["volume", "vol", "v"],
    }
    lowered = {str(k).lower(): v for k, v in row.items()}
    out = {"symbol": symbol}
    for dest, names in aliases.items():
        val = next((lowered[n] for n in names if n in lowered and lowered[n] is not None), None)
        if val is None:
            return None
        out[dest] = val
    try:
        # DataCedar v3 returns ts_ms (Unix epoch milliseconds).
        raw_date = out["date"]
        if isinstance(raw_date, (int, float)) or str(raw_date).strip().isdigit():
            dt = pd.to_datetime(int(float(raw_date)), unit="ms", errors="coerce", utc=True)
        else:
            dt = pd.to_datetime(raw_date, errors="coerce", utc=True)
        if pd.isna(dt):
            dt = pd.to_datetime(out["date"], errors="coerce")
        out["date"] = dt.date().isoformat()
        for k in ["open", "high", "low", "close", "volume"]:
            out[k] = float(out[k])
        if min(out[k] for k in ["open", "high", "low", "close"]) <= 0 or out["volume"] < 0:
            return None
        if out["high"] < max(out["open"], out["close"], out["low"]):
            return None
        if out["low"] > min(out["open"], out["close"], out["high"]):
            return None
        return out
    except Exception:
        return None

def fetch_datacedar(symbol: str, api_key: str, timeout: int = 25) -> Dict[str, Any]:
    sid = f"egx:{symbol.lower()}"
    url = f"https://api.datacedar.com/v3/stocks/{requests.utils.quote(sid, safe=':')}/bars"
    headers = {"X-API-Key": api_key, "Accept": "application/json"}
    params = {"timeframe": "1d", "adjustment": "raw", "order": "desc", "limit": 5}
    r = requests.get(url, headers=headers, params=params, timeout=timeout)
    if r.status_code == 429:
        raise RuntimeError("تجاوز حد الطلبات المجاني (429). انتظر ثم أعد المحاولة.")
    r.raise_for_status()
    payload = r.json()
    rows = payload.get("data", []) if isinstance(payload, dict) else payload
    if isinstance(rows, dict):
        # Some multi-symbol responses use a map keyed by symbol.
        rows = rows.get(sid, rows.get("bars", []))
    if not isinstance(rows, list):
        raise RuntimeError("شكل استجابة API غير متوقع.")
    parsed = [parse_bar(x, symbol) for x in rows if isinstance(x, dict)]
    parsed = [x for x in parsed if x]
    if not parsed:
        raise RuntimeError("لم يتم إرجاع شموع OHLCV صالحة.")
    return {"bars": parsed, "raw": payload}

def read_symbols(uploaded, pasted: str) -> List[str]:
    vals = []
    if uploaded is not None:
        try:
            if uploaded.name.lower().endswith(".csv"):
                df = pd.read_csv(uploaded)
                col = next((c for c in df.columns if str(c).lower() in ["symbol", "ticker", "code", "الرمز"]), df.columns[0])
                vals += df[col].dropna().astype(str).tolist()
            else:
                vals += uploaded.getvalue().decode("utf-8-sig").replace(",", "\n").splitlines()
        except Exception as e:
            st.error(f"تعذر قراءة ملف الأسهم: {e}")
    vals += pasted.replace(",", "\n").replace(";", "\n").splitlines()
    result = []
    for x in vals:
        s = normalize_symbol(x)
        if s and s not in result:
            result.append(s)
    return result

def get_secret_api_key() -> str:
    # Supports Streamlit Cloud Secrets in either top-level or nested TOML form.
    try:
        value = st.secrets.get("DATACEDAR_API_KEY", "")
        if value:
            return str(value).strip()
        section = st.secrets.get("datacedar", {})
        if hasattr(section, "get"):
            return str(section.get("api_key", "")).strip()
    except Exception:
        pass
    return ""

with st.sidebar:
    st.header("إعدادات الجمع")
    saved_key = get_secret_api_key()
    if saved_key:
        api_key = saved_key
        st.success("تم تحميل مفتاح DataCedar من Secrets")
    else:
        api_key = st.text_input("DataCedar API Key", type="password",
                                help="يمكنك وضعه في Streamlit Secrets باسم DATACEDAR_API_KEY.")
        st.warning("المفتاح غير موجود في Secrets؛ أدخله هنا مؤقتًا أو أضفه في إعدادات التطبيق.")
    expected_date = st.date_input("تاريخ الجلسة المطلوب", value=date.today())
    delay = st.slider("الفاصل بين الطلبات (ثانية)", 1.0, 3.0, 1.1, 0.1)
    st.caption("الخطة المجانية: حد طلبات منخفض؛ لذلك الجمع متدرج لتجنب الحظر.")

tab1, tab2, tab3 = st.tabs(["جمع الشموع من API", "استيراد CSV من EGX0", "عن البرنامج"])

with tab1:
    st.subheader("قائمة الأسهم")
    uploaded_symbols = st.file_uploader("ارفع TXT أو CSV لقائمة الرموز", type=["txt", "csv"], key="symbols")
    pasted = st.text_area("أو الصق الرموز — كل رمز في سطر", value=DEFAULT_SYMBOLS, height=180)
    symbols = read_symbols(uploaded_symbols, pasted)
    st.write(f"عدد الرموز بعد إزالة التكرار: **{len(symbols)}**")
    st.caption("تقدر تحط قائمتك الكاملة بدل القائمة الافتراضية. الرموز تُرسل بصيغة EGX مثل egx:comi.")
    run = st.button("ابدأ جلب شمعة آخر جلسة", type="primary", disabled=not api_key or not symbols)
    if run:
        results, errors = [], []
        progress = st.progress(0)
        status = st.empty()
        for i, sym in enumerate(symbols):
            status.info(f"جاري جلب {sym} ({i+1}/{len(symbols)})")
            try:
                response = fetch_datacedar(sym, api_key)
                bars = response["bars"]
                # API is ordered newest-first; retain only the newest bar for this symbol.
                newest = max(bars, key=lambda x: x["date"])
                newest["source"] = "DataCedar"
                newest["requested_session"] = expected_date.isoformat()
                newest["session_match"] = newest["date"] == expected_date.isoformat()
                newest["status"] = "OK" if newest["session_match"] else "DATE_MISMATCH"
                results.append(newest)
            except Exception as e:
                errors.append({"symbol": sym, "error": str(e)})
            progress.progress((i + 1) / len(symbols))
            if i < len(symbols) - 1:
                time.sleep(delay)
        st.session_state["collector_results"] = results
        st.session_state["collector_errors"] = errors
        status.success("انتهى الجمع.")

    if "collector_results" in st.session_state:
        df = pd.DataFrame(st.session_state["collector_results"])
        errs = pd.DataFrame(st.session_state.get("collector_errors", []))
        if not df.empty:
            matches = int((df["session_match"] == True).sum())
            st.metric("شموع مطابقة لتاريخ الجلسة المطلوب", f"{matches} / {len(symbols)}")
            st.dataframe(df, use_container_width=True, hide_index=True)
            st.download_button("تحميل CSV", df.to_csv(index=False).encode("utf-8-sig"),
                               f"egx_candles_{expected_date}.csv", "text/csv")
            st.download_button("تحميل JSON", df.to_json(orient="records", force_ascii=False, indent=2).encode("utf-8"),
                               f"egx_candles_{expected_date}.json", "application/json")
            xbuf = io.BytesIO()
            with pd.ExcelWriter(xbuf, engine="openpyxl") as writer:
                df.to_excel(writer, index=False, sheet_name="Daily Candles")
                if not errs.empty:
                    errs.to_excel(writer, index=False, sheet_name="Errors")
            st.download_button("تحميل Excel", xbuf.getvalue(), f"egx_candles_{expected_date}.xlsx",
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            bad = df[df["session_match"] == False]
            if not bad.empty:
                st.warning("بعض الأسهم رجعت بآخر شمعة أقدم من التاريخ المطلوب. لم يتم اعتبارها شمعة اليوم.")
        if not errs.empty:
            st.error(f"فشل تحميل {len(errs)} سهم")
            st.dataframe(errs, use_container_width=True, hide_index=True)
            st.download_button("تحميل تقرير الأخطاء", errs.to_csv(index=False).encode("utf-8-sig"),
                               "egx_candle_errors.csv", "text/csv")

with tab2:
    st.subheader("استيراد CSV من EGX0 أو أي مزود آخر")
    st.write("نزّل ملف OHLCV من EGX0 ثم ارفعه هنا. البرنامج يحاول توحيد أسماء الأعمدة والتحقق من التاريخ.")
    csv_file = st.file_uploader("ارفع ملف CSV للأسعار", type=["csv"], key="ohlcv")
    if csv_file:
        try:
            raw = pd.read_csv(csv_file)
            st.write("الأعمدة الموجودة:", list(raw.columns))
            lower = {str(c).strip().lower(): c for c in raw.columns}
            mapping = {}
            aliases = {
                "date": ["date", "datetime", "timestamp", "time"],
                "open": ["open", "o"], "high": ["high", "h"],
                "low": ["low", "l"], "close": ["close", "c", "adj close"],
                "volume": ["volume", "vol", "v"], "symbol": ["symbol", "ticker", "code"]
            }
            for target, opts in aliases.items():
                found = next((lower[x] for x in opts if x in lower), None)
                if found is not None:
                    mapping[found] = target
            clean = raw.rename(columns=mapping)
            needed = ["date", "open", "high", "low", "close", "volume"]
            if all(c in clean.columns for c in needed):
                clean["date"] = pd.to_datetime(clean["date"], errors="coerce").dt.date.astype(str)
                for c in ["open", "high", "low", "close", "volume"]:
                    clean[c] = pd.to_numeric(clean[c], errors="coerce")
                clean["source"] = "EGX0/manual CSV"
                clean["session_match"] = clean["date"] == expected_date.isoformat()
                st.dataframe(clean, use_container_width=True, hide_index=True)
                st.download_button("تحميل CSV موحد", clean.to_csv(index=False).encode("utf-8-sig"),
                                   "egx0_normalized_candles.csv", "text/csv")
                if not clean["session_match"].any():
                    st.warning("الملف لا يحتوي على شمعة بتاريخ الجلسة المطلوبة.")
            else:
                st.error("الملف ناقص أعمدة أساسية. المطلوب Date, Open, High, Low, Close, Volume.")
        except Exception as e:
            st.error(f"تعذر معالجة الملف: {e}")

with tab3:
    st.markdown("""
    **وظيفة البرنامج**
    - أداة منفصلة لا تعدّل ولا تستورد أي جزء من EGX AI PRO MAX.
    - تجلب آخر شمعة يومية متاحة من DataCedar، ثم تقارن تاريخها بالتاريخ المطلوب.
    - تحفظ فقط القيم التي أعادها المصدر؛ لا تُنشئ شموعاً ولا تملأ بيانات ناقصة.
    - تتيح استيراد CSV من EGX0 كمسار بديل.

    **ملاحظات مهمة**
    - مفتاح DataCedar المجاني مطلوب لجلب API.
    - يدعم المفتاح من Streamlit Secrets باسم DATACEDAR_API_KEY أو من [datacedar] api_key.
    - صفحة DataCedar تذكر أن تغطية EGX تضم 261 رمزاً، لكن توفر الشمعة وتاريخها يختلفان حسب السهم.
    - هذا البرنامج لا يضمن أن شمعة اليوم تظهر فور الإغلاق؛ إذا لم ينشر المصدر الشمعة بعد سيظهر اختلاف التاريخ.
    - راجع أسعار وحجم التداول مع مصدر آخر قبل استخدامها في قرارات التداول.
    """)

st.divider()
st.caption("EGX DAILY CANDLE COLLECTOR — Standalone / CSV • Excel • JSON")
