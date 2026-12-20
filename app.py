
# EGX DAILY CANDLE COLLECTOR — Investing.com primary source
# Standalone Streamlit utility. Selectable daily-candle history window.

import io
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

st.set_page_config(
    page_title="EGX Daily Candle Collector",
    page_icon="📈",
    layout="wide"
)

st.title("📈 EGX DAILY CANDLE COLLECTOR")
st.caption(
    "جلب الشموع اليومية التاريخية لأسهم EGX من Investing.com "
    "— اختر المدة واحفظ كل الشموع المتاحة."
)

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

ALIASES = {
    "GLAXO": "BIOC",
    "BIOC": "BIOC"
}

BASE = "https://www.investing.com"

API_BASE = (
    "https://api.investing.com/api/financialdata/historical/"
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "domain-id": "www",
    "Referer": BASE + "/",
    "X-Requested-With": "XMLHttpRequest",
}


def normalize_symbol(value: str) -> str:
    s = str(value).strip().upper()

    for suffix in (".EGX", ".CA", ".EG"):
        if s.endswith(suffix):
            s = s[:-len(suffix)]
            break

    s = "".join(
        ch for ch in s
        if ch.isalnum() or ch in "_-"
    )

    return ALIASES.get(s, s)


# =========================================================
# قراءة وفصل الرموز — الإصلاح الأساسي
# =========================================================

def read_symbols(uploaded, pasted: str) -> List[str]:

    vals: List[str] = []

    def split_symbols(value):

        if value is None:
            return []

        return [
            token.strip()
            for token in re.split(
                r"[\s,;،]+",
                str(value)
            )
            if token.strip()
        ]

    if uploaded is not None:

        try:
            uploaded.seek(0)

            if uploaded.name.lower().endswith(".csv"):

                df = pd.read_csv(uploaded)

                if df.empty or len(df.columns) == 0:
                    raise ValueError("ملف CSV فارغ.")

                col = next(
                    (
                        c for c in df.columns
                        if str(c).strip().lower()
                        in [
                            "symbol",
                            "ticker",
                            "code",
                            "الرمز"
                        ]
                    ),
                    df.columns[0]
                )

                for value in df[col].dropna():
                    vals.extend(split_symbols(value))

            else:

                content = uploaded.getvalue().decode(
                    "utf-8-sig"
                )

                vals.extend(split_symbols(content))

        except Exception as exc:

            st.error(
                f"تعذر قراءة ملف الأسهم: {exc}"
            )

    vals.extend(
        split_symbols(pasted or "")
    )

    out = []
    seen = set()

    for raw in vals:

        sym = normalize_symbol(raw)

        if sym and sym not in seen:

            seen.add(sym)
            out.append(sym)

    return out


# =========================================================
# استخراج Investing Instrument ID
# =========================================================

def _walk_for_instrument_id(
    obj: Any,
    symbol: str
) -> Optional[str]:

    if isinstance(obj, dict):

        sym = str(
            obj.get("symbol")
            or obj.get("ticker")
            or obj.get("pair_symbol")
            or ""
        ).upper()

        if sym in {
            symbol,
            symbol + ".CA",
            symbol + ".EG"
        }:

            for key in (
                "pairId",
                "pair_id",
                "instrument_id",
                "instrumentId",
                "id"
            ):

                val = obj.get(key)

                if val is not None and str(val).isdigit():
                    return str(val)

        for value in obj.values():

            found = _walk_for_instrument_id(
                value,
                symbol
            )

            if found:
                return found

    elif isinstance(obj, list):

        for value in obj:

            found = _walk_for_instrument_id(
                value,
                symbol
            )

            if found:
                return found

    return None


@st.cache_data(ttl=86400, show_spinner=False)
def resolve_investing_id(symbol: str) -> str:

    session = requests.Session()

    headers = dict(HEADERS)

    headers.update({
        "Origin": BASE,
        "Content-Type": (
            "application/x-www-form-urlencoded; charset=UTF-8"
        )
    })

    try:
        session.get(
            BASE + "/",
            headers=HEADERS,
            timeout=20
        )
    except requests.RequestException:
        pass

    response = session.post(
        BASE + "/search/service/searchTopBar",
        data={"search_text": symbol},
        headers=headers,
        timeout=25
    )

    response.raise_for_status()

    try:
        payload = response.json()

    except ValueError as exc:

        raise RuntimeError(
            "استجابة بحث Investing.com ليست JSON؛ "
            "قد يكون هناك حظر أو تغيير بالخدمة."
        ) from exc

    quotes = (
        payload.get("quotes", [])
        if isinstance(payload, dict)
        else []
    )

    exact = []

    for item in quotes:

        if not isinstance(item, dict):
            continue

        item_symbol = str(
            item.get("symbol") or ""
        ).strip().upper()

        if item_symbol not in {
            symbol.upper(),
            symbol.upper() + ".CA",
            symbol.upper() + ".EG"
        }:
            continue

        exchange = " ".join(
            str(item.get(k) or "")
            for k in (
                "exchange",
                "flag",
                "type",
                "url",
                "description"
            )
        ).lower()

        if not any(
            token in exchange
            for token in (
                "egypt",
                "cairo",
                "egx",
                "egyptian"
            )
        ):
            continue

        pair_id = (
            item.get("pairId")
            or item.get("pair_id")
            or item.get("instrument_id")
        )

        if (
            pair_id is not None
            and str(pair_id).strip().isdigit()
        ):
            exact.append(str(pair_id).strip())

    exact = list(dict.fromkeys(exact))

    if len(exact) == 1:
        return exact[0]

    if len(exact) > 1:

        raise RuntimeError(
            f"نتائج البحث أعادت أكثر من رقم أداة "
            f"مطابق للسهم {symbol}؛ يلزم حسم يدوي."
        )

    for url in (
        f"{BASE}/search/?q={quote(symbol)}",
        f"{BASE}/search/?q={quote(symbol + ' Egypt')}"
    ):

        page = session.get(
            url,
            headers=HEADERS,
            timeout=25
        )

        page.raise_for_status()

        scripts = re.findall(
            r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>'
            r'(.*?)</script>',
            page.text,
            re.S | re.I
        )

        for raw in scripts:

            try:

                found = _walk_for_instrument_id(
                    json.loads(raw),
                    symbol
                )

                if found:
                    return found

            except (ValueError, TypeError):
                continue

    raise RuntimeError(
        f"تعذر تحديد Investing instrument ID للرمز "
        f"{symbol} بتطابق مصري مؤكد؛ لم يتم تخمين الرقم."
    )


# =========================================================
# تحويل القيم الرقمية
# =========================================================

def to_number(value: Any) -> Optional[float]:

    if (
        value is None
        or value == ""
        or (
            isinstance(value, str)
            and value.strip() in {
                "-", "—", "N/A", "NA"
            }
        )
    ):
        return None

    if isinstance(value, (int, float)):

        try:
            return float(value)

        except (TypeError, ValueError):
            return None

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

    except (TypeError, ValueError):
        return None


# =========================================================
# معالجة التاريخ
# =========================================================

def parse_investing_date(raw_date: Any):

    if (
        isinstance(raw_date, (int, float))
        or str(raw_date).strip().isdigit()
    ):

        n = int(float(raw_date))

        dt = pd.to_datetime(
            n,
            unit="ms" if n > 10**11 else "s",
            utc=True,
            errors="coerce"
        )

        if pd.isna(dt):
            return None

        return dt.tz_convert(
            "Africa/Cairo"
        ).date()

    text_date = str(raw_date).strip()

    if re.fullmatch(
        r"\d{4}-\d{2}-\d{2}",
        text_date
    ):

        try:
            return date.fromisoformat(text_date)

        except ValueError:
            return None

    dt = pd.to_datetime(
        text_date,
        errors="coerce",
        dayfirst=False
    )

    if pd.isna(dt):
        return None

    if getattr(dt, "tzinfo", None) is not None:
        dt = dt.tz_convert("Africa/Cairo")

    return dt.date()


# =========================================================
# معالجة شموع Investing
# =========================================================

def normalize_investing_row(
    row: Dict[str, Any],
    symbol: str
) -> Optional[Dict[str, Any]]:

    aliases = {

        "date": [
            "rowDate",
            "rowDateTimestamp",
            "date",
            "datetime",
            "timestamp"
        ],

        "open": [
            "last_open",
            "open",
            "o"
        ],

        "high": [
            "last_max",
            "high",
            "h"
        ],

        "low": [
            "last_min",
            "low",
            "l"
        ],

        "close": [
            "last_close",
            "close",
            "price",
            "last",
            "c"
        ],

        "volume": [
            "volume",
            "vol",
            "v"
        ],
    }

    lower = {
        str(k).lower(): v
        for k, v in row.items()
    }

    out: Dict[str, Any] = {
        "symbol": symbol
    }

    for dest, keys in aliases.items():

        val = next(
            (
                lower[k.lower()]
                for k in keys
                if (
                    k.lower() in lower
                    and lower[k.lower()] is not None
                )
            ),
            None
        )

        if val is None:
            return None

        out[dest] = val

    try:

        parsed_date = parse_investing_date(
            out["date"]
        )

        if parsed_date is None:
            return None

        out["date"] = parsed_date.isoformat()

        for col in (
            "open",
            "high",
            "low",
            "close",
            "volume"
        ):

            out[col] = to_number(out[col])

            if out[col] is None:
                return None

        if min(
            out[k]
            for k in (
                "open",
                "high",
                "low",
                "close"
            )
        ) <= 0:
            return None

        if out["volume"] < 0:
            return None

        if out["high"] < max(
            out["open"],
            out["close"],
            out["low"]
        ):
            return None

        if out["low"] > min(
            out["open"],
            out["close"],
            out["high"]
        ):
            return None

        return out

    except Exception:
        return None


# =========================================================
# جلب الشموع اليومية
# =========================================================

def fetch_investing(
    symbol: str,
    instrument_id: Optional[str],
    start_date: date,
    end_date: date,
    timeout: int = 35
) -> Dict[str, Any]:

    iid = str(
        instrument_id or resolve_investing_id(symbol)
    )

    url = API_BASE + quote(iid, safe="")

    params = {
        "start-date": start_date.isoformat(),
        "end-date": end_date.isoformat(),
        "time-frame": "Daily",
        "add-missing-rows": "false"
    }

    response = requests.get(
        url,
        headers=HEADERS,
        params=params,
        timeout=timeout
    )

    if response.status_code in (401, 403, 429):

        raise RuntimeError(
            f"Investing.com رفض الطلب "
            f"({response.status_code}) — "
            f"حظر مؤقت أو تغيير بالواجهة."
        )

    response.raise_for_status()

    try:
        payload = response.json()

    except ValueError as exc:

        raise RuntimeError(
            "استجابة بيانات Investing.com ليست JSON صالحاً."
        ) from exc

    rows = (
        payload.get("data", payload)
        if isinstance(payload, dict)
        else payload
    )

    if isinstance(rows, dict):

        rows = rows.get(
            "data",
            rows.get("historical", [])
        )

    if not isinstance(rows, list):

        raise RuntimeError(
            "استجابة Investing.com غير متوقعة."
        )

    parsed = [
        normalize_investing_row(x, symbol)
        for x in rows
        if isinstance(x, dict)
    ]

    parsed = [
        x for x in parsed
        if (
            x
            and start_date.isoformat() <= x["date"]
            <= end_date.isoformat()
        )
    ]

    parsed.sort(
        key=lambda x: x["date"]
    )

    if not parsed:

        raise RuntimeError(
            "المصدر لم يرجع شموع يومية مكتملة "
            "داخل الفترة المختارة."
        )

    dedup = {
        x["date"]: x
        for x in parsed
    }

    bars = [
        dedup[k]
        for k in sorted(dedup)
    ]

    return {
        "bars": bars,
        "instrument_id": iid
    }


# =========================================================
# قراءة خريطة أرقام الأدوات
# =========================================================

def read_id_map(uploaded) -> Dict[str, str]:

    if uploaded is None:
        return {}

    try:

        uploaded.seek(0)

        df = pd.read_csv(uploaded)

        lower = {
            str(c).strip().lower(): c
            for c in df.columns
        }

        sc = next(
            (
                lower[x]
                for x in (
                    "symbol",
                    "ticker",
                    "code"
                )
                if x in lower
            ),
            None
        )

        ic = next(
            (
                lower[x]
                for x in (
                    "instrument_id",
                    "pair_id",
                    "id"
                )
                if x in lower
            ),
            None
        )

        if not sc or not ic:
            return {}

        result = {}

        for _, row in df.iterrows():

            if (
                pd.notna(row[sc])
                and pd.notna(row[ic])
            ):

                sym = normalize_symbol(row[sc])

                iid = str(
                    row[ic]
                ).strip()

                if sym and iid.isdigit():
                    result[sym] = iid

        return result

    except Exception:
        return {}


# =========================================================
# الأسهم المستهدفة في التبويب التاريخي
# =========================================================

HISTORICAL_SYMBOLS = """ACAP ACTF AIDC AIHC ALRA AMII BONY BQDC CPME CRST DCCC DGTZ ECAP EGBE FAITA FCMD GGRN GOUR GPIM GPPL GTEX HALN ICLE IEEC KORA KRDI MCRO MEGM MLIC NAPR NARE NDRL PHGC POCO QNBE SAIB SEIGA SPHT TANM TAQA TRTO TWSA TYCN UBEE VALU VLMR """


# =========================================================
# دمج القائمة التاريخية مع القائمة اليومية دون تكرار
# =========================================================

ALL_DEFAULT_SYMBOLS_LIST = read_symbols(
    None,
    DEFAULT_SYMBOLS + "\n" + HISTORICAL_SYMBOLS
)

ALL_DEFAULT_SYMBOLS = "\n".join(ALL_DEFAULT_SYMBOLS_LIST)



# =========================================================
# إعدادات الاتصال
# =========================================================

st.sidebar.header("إعدادات الاتصال")

batch_size = st.sidebar.slider(
    "عدد الأسهم في كل دفعة",
    2,
    20,
    10,
    2
)

workers = st.sidebar.slider(
    "عدد الاتصالات المتوازية",
    1,
    5,
    3,
    1
)

st.sidebar.caption(
    "ابدأ بـ3 اتصالات لتقليل احتمالات الحظر. "
    "لو ظهر 429 قلّلها إلى 1 أو 2."
)

id_file = st.sidebar.file_uploader(
    "خريطة Investing IDs اختيارية "
    "(CSV: symbol,instrument_id)",
    type=["csv"],
    key="idmap_shared"
)

uploaded_id_map = read_id_map(id_file)

st.session_state.setdefault(
    "collector_id_map_dict",
    {}
).update(uploaded_id_map)


# =========================================================
# واجهة التحميل المشتركة
# =========================================================

def render_collection_panel(
    panel_key: str,
    symbols: List[str],
    start_date: date,
    end_date: date,
    limit_bars: Optional[int],
    description: str
):

    st.caption(description)

    st.write(
        f"عدد الأسهم المستهدفة: **{len(symbols)}**"
    )

    signature = (
        tuple(symbols),
        start_date.isoformat(),
        end_date.isoformat(),
        limit_bars
    )

    sig_key = f"{panel_key}_signature"

    if st.session_state.get(sig_key) != signature:

        st.session_state[sig_key] = signature

        st.session_state[f"{panel_key}_queue"] = list(symbols)

        st.session_state[f"{panel_key}_cursor"] = 0

        st.session_state[f"{panel_key}_results"] = {}

        st.session_state[f"{panel_key}_errors"] = {}

    queue_key = f"{panel_key}_queue"
    cursor_key = f"{panel_key}_cursor"
    results_key = f"{panel_key}_results"
    errors_key = f"{panel_key}_errors"

    queue = st.session_state[queue_key]

    results_map = st.session_state[results_key]

    errors_map = st.session_state[errors_key]

    cursor = int(
        st.session_state[cursor_key]
    )

    total = len(queue)

    if total:

        st.progress(
            min(cursor / total, 1.0),
            text=f"تقدم الأسهم: {cursor} من {total}"
        )

    total_bars = sum(
        len(v.get("bars", []))
        for v in results_map.values()
    )

    m1, m2, m3 = st.columns(3)

    m1.metric(
        "أسهم نجح تحميلها",
        len(results_map)
    )

    m2.metric(
        "إجمالي الشموع",
        total_bars
    )

    m3.metric(
        "أسهم فشل تحميلها",
        len(errors_map)
    )

    col_a, col_b = st.columns(2)

    with col_a:

        start_all = st.button(
            "🚀 بدء التحميل",
            key=f"{panel_key}_start",
            type="primary",
            disabled=(
                cursor >= total
                or not symbols
                or start_date > end_date
            ),
            use_container_width=True
        )

    with col_b:

        retry_failed = st.button(
            "إعادة محاولة الأسهم الفاشلة",
            key=f"{panel_key}_retry",
            disabled=not bool(errors_map),
            use_container_width=True
        )

    if retry_failed:

        st.session_state[queue_key] = list(
            errors_map.keys()
        )

        st.session_state[cursor_key] = 0

        st.session_state[errors_key] = {}

        st.rerun()

    def collect_one(
        sym: str,
        known_iid: Optional[str]
    ):

        response = fetch_investing(
            sym,
            known_iid,
            start_date,
            end_date
        )

        bars = response["bars"]

        if limit_bars is not None:

            bars = bars[-limit_bars:]

        for bar in bars:

            bar["source"] = "Investing.com"

            bar["instrument_id"] = response[
                "instrument_id"
            ]

        if not bars:

            raise RuntimeError(
                "المصدر لم يرجع شموعاً داخل النطاق المحدد."
            )

        return (
            sym,
            response["instrument_id"],
            bars
        )

    # =====================================================
    # تنفيذ التحميل
    # =====================================================

    if start_all:

        progress = st.progress(
            min(
                int(st.session_state[cursor_key])
                / max(len(queue), 1),
                1.0
            ),
            text="بدء التحميل"
        )

        status = st.empty()

        while (
            st.session_state[cursor_key]
            < len(st.session_state[queue_key])
        ):

            current_cursor = int(
                st.session_state[cursor_key]
            )

            current_queue = st.session_state[queue_key]

            batch = current_queue[
                current_cursor:
                current_cursor + batch_size
            ]

            if not batch:
                break

            id_snapshot = dict(
                st.session_state[
                    "collector_id_map_dict"
                ]
            )

            status.info(
                f"جاري تحميل الأسهم "
                f"{current_cursor + 1} إلى "
                f"{current_cursor + len(batch)} "
                f"من {len(current_queue)}"
            )

            with ThreadPoolExecutor(
                max_workers=workers
            ) as pool:

                futures = {
                    pool.submit(
                        collect_one,
                        sym,
                        id_snapshot.get(sym)
                    ): sym
                    for sym in batch
                }

                done_count = 0

                for future in as_completed(futures):

                    sym = futures[future]

                    try:

                        done_symbol, iid, bars = future.result()

                        st.session_state[
                            "collector_id_map_dict"
                        ][done_symbol] = iid

                        st.session_state[
                            results_key
                        ][done_symbol] = {
                            "bars": bars,
                            "instrument_id": iid
                        }

                        st.session_state[
                            errors_key
                        ].pop(done_symbol, None)

                    except Exception as exc:

                        st.session_state[
                            errors_key
                        ][sym] = str(exc)

                    done_count += 1

                    absolute_done = (
                        current_cursor + done_count
                    )

                    progress.progress(
                        min(
                            absolute_done
                            / max(len(current_queue), 1),
                            1.0
                        ),
                        text=(
                            f"تم فحص {absolute_done} "
                            f"من {len(current_queue)} سهم"
                        )
                    )

                    status.info(
                        f"اكتمل فحص: {sym}"
                    )

            st.session_state[cursor_key] = (
                current_cursor + len(batch)
            )

        progress.progress(
            1.0,
            text="انتهى التحميل"
        )

        status.success(
            "انتهى تحميل الدفعات."
        )

    # =====================================================
    # عرض النتائج
    # =====================================================

    cursor = int(
        st.session_state[cursor_key]
    )

    if cursor >= len(
        st.session_state[queue_key]
    ) and total:

        st.success(
            "اكتمل المرور على قائمة الأسهم. "
            "تقدر تعيد محاولة الأسهم الفاشلة."
        )

    result_rows = []

    for item in st.session_state[results_key].values():

        result_rows.extend(
            item.get("bars", [])
        )

    error_rows = [
        {
            "symbol": k,
            "error": v
        }
        for k, v in st.session_state[
            errors_key
        ].items()
    ]

    df = pd.DataFrame(result_rows)

    errs = pd.DataFrame(error_rows)

    if not df.empty:

        df = (
            df.drop_duplicates(
                subset=["symbol", "date"]
            )
            .sort_values(
                ["symbol", "date"]
            )
            .reset_index(drop=True)
        )

        coverage = (
            df.groupby("symbol")
            .agg(
                candles=("date", "count"),
                first_date=("date", "min"),
                last_date=("date", "max")
            )
            .reset_index()
        )

        st.subheader(
            "ملخص التغطية لكل سهم"
        )

        st.dataframe(
            coverage,
            use_container_width=True,
            hide_index=True
        )

        with st.expander(
            "عرض كل الشموع اليومية"
        ):

            st.dataframe(
                df,
                use_container_width=True,
                hide_index=True
            )

        filename = (
            f"egx_investing_{panel_key}_"
            f"{start_date}_{end_date}"
        )

        st.download_button(
            "تحميل كل الشموع CSV",
            df.to_csv(index=False).encode(
                "utf-8-sig"
            ),
            f"{filename}.csv",
            "text/csv",
            key=f"{panel_key}_csv"
        )

        st.download_button(
            "تحميل كل الشموع JSON",
            df.to_json(
                orient="records",
                force_ascii=False,
                indent=2
            ).encode("utf-8"),
            f"{filename}.json",
            "application/json",
            key=f"{panel_key}_json"
        )

        xbuf = io.BytesIO()

        with pd.ExcelWriter(
            xbuf,
            engine="openpyxl"
        ) as writer:

            df.to_excel(
                writer,
                index=False,
                sheet_name="Daily Candles"
            )

            coverage.to_excel(
                writer,
                index=False,
                sheet_name="Coverage"
            )

            if not errs.empty:

                errs.to_excel(
                    writer,
                    index=False,
                    sheet_name="Errors"
                )

            ids = pd.DataFrame([
                {
                    "symbol": k,
                    "instrument_id": v
                }
                for k, v in st.session_state[
                    "collector_id_map_dict"
                ].items()
            ])

            ids.to_excel(
                writer,
                index=False,
                sheet_name="Investing IDs"
            )

        st.download_button(
            "تحميل Excel شامل",
            xbuf.getvalue(),
            f"{filename}.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"{panel_key}_xlsx"
        )

    if not errs.empty:

        st.error(
            f"فشل تحميل {len(errs)} سهم"
        )

        st.dataframe(
            errs,
            use_container_width=True,
            hide_index=True
        )

        st.download_button(
            "تحميل تقرير الأخطاء",
            errs.to_csv(
                index=False
            ).encode("utf-8-sig"),
            f"{panel_key}_errors.csv",
            "text/csv",
            key=f"{panel_key}_errors_csv"
        )


# =========================================================
# التبويبات
# =========================================================

tab1, tab2, tab3, tab4 = st.tabs([
    "آخر الشموع لكل الأسهم",
    "سجل تاريخي للأسهم المحددة",
    "خريطة أرقام الأدوات",
    "عن البرنامج"
])


# =========================================================
# التبويب الأول
# =========================================================

with tab1:

    st.subheader(
        "جلب آخر شمعة أو أكثر لجميع الأسهم (القائمة الموحدة)"
    )

    uploaded_symbols = st.file_uploader(
        "ارفع TXT أو CSV لقائمة الرموز (اختياري)",
        type=["txt", "csv"],
        key="symbols_all"
    )

    pasted = st.text_area(
        "قائمة كل الأسهم",
        value=ALL_DEFAULT_SYMBOLS,
        height=260,
        key="symbols_all_text_v2"
    )

    all_symbols = read_symbols(
        uploaded_symbols,
        pasted
    )

    st.write(
        f"عدد الرموز: **{len(all_symbols)}** "
        f"| عدد الرموز الفريدة: **{len(set(all_symbols))}**"
    )

    st.caption(
        f"القائمة الافتراضية الموحدة تضم "
        f"{len(ALL_DEFAULT_SYMBOLS_LIST)} سهماً فريداً "
        f"(194 سهم أساسي + 46 تاريخي، مع إزالة التكرار). "
        f"يمكنك تعديل القائمة أو رفع قائمة إضافية."
    )

    candle_count = st.number_input(
        "عدد الشموع اليومية المطلوبة لكل سهم",
        min_value=1,
        max_value=250,
        value=1,
        step=1,
        key="latest_candle_count"
    )

    end_latest = pd.Timestamp.now(
        tz="Africa/Cairo"
    ).date()

    start_latest = end_latest - timedelta(
        days=max(
            30,
            int(candle_count) * 7
        )
    )

    st.caption(
        f"الافتراضي شمعة واحدة. "
        f"تاريخ النهاية: {end_latest}. "
        f"سيتم الاحتفاظ بآخر {int(candle_count)} "
        f"شمعة فعلية متاحة لكل سهم."
    )

    render_collection_panel(
        "latest",
        all_symbols,
        start_latest,
        end_latest,
        int(candle_count),
        "هذا التبويب يستهدف كل الرموز الموجودة "
        "في القائمة بالأعلى، ويُرجع آخر عدد شموع "
        "تداول فعلية تختاره."
    )


# =========================================================
# التبويب الثاني — السجل التاريخي
# =========================================================

with tab2:

    st.subheader(
        "جلب سجل يومي تاريخي للأسهم الـ46 المحددة فقط"
    )

    history_symbols = read_symbols(
        None,
        HISTORICAL_SYMBOLS
    )

    st.write(
        f"عدد الأسهم المحددة: **{len(history_symbols)}**"
    )

    history_years = st.selectbox(
        "مدة السجل التاريخي",
        [1, 2, 3, 4, 5, 7, 10],
        index=0,
        format_func=lambda x: (
            f"{x} سنة" if x == 1
            else f"{x} سنوات"
        ),
        key="history_years"
    )

    history_end = pd.Timestamp.now(
        tz="Africa/Cairo"
    ).date()

    history_start = history_end - timedelta(
        days=365 * int(history_years)
    )

    st.caption(
        f"الفترة: {history_start} إلى {history_end}. "
        f"الجلب مقتصر على القائمة الثابتة "
        f"المكونة من {len(history_symbols)} رمزاً، ولا يتأثر "
        f"بقائمة التبويب الأول."
    )

    with st.expander(
        "عرض الأسهم المستهدفة"
    ):

        # كل رمز في سطر مستقل
        st.code(
            "\n".join(history_symbols)
        )

    render_collection_panel(
        "history47",
        history_symbols,
        history_start,
        history_end,
        None,
        "الافتراضي سنة واحدة، ويمكن اختيار مدة أطول. "
        "يتم تحميل كل الشموع اليومية التي يعيدها "
        "المصدر داخل الفترة."
    )


# =========================================================
# التبويب الثالث — خريطة IDs
# =========================================================

with tab3:

    st.subheader(
        "خريطة أرقام الأدوات على Investing.com"
    )

    known = [
        {
            "symbol": k,
            "instrument_id": v
        }
        for k, v in st.session_state.get(
            "collector_id_map_dict",
            {}
        ).items()
    ]

    if known:

        id_df = (
            pd.DataFrame(known)
            .drop_duplicates(
                subset=["symbol"]
            )
        )

        st.dataframe(
            id_df,
            use_container_width=True,
            hide_index=True
        )

        st.download_button(
            "تحميل خريطة IDs CSV",
            id_df.to_csv(
                index=False
            ).encode("utf-8-sig"),
            "investing_instrument_ids.csv",
            "text/csv"
        )

    else:

        st.info(
            "بعد أول تشغيل ناجح هتظهر هنا "
            "أرقام الأدوات التي تم التعرف عليها."
        )


# =========================================================
# التبويب الرابع — معلومات البرنامج
# =========================================================

with tab4:

    st.markdown("""
**وظيفة البرنامج**

- التبويب الأول: جلب آخر 1 إلى 250 شمعة يومية فعلية لكل الأسهم الموجودة في القائمة الرئيسية؛ الافتراضي شمعة واحدة.
- التبويب الأول: القائمة الافتراضية تضم 238 سهماً فريداً بعد دمج 194 سهماً أساسياً مع 46 سهماً تاريخياً وإزالة التكرار؛ الافتراضي شمعة يومية واحدة.\n- التبويب الثاني: جلب سجل يومي تاريخي من سنة إلى 10 سنوات للأسهم الـ46 المحددة فقط؛ الافتراضي سنة.
- التبويبان لهما نتائج وقوائم انتظار منفصلة حتى لا تختلط بياناتهما.
- تصدير CSV وExcel وJSON، مع ملخص عدد الشموع وأول وآخر تاريخ لكل سهم.
- التحقق من OHLCV وإزالة تكرار التاريخ دون اختلاق بيانات.
- دعم إعادة محاولة الأسهم الفاشلة وخريطة instrument_id يدوية مشتركة.
- GLAXO يتحول إلى BIOC.
- قراءة الرموز بالمسافات والأسطر والفواصل العربية والإنجليزية.
- إزالة الرموز المكررة تلقائياً.
- عرض الأسهم التاريخية كل سهم في سطر مستقل.

**تنبيه:** لا يوجد API عام رسمي معلن من Investing.com. نجاح فترة طويلة يعتمد على توفر تاريخ السهم واستجابة الموقع، وقد يفرض الموقع حظراً مؤقتاً. في تبويب آخر الشموع، يتم طلب نطاق تقويمي احتياطي ثم الاحتفاظ بآخر عدد جلسات تداول فعلية؛ لذلك لو لم تكن جلسة اليوم متاحة، سيظهر آخر يوم تداول متاح وليس شمعة مصطنعة.
""")

st.divider()

st.caption(
    "EGX DAILY CANDLE COLLECTOR "
    "— Investing.com / Historical Daily Candles"
)
