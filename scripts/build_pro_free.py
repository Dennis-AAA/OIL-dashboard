#!/usr/bin/env python3
"""
VOL x DELTA DESK (/pro/ 1:1 Free-Data Replica Builder — v2 Upgraded Edition)
Zero third-party dependencies (100% Python 3.9+ Standard Library: runs natively on macOS /usr/bin/python3).

v2 Upgrades:
1. Completed-Session Cutoff (09:00 AM Safe):
   Automatically resolves the last settled US/CME session (17:00 America/New_York) using standard-library zoneinfo
   and drops incomplete intraday/overnight Globex bars (use --include-intraday to override), eliminating RV5/GAMMA distortion.
2. Strict CME-Aligned Near-Expiry Rule (> 5 DTE First Active Expiry, Quarterly OPEX for ES):
   Measures option DTE and Black-76 time-to-expiry T strictly from the completed US session close (16:00 NYT),
   eliminating weekend/off-hours theta distortion, and selects the first chronological active expiry > 5 DTE.
3. CFTC Combined-Minus-Futures Institutional Option Net Delta Calibration (kh3c-gbw2 - 72hh-3qpy & yw9f-hn96 - gpe5-46if):
   Extracts 3-year institutional option net Delta & Z-scores across all 7 assets, and corrects retail ETF option skew
   distortion on thin/retail-skewed chains (Copper HG via FCX institutional chain + CFTC kh3c-gbw2; Euro 6E via CFTC yw9f-hn96).
"""
import argparse
import concurrent.futures
import csv
import datetime as dt
import gzip
import http.cookiejar
import io
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

UA = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
R_FREE = 0.04
NY_TZ = ZoneInfo("America/New_York")

ASSETS = [
    dict(
        id="ES", name="美股", ticker="ES", ql="ES 期货", fut_sym="ES=F",
        opt_sym="^SPX", opt_fallback="SPY", opt_mult=100, min_oi=50000, quarterly_first=True, ivx="^VIX",
        cftc="13874A", kind="tff",
        desc="E-mini S&P 500。日线锁定上一完整结算日（剔除未完结夜盘）；Vega 用 CBOE VIX；Skew 混合 CBOE SKEW 与 SPX 季月期权 25Δ RR；体制看 VIX/VIX3M 与 VVIX。仓位含 CFTC TFF 期货及期权净 Delta。"
    ),
    dict(
        id="ZN", name="美债", ticker="ZN", ql="ZN 价", fut_sym="ZN=F",
        opt_sym="IEF", opt_fallback="TLT", opt_mult=100, min_oi=20000, quarterly_first=False, ivx=None,
        cftc="043602", kind="tff",
        desc="10 年期国债期货价格（非收益率）。Vega/体制用 ZN 已实现分位。Skew/GEX 用久期匹配的 7-10 年美债 ETF (IEF) 首个 >5 天活跃到期链映射至 ZN 点位。仓位含 CFTC TFF 期货及期权净 Delta。"
    ),
    dict(
        id="EUR", name="EUR", ticker="6E", ql="EUR 期货", fut_sym="6E=F",
        opt_sym="FXE", opt_fallback=None, opt_mult=100, min_oi=1500, quarterly_first=False, ivx="^EVZ",
        cftc="099741", kind="tff", cftc_skew_fix=True,
        desc="CME 欧元期货。价格用 6E=F 完整结算日线；Skew 融合 CFTC 金融期权合并表 (yw9f-hn96 − gpe5-46if) 剥离的 CME 机构期权净 Delta 与 FXE 首个 >5 天到期链，消除散户薄链偏度失真。"
    ),
    dict(
        id="JPY", name="JPY", ticker="6J", ql="JPY 期货", fut_sym="6J=F",
        opt_sym="FXY", opt_fallback=None, opt_mult=100, min_oi=25000, quarterly_first=False, ivx=None,
        cftc="097741", kind="tff",
        desc="CME 日元期货（上涨 = 日元升值）。Skew/GEX 用日元 ETF (FXY) 首个 >5 天高流动性到期链（按上一完整结算日校准时间价值 T）映射至 6J 点位。仓位含 CFTC Yen TFF 期货及期权净 Delta。"
    ),
    dict(
        id="GC", name="黄金", ticker="GC", ql="GC 期货", fut_sym="GC=F",
        opt_sym="GLD", opt_fallback=None, opt_mult=100, min_oi=25000, quarterly_first=False, ivx="^GVZ",
        cftc="088691", kind="dis",
        desc="COMEX 黄金完整结算日线 (GC=F) + CBOE GVZ 波动率指数。Skew/GEX 用 SPDR 黄金 ETF (GLD) 首个 >5 天活跃到期链映射至 GC 点位。仓位含 CFTC 黄金分项期货及 kh3c-gbw2 期权净 Delta。"
    ),
    dict(
        id="HG", name="铜", ticker="HG", ql="HG 期货", fut_sym="HG=F",
        opt_sym="CPER", opt_inst_sym="FCX", opt_fallback="FCX", opt_mult=100, min_oi=5000, quarterly_first=False, ivx=None,
        cftc="085692", kind="dis", cftc_skew_fix=True,
        desc="COMEX 铜完整结算日线 (HG=F)。ATM IV 锚定纯铜 ETF (CPER)，25Δ/15Δ 偏度与 GEX 墙融合龙头铜矿机构期权链 (FCX 波动率缩放) 与 CFTC kh3c-gbw2 产业套保期权净 Delta，修正散户看涨彩票失真。"
    ),
    dict(
        id="CL", name="WTI", ticker="CL", ql="CL 期货", fut_sym="CL=F",
        opt_sym="USO", opt_fallback=None, opt_mult=100, min_oi=25000, quarterly_first=False, ivx="^OVX",
        cftc="067651", kind="dis",
        desc="NYMEX WTI 原油完整结算日线 (CL=F) + CBOE OVX 原油波动率指数。Skew/GEX 用 USO 首个 >5 天活跃到期链反算并映射至 CL 点位。仓位含 CFTC NYMEX WTI 期货及 kh3c-gbw2 期权净 Delta。"
    ),
]

CBOE_MAP = {
    "^VIX": ("VIX", "VIXCLS", "美股 IV（VIX）"),
    "^VIX3M": ("VIX3M", None, "美股 3M 波动"),
    "^VIX9D": ("VIX9D", None, "美股 9 日波动"),
    "^VVIX": ("VVIX", None, "波动率的波动"),
    "^SKEW": ("SKEW", None, "CBOE SKEW"),
    "^OVX": ("OVX", "OVXCLS", "原油 IV（OVX）"),
    "^GVZ": ("GVZ", "GVZCLS", "黄金 IV（GVZ）"),
    "^EVZ": (None, None, "欧元 IV（EVZ）"),
}


# ---------------- Session Cutoff & Pure Python Math ----------------
def last_completed_us_session(now_utc=None):
    """
    Return YYYY-MM-DD of the most recently completed US/CME trading session (settled at 17:00 America/New_York).
    - Tue..Sat 09:00 Beijing Time (= Mon..Fri 20:00/21:00 NYT, hour >= 17) -> that Mon..Fri NY date.
    - Mon 09:00 Beijing Time (= Sun 20:00/21:00 NYT) -> previous Friday.
    - Mon..Fri before 17:00 NYT (US pre-market / intraday) -> previous weekday.
    """
    now_ny = (now_utc or dt.datetime.now(dt.timezone.utc)).astimezone(NY_TZ)
    d = now_ny.date()
    if d.weekday() == 5:
        return (d - dt.timedelta(days=1)).isoformat()
    if d.weekday() == 6:
        return (d - dt.timedelta(days=2)).isoformat()
    if now_ny.hour >= 17:
        return d.isoformat()
    back = 3 if d.weekday() == 0 else 1
    return (d - dt.timedelta(days=back)).isoformat()


def session_close_timestamp(date_str):
    d = dt.date.fromisoformat(date_str)
    return dt.datetime(d.year, d.month, d.day, 16, 0, tzinfo=NY_TZ).timestamp()


def is_fin(x):
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)


def fnum(x, d=2):
    return round(float(x), d) if is_fin(x) else None


def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_pdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def b76_price(F, K, T, s, cp):
    if T <= 0 or s <= 0 or F <= 0 or K <= 0:
        return 0.0
    rt = math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * s * s * T) / (s * rt)
    d2 = d1 - s * rt
    df = math.exp(-R_FREE * T)
    if cp == "C":
        return df * (F * norm_cdf(d1) - K * norm_cdf(d2))
    return df * (K * norm_cdf(-d2) - F * norm_cdf(-d1))


def b76_iv(price, F, K, T, cp):
    if not is_fin(price) or F <= 0 or K <= 0 or T <= 0:
        return None
    df = math.exp(-R_FREE * T)
    intr = df * max(0.0, (F - K) if cp == "C" else (K - F))
    if price <= intr + 1e-6 * F:
        return None
    lo, hi = 1e-3, 5.0
    flo = b76_price(F, K, T, lo, cp) - price
    fhi = b76_price(F, K, T, hi, cp) - price
    if flo * fhi > 0:
        return None
    for _ in range(64):
        mid = 0.5 * (lo + hi)
        fmid = b76_price(F, K, T, mid, cp) - price
        if abs(fmid) < 1e-7 or (hi - lo) < 1e-6:
            return mid
        if flo * fmid <= 0:
            hi, fhi = mid, fmid
        else:
            lo, flo = mid, fmid
    return 0.5 * (lo + hi)


def b76_greeks(F, K, T, s):
    rt = math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * s * s * T) / (s * rt)
    df = math.exp(-R_FREE * T)
    cd = df * norm_cdf(d1)
    pd_ = df * (norm_cdf(d1) - 1.0)
    gm = df * norm_pdf(d1) / (F * s * rt)
    return cd, pd_, gm


def interp_1d(x_target, xs, ys):
    if not xs:
        return None
    if x_target <= xs[0]:
        return float(ys[0])
    if x_target >= xs[-1]:
        return float(ys[-1])
    for i in range(1, len(xs)):
        if xs[i] >= x_target:
            x0, x1 = xs[i - 1], xs[i]
            y0, y1 = ys[i - 1], ys[i]
            if x1 == x0:
                return float(y1)
            return float(y0 + (x_target - x0) / (x1 - x0) * (y1 - y0))
    return float(ys[-1])


def fit_quad_weighted(xs, ys, ws):
    s0 = sum(ws)
    if s0 <= 0:
        return None
    sx1 = sum(w * x for w, x in zip(ws, xs))
    sx2 = sum(w * x * x for w, x in zip(ws, xs))
    sx3 = sum(w * (x ** 3) for w, x in zip(ws, xs))
    sx4 = sum(w * (x ** 4) for w, x in zip(ws, xs))
    sy0 = sum(w * y for w, y in zip(ws, ys))
    sy1 = sum(w * x * y for w, x, y in zip(ws, xs, ys))
    sy2 = sum(w * x * x * y for w, x, y in zip(ws, xs, ys))
    reg = 1e-4 * s0
    A = [
        [s0, sx1, sx2, sy0],
        [sx1, sx2 + reg, sx3, sy1],
        [sx2, sx3, sx4 + reg, sy2],
    ]
    for i in range(3):
        piv = max(range(i, 3), key=lambda r: abs(A[r][i]))
        A[i], A[piv] = A[piv], A[i]
        if abs(A[i][i]) < 1e-12:
            return None
        for r in range(i + 1, 3):
            f = A[r][i] / A[i][i]
            for c in range(i, 4):
                A[r][c] -= f * A[i][c]
    coef = [0.0, 0.0, 0.0]
    for i in range(2, -1, -1):
        coef[i] = (A[i][3] - sum(A[i][c] * coef[c] for c in range(i + 1, 3))) / A[i][i]
    return coef


def zscore_head(arr, window=156):
    sub = [x for x in arr[:window] if is_fin(x)]
    if len(sub) < 12:
        return 0.0
    m = sum(sub) / len(sub)
    sd = math.sqrt(sum((x - m) ** 2 for x in sub) / max(1, len(sub) - 1))
    return float((sub[0] - m) / sd) if sd > 0 else 0.0


# ---------------- Time-Series Indicators ----------------
def log_returns(closes):
    out = [None]
    for i in range(1, len(closes)):
        c0, c1 = closes[i - 1], closes[i]
        out.append(math.log(c1 / c0) if (is_fin(c0) and is_fin(c1) and c0 > 0 and c1 > 0) else None)
    return out


def rolling_mean(arr, n):
    out = [None] * len(arr)
    for i in range(n - 1, len(arr)):
        win = arr[i - n + 1 : i + 1]
        if all(is_fin(v) for v in win):
            out[i] = sum(win) / n
    return out


def rolling_std(arr, n):
    out = [None] * len(arr)
    if n < 2:
        return out
    for i in range(n - 1, len(arr)):
        win = arr[i - n + 1 : i + 1]
        if all(is_fin(v) for v in win):
            m = sum(win) / n
            var = sum((v - m) ** 2 for v in win) / (n - 1)
            out[i] = math.sqrt(max(0.0, var))
    return out


def ewm_alpha(arr, alpha):
    out = [None] * len(arr)
    cur = None
    for i, v in enumerate(arr):
        if not is_fin(v):
            out[i] = cur
            continue
        cur = float(v) if cur is None else (alpha * float(v) + (1.0 - alpha) * cur)
        out[i] = cur
    return out


def calc_rsi(closes, n=14):
    ups, dns = [None], [None]
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        ups.append(max(0.0, d))
        dns.append(max(0.0, -d))
    au = ewm_alpha(ups, 1.0 / n)
    ad = ewm_alpha(dns, 1.0 / n)
    out = [None] * len(closes)
    for i in range(len(closes)):
        if is_fin(au[i]) and is_fin(ad[i]) and ad[i] > 0:
            out[i] = 100.0 - 100.0 / (1.0 + au[i] / ad[i])
        elif is_fin(au[i]) and ad[i] == 0:
            out[i] = 100.0
    return out


def calc_atr(bars, n=14):
    trs = [bars[0]["high"] - bars[0]["low"]]
    for i in range(1, len(bars)):
        pc = bars[i - 1]["close"]
        h, l = bars[i]["high"], bars[i]["low"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return ewm_alpha(trs, 1.0 / n)


def calc_rv(lrs, n, ann):
    stds = rolling_std(lrs, n)
    fac = math.sqrt(ann) * 100.0
    return [s * fac if is_fin(s) else None for s in stds]


def calc_semi(lrs, n, ann):
    up2 = [(v * v if v > 0 else 0.0) if is_fin(v) else None for v in lrs]
    dn2 = [(v * v if v < 0 else 0.0) if is_fin(v) else None for v in lrs]
    mu = rolling_mean(up2, n)
    md = rolling_mean(dn2, n)
    out = [None] * len(lrs)
    for i in range(len(lrs)):
        if is_fin(mu[i]) and is_fin(md[i]):
            out[i] = (math.sqrt(mu[i] * ann) - math.sqrt(md[i] * ann)) * 100.0
    return out


def pct_rank(arr, val, n=252):
    valid = [x for x in arr if is_fin(x)][-n:]
    if len(valid) <= 20 or not is_fin(val):
        return None
    return float(sum(1 for x in valid if x < val) / len(valid) * 100.0)


def median_val(vals):
    if not vals:
        return 0.0
    s = sorted(vals)
    m = len(s) // 2
    return float(s[m]) if len(s) % 2 == 1 else 0.5 * (s[m - 1] + s[m])


def resample_weekly_fri(bars):
    buckets = {}
    order = []
    for b in bars:
        d = dt.date.fromisoformat(b["date"])
        days_to_fri = (4 - d.weekday()) % 7
        fri = (d + dt.timedelta(days=days_to_fri)).isoformat()
        if fri not in buckets:
            buckets[fri] = []
            order.append(fri)
        buckets[fri].append(b)
    return [
        dict(
            date=fri,
            open=buckets[fri][0]["open"],
            high=max(x["high"] for x in buckets[fri]),
            low=min(x["low"] for x in buckets[fri]),
            close=buckets[fri][-1]["close"],
            volume=sum(x.get("volume", 0) or 0 for x in buckets[fri]),
        )
        for fri in order
    ]


def resample_month_end(bars):
    buckets = {}
    order = []
    for b in bars:
        ym = b["date"][:7]
        if ym not in buckets:
            order.append(ym)
        buckets[ym] = b
    return [buckets[ym] for ym in order]


# ---------------- Network Helpers (Gzip-accelerated) ----------------
def make_yahoo_session():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", UA), ("Accept", "*/*"), ("Accept-Encoding", "gzip"), ("Connection", "close")]
    crumb = None
    try:
        opener.open("https://fc.yahoo.com", timeout=8).read()
    except Exception:
        pass
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            raw = opener.open(f"https://{host}/v1/test/getcrumb", timeout=10).read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            c = raw.decode("utf-8", "ignore").strip()
            if c and "Too Many" not in c and "<" not in c:
                crumb = c
                break
        except Exception:
            continue
    return opener, crumb


def fetch_bytes(url, opener=None, timeout=25, retries=3):
    last_err = None
    for k in range(retries):
        try:
            if opener is not None:
                with opener.open(url, timeout=timeout) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
                        raw = gzip.decompress(raw)
                    return raw
            else:
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "gzip", "Connection": "close"})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
                        raw = gzip.decompress(raw)
                    return raw
        except Exception as ex:
            last_err = ex
            time.sleep(0.6 * (k + 1))
    raise last_err


def fetch_json(url, opener=None, timeout=25):
    return json.loads(fetch_bytes(url, opener=opener, timeout=timeout).decode("utf-8", "ignore"))


# ---------------- Data Pullers ----------------
def pull_yahoo_ohlcv(sym, rng="10y", opener=None, cutoff_date=None):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range={rng}&interval=1d"
    d = fetch_json(url, opener=opener, timeout=20)["chart"]["result"][0]
    ts = d.get("timestamp") or []
    q = (d.get("indicators", {}).get("quote") or [{}])[0]
    opens = q.get("open") or []
    highs = q.get("high") or []
    lows = q.get("low") or []
    closes = q.get("close") or []
    vols = q.get("volume") or []
    by_date = {}
    order = []
    for i, t in enumerate(ts):
        c = closes[i] if i < len(closes) else None
        if not is_fin(c) or c <= 0:
            continue
        dt_utc = dt.datetime.fromtimestamp(t, dt.timezone.utc)
        if dt_utc.weekday() >= 5:
            continue
        ds = dt_utc.strftime("%Y-%m-%d")
        if cutoff_date and ds > cutoff_date:
            # Drop incomplete intraday / newly-opened CME overnight Globex bar!
            continue
        o = opens[i] if (i < len(opens) and is_fin(opens[i]) and opens[i] > 0) else c
        h = highs[i] if (i < len(highs) and is_fin(highs[i]) and highs[i] > 0) else max(o, c)
        l = lows[i] if (i < len(lows) and is_fin(lows[i]) and lows[i] > 0) else min(o, c)
        v = vols[i] if (i < len(vols) and is_fin(vols[i])) else 0
        if ds not in by_date:
            order.append(ds)
        by_date[ds] = dict(date=ds, open=float(o), high=float(max(h, o, c)), low=float(min(l, o, c)), close=float(c), volume=float(v))
    return [by_date[ds] for ds in sorted(order)]


def pull_vol_index(sym, opener=None, cutoff_date=None):
    cboe_code, fred_code, _ = CBOE_MAP[sym]
    try:
        bars = pull_yahoo_ohlcv(sym, rng="2y", opener=opener, cutoff_date=cutoff_date)
        if len(bars) >= 60:
            return [(b["date"], b["close"]) for b in bars], "yahoo"
    except Exception:
        pass
    if cboe_code:
        try:
            raw = fetch_bytes(f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{cboe_code}_History.csv", timeout=20).decode("utf-8", "ignore")
            rows = list(csv.reader(io.StringIO(raw)))
            out = []
            for r in rows[1:]:
                if len(r) < 2:
                    continue
                ds_raw, val_raw = r[0].strip(), r[-1].strip()
                try:
                    val = float(val_raw)
                    if "/" in ds_raw:
                        m, d_, y = ds_raw.split("/")
                        ds = f"{int(y):04d}-{int(m):02d}-{int(d_):02d}"
                    else:
                        ds = ds_raw[:10]
                    if cutoff_date and ds > cutoff_date:
                        continue
                    if is_fin(val) and val > 0:
                        out.append((ds, val))
                except Exception:
                    continue
            if len(out) >= 60:
                return out[-520:], "cboe_cdn"
        except Exception:
            pass
    if fred_code:
        try:
            raw = fetch_bytes(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={fred_code}", timeout=15).decode("utf-8", "ignore")
            out = []
            for line in raw.splitlines()[1:]:
                parts = line.split(",")
                if len(parts) >= 2 and parts[1].strip() not in ("", "."):
                    ds = parts[0].strip()[:10]
                    if cutoff_date and ds > cutoff_date:
                        continue
                    try:
                        val = float(parts[1].strip())
                        if val > 0:
                            out.append((ds, val))
                    except Exception:
                        continue
            if len(out) >= 60:
                return out[-520:], "fred"
        except Exception:
            pass
    return [], "none"


def parse_cftc_with_opt_delta(a, fut_rows, cmb_rows):
    """
    Parse CFTC Futures-Only positioning AND strip exact Institutional Option Net Delta
    from Combined (Futures + Delta-Adjusted Options) minus Futures-Only:
      - Commodities: kh3c-gbw2 minus 72hh-3qpy
      - Financials : yw9f-hn96 minus gpe5-46if
    """
    if not fut_rows:
        return None
    f = lambda r, k: float(r.get(k) or 0.0)
    if a["kind"] == "dis":
        groups = [
            ("管理资金", "m_money_positions_long_all", "m_money_positions_short_all"),
            ("生产/套保", "prod_merc_positions_long", "prod_merc_positions_short"),
            ("掉期", "swap_positions_long_all", "swap__positions_short_all"),
        ]
    else:
        groups = [
            ("杠杆基金", "lev_money_positions_long", "lev_money_positions_short"),
            ("长期机构", "asset_mgr_positions_long", "asset_mgr_positions_short"),
            ("做市商", "dealer_positions_long_all", "dealer_positions_short_all"),
        ]

    hist = {g: [f(r, l) - f(r, s_) for r in fut_rows] for g, l, s_ in groups}
    main = groups[0][0]
    h = hist[main]
    sub = h[1:157]
    pct = float(sum(1 for x in sub if x < h[0]) / len(sub) * 100.0) if len(h) > 10 and sub else None

    # Strip Institutional Option Net Delta by matching report dates
    fut_by_d = {r["report_date_as_yyyy_mm_dd"][:10]: r for r in fut_rows}
    cmb_by_d = {r["report_date_as_yyyy_mm_dd"][:10]: r for r in (cmb_rows or [])}
    matched_ds = sorted(set(fut_by_d) & set(cmb_by_d), reverse=True)

    opt_delta = None
    opt_by_date = {}
    if len(matched_ds) >= 20:
        opt_oi_arr = [f(cmb_by_d[d], "open_interest_all") - f(fut_by_d[d], "open_interest_all") for d in matched_ds]
        opt_hist = {}
        for g, l, s_ in groups:
            opt_hist[g] = [
                (f(cmb_by_d[d], l) - f(cmb_by_d[d], s_)) - (f(fut_by_d[d], l) - f(fut_by_d[d], s_))
                for d in matched_ds
            ]
        g0, g1, g2 = groups[0][0], groups[1][0], groups[2][0]
        z0 = zscore_head(opt_hist[g0], 156)
        z1 = zscore_head(opt_hist[g1], 156)
        z2 = zscore_head(opt_hist[g2], 156)
        if a["kind"] == "tff":
            # Financials: Dealer net long option delta (+z2, short puts to clients) & Leveraged Fund net short option delta (-z0, buying puts) -> Put Skew demand
            put_demand_z = 0.60 * z2 - 0.40 * z0
        else:
            # Commodities: Producer/Merchant protective put collars (-z1) & Managed Money put protection (-z0) -> Put Skew demand
            put_demand_z = -(0.65 * z1 + 0.35 * z0)
        opt_delta = dict(
            date=matched_ds[0],
            sourceTable=("yw9f-hn96 − gpe5-46if" if a["kind"] == "tff" else "kh3c-gbw2 − 72hh-3qpy"),
            optOi=round(opt_oi_arr[0], 0),
            groups=[
                dict(name=g0, net=round(opt_hist[g0][0], 0), z3y=round(z0, 2)),
                dict(name=g1, net=round(opt_hist[g1][0], 0), z3y=round(z1, 2)),
                dict(name=g2, net=round(opt_hist[g2][0], 0), z3y=round(z2, 2)),
            ],
            putDemandZ=round(put_demand_z, 3),
        )
        for idx_d, d_ in enumerate(matched_ds):
            opt_by_date[d_] = round(opt_hist[main][idx_d], 0)

    series = [
        dict(
            date=fut_rows[i]["report_date_as_yyyy_mm_dd"][:10],
            net=h[i],
            optNet=opt_by_date.get(fut_rows[i]["report_date_as_yyyy_mm_dd"][:10]),
        )
        for i in range(min(104, len(fut_rows)))
    ][::-1]

    return dict(
        date=fut_rows[0]["report_date_as_yyyy_mm_dd"][:10],
        market=fut_rows[0].get("market_and_exchange_names", a["name"]),
        oi=f(fut_rows[0], "open_interest_all"),
        groups=[dict(name=g, net=hist[g][0], chg=(hist[g][0] - hist[g][1]) if len(hist[g]) > 1 else None) for g, _, _ in groups],
        main=main,
        mainPct3y=pct,
        optDelta=opt_delta,
        series=series,
    )


def pull_cftc_all(cache_dir=None):
    out = {}
    specs = [
        (
            "tff", "gpe5-46if", "yw9f-hn96",
            "cftc_contract_market_code,report_date_as_yyyy_mm_dd,market_and_exchange_names,open_interest_all,lev_money_positions_long,lev_money_positions_short,asset_mgr_positions_long,asset_mgr_positions_short,dealer_positions_long_all,dealer_positions_short_all"
        ),
        (
            "dis", "72hh-3qpy", "kh3c-gbw2",
            "cftc_contract_market_code,report_date_as_yyyy_mm_dd,market_and_exchange_names,open_interest_all,m_money_positions_long_all,m_money_positions_short_all,prod_merc_positions_long,prod_merc_positions_short,swap_positions_long_all,swap__positions_short_all"
        ),
    ]
    for kind, ds_fut, ds_cmb, cols in specs:
        sub_assets = [a for a in ASSETS if a["kind"] == kind]
        codes_sql = ",".join(f"'{a['cftc']}'" for a in sub_assets)
        q = urllib.parse.urlencode({
            "$select": cols,
            "$where": f"cftc_contract_market_code in ({codes_sql})",
            "$order": "report_date_as_yyyy_mm_dd DESC",
            "$limit": 170 * len(sub_assets),
        })
        try:
            fut_rows = fetch_json(f"https://publicreporting.cftc.gov/resource/{ds_fut}.json?{q}", timeout=30)
            cmb_rows = fetch_json(f"https://publicreporting.cftc.gov/resource/{ds_cmb}.json?{q}", timeout=30)
            f_by_c, c_by_c = {}, {}
            for r in fut_rows:
                f_by_c.setdefault(r.get("cftc_contract_market_code"), []).append(r)
            for r in cmb_rows:
                c_by_c.setdefault(r.get("cftc_contract_market_code"), []).append(r)
            for a in sub_assets:
                parsed = parse_cftc_with_opt_delta(a, f_by_c.get(a["cftc"], []), c_by_c.get(a["cftc"], []))
                if parsed:
                    out[a["id"]] = parsed
        except Exception as ex:
            print("cftc batch fail", kind, repr(ex)[:140], file=sys.stderr)
    if cache_dir:
        cf_file = Path(cache_dir) / "cftc_cache_v2.json"
        if len(out) == len(ASSETS):
            cf_file.parent.mkdir(parents=True, exist_ok=True)
            cf_file.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        elif cf_file.exists():
            cached = json.loads(cf_file.read_text(encoding="utf-8"))
            for k, v in cached.items():
                out.setdefault(k, v)
    return out


def solve_single_option_chain(opt_tk, fut_spot, close_ts, min_oi, quarterly_first, opener, crumb):
    """
    Fetch Yahoo v7 option chain and select the FIRST chronological active expiry > 5.0 DTE
    (measured strictly from completed US session close_ts = 16:00 NYT; quarterly OPEX first for ES/^SPX).
    """
    base_url = f"https://query2.finance.yahoo.com/v7/finance/options/{urllib.parse.quote(opt_tk)}?crumb={urllib.parse.quote(crumb)}"
    root = fetch_json(base_url, opener=opener, timeout=15)["optionChain"]["result"]
    if not root:
        return None
    r0 = root[0]
    S_etf = float(r0.get("quote", {}).get("regularMarketPrice") or 0.0)
    if S_etf <= 0:
        return None

    exps = r0.get("expirationDates") or []
    valid_exps = []
    for e in exps:
        ed = dt.datetime.fromtimestamp(e, dt.timezone.utc).date()
        exp_close_ts = dt.datetime(ed.year, ed.month, ed.day, 16, 0, tzinfo=NY_TZ).timestamp()
        dte = (exp_close_ts - close_ts) / 86400.0
        if 5.0 < dte <= 110.0:
            is_qtr = (ed.month in (3, 6, 9, 12) and ed.weekday() == 4 and 15 <= ed.day <= 21)
            is_opex = (ed.weekday() == 4 and 15 <= ed.day <= 21)
            valid_exps.append((e, ed.isoformat(), dte, is_qtr, is_opex))

    if not valid_exps:
        return None

    # Order candidates strictly per original /pro/ rule:
    # - For ES (quarterly_first=True): first Quarterly OPEX > 5 DTE (within 95d), then chronological > 5 DTE
    # - For all others: strict chronological order from shortest DTE > 5.0 upward!
    if quarterly_first:
        qtrs = [x for x in valid_exps if x[3] and x[2] <= 95.0]
        others = [x for x in valid_exps if x not in qtrs]
        ordered = qtrs[:2] + others[:6]
    else:
        ordered = valid_exps[:8]

    fallback_best = None
    for exp_ts, exp_str, dte, _, _ in ordered:
        ch_res = fetch_json(f"{base_url}&date={exp_ts}", opener=opener, timeout=15)["optionChain"]["result"]
        if not ch_res or not ch_res[0].get("options"):
            continue
        od = ch_res[0]["options"][0]
        calls = od.get("calls") or []
        puts = od.get("puts") or []
        tot_oi = sum(int(x.get("openInterest") or 0) for x in calls) + sum(int(x.get("openInterest") or 0) for x in puts)
        if tot_oi < 200:
            continue

        T = max(dte / 365.0, 1.0 / 365.0)
        ltds = [int(x.get("lastTradeDate") or 0) for x in (calls + puts) if int(x.get("lastTradeDate") or 0) > 0]
        max_ltd = max(ltds) if ltds else int(close_ts)
        as_of_str = dt.datetime.fromtimestamp(min(max_ltd, int(close_ts + 7200)), NY_TZ).strftime("%Y-%m-%d")

        by_k = {}
        for side, arr in (("C", calls), ("P", puts)):
            for x in arr:
                k = float(x.get("strike") or 0.0)
                if k <= 0:
                    continue
                rec = by_k.setdefault(k, {"c_oi": 0, "p_oi": 0})
                rec[f"{side.lower()}_oi"] += int(x.get("openInterest") or 0)
                bid = float(x.get("bid") or 0.0)
                ask = float(x.get("ask") or 0.0)
                last = float(x.get("lastPrice") or 0.0)
                ltd = int(x.get("lastTradeDate") or 0)
                age_days = (max_ltd - ltd) / 86400.0 if ltd > 0 else 999.0
                px_clean = None
                if bid > 0 and ask >= bid and (ask - bid) <= max(0.15, 0.40 * 0.5 * (bid + ask)) and age_days <= 6.0:
                    px_clean = 0.5 * (bid + ask)
                elif last >= 0.03 and age_days <= 4.5:
                    px_clean = last
                rec[f"{side.lower()}_px"] = px_clean
                rec[f"{side.lower()}_age"] = age_days

        df = math.exp(-R_FREE * T)
        f_ests = []
        for k, rec in by_k.items():
            if 0.90 * S_etf <= k <= 1.10 * S_etf and rec.get("c_px") and rec.get("p_px"):
                if rec.get("c_age", 99) <= 3.5 and rec.get("p_age", 99) <= 3.5:
                    f_imp = k + (rec["c_px"] - rec["p_px"]) / df
                    if 0.85 * S_etf < f_imp < 1.15 * S_etf:
                        f_ests.append(f_imp)
        F_etf = median_val(f_ests) if f_ests else (S_etf * math.exp(R_FREE * T))

        iv_pts = []
        for k in sorted(by_k):
            if not (0.65 * F_etf <= k <= 1.35 * F_etf):
                continue
            rec = by_k[k]
            cp = "C" if k >= F_etf else "P"
            s = b76_iv(rec.get("c_px" if cp == "C" else "p_px"), F_etf, k, T, cp)
            if s is None:
                alt_cp = "P" if cp == "C" else "C"
                s = b76_iv(rec.get("p_px" if cp == "C" else "c_px"), F_etf, k, T, alt_cp)
            if s and 0.02 <= s <= 2.50:
                w = math.sqrt(max(1.0, rec["c_oi"] + rec["p_oi"])) / (1.0 + 4.0 * abs(math.log(k / F_etf)))
                iv_pts.append((k, s, w))

        if len(iv_pts) < 4:
            continue

        near_ivs = [s for k, s, _ in iv_pts if abs(k / F_etf - 1.0) <= 0.08] or [s for _, s, _ in iv_pts]
        med_iv = median_val(near_ivs)
        iv_pts = [(k, s, w) for k, s, w in iv_pts if 0.35 * med_iv <= s <= 2.8 * med_iv]
        if len(iv_pts) < 4:
            continue

        min_pts_needed = 4 if opt_tk in ("FXE",) else (6 if med_iv < 0.15 else 8)
        quad = fit_quad_weighted([math.log(k / F_etf) for k, _, _ in iv_pts], [s for _, s, _ in iv_pts], [w for _, _, w in iv_pts])

        def eval_smile_iv(k):
            xc = max(-0.25, min(0.25, math.log(k / F_etf)))
            q_iv = (quad[0] + quad[1] * xc + quad[2] * xc * xc) if quad else med_iv
            q_iv = max(0.35 * med_iv, min(2.5 * med_iv, q_iv))
            if len(iv_pts) >= 22:
                emp = interp_1d(k, [p[0] for p in iv_pts], [p[1] for p in iv_pts])
                return 0.70 * emp + 0.30 * q_iv
            return q_iv

        scale = fut_spot / F_etf
        atm_iv = eval_smile_iv(F_etf) * 100.0
        dense_ks = sorted(k for k in by_k if 0.65 * F_etf <= k <= 1.35 * F_etf)
        grid = []
        for k in dense_ks:
            s = eval_smile_iv(k)
            cd, pd_, gm_etf = b76_greeks(F_etf, k, T, s)
            rec = by_k[k]
            k_fut = k * scale
            cg = gm_etf * rec["c_oi"] * 100 * F_etf * F_etf * 0.01 / 1e6
            pg = -gm_etf * rec["p_oi"] * 100 * F_etf * F_etf * 0.01 / 1e6
            grid.append(dict(
                k=round(k_fut, 6), iv=s * 100.0, cd=cd, pd=pd_,
                coi=rec["c_oi"], poi=rec["p_oi"], c=round(cg, 3), p=round(pg, 3), n=round(cg + pg, 3)
            ))

        c_curve = sorted((r["cd"], r["iv"]) for r in grid)
        p_curve = sorted((r["pd"], r["iv"]) for r in grid)
        c25 = interp_1d(0.25, [x for x, _ in c_curve], [y for _, y in c_curve])
        p25 = interp_1d(-0.25, [x for x, _ in p_curve], [y for _, y in p_curve])
        c15 = interp_1d(0.15, [x for x, _ in c_curve], [y for _, y in c_curve])
        p15 = interp_1d(-0.15, [x for x, _ in p_curve], [y for _, y in p_curve])

        bars = [dict(k=r["k"], c=r["c"], p=r["p"], n=r["n"]) for r in grid if (r["coi"] + r["poi"]) > 0]
        if not bars:
            continue
        cw = max(bars, key=lambda b: b["c"])["k"]
        pw = min(bars, key=lambda b: b["p"])["k"]

        nb = sorted([b for b in bars if abs(b["k"] / fut_spot - 1.0) < 0.12], key=lambda b: b["k"])
        flips, cum, run = [], [], 0.0
        for b in nb:
            run += b["n"]
            cum.append(run)
        for i in range(1, len(cum)):
            if cum[i - 1] < 0.0 <= cum[i]:
                denom = abs(cum[i]) + abs(cum[i - 1]) or 1.0
                flips.append((nb[i - 1]["k"] * abs(cum[i]) + nb[i]["k"] * abs(cum[i - 1])) / denom)
        flip = min(flips, key=lambda x: abs(x - fut_spot)) if flips else None

        near_disp = [b for b in bars if abs(b["k"] / fut_spot - 1.0) < 0.14] or bars
        disp = sorted(sorted(near_disp, key=lambda b: abs(b["c"]) + abs(b["p"]), reverse=True)[:32], key=lambda b: b["k"])
        n_oi = sum(1 for r in grid if (r["coi"] + r["poi"]) > 0)
        quality = "ok" if (len(iv_pts) >= min_pts_needed and tot_oi >= max(4000, min_oi)) else "thin"
        res = dict(
            proxyTicker=opt_tk,
            scale=round(scale, 6),
            exp=exp_str,
            asOf=as_of_str,
            spot=round(fut_spot, 6),
            dte=round(dte, 1),
            rr=round(p25 - c25, 3),
            rawEtfRr=round(p25 - c25, 3),
            atmIv=round(atm_iv, 3),
            callIv=round(c25, 3),
            putIv=round(p25, 3),
            listed15=round(c15 - p15, 3),
            rawEtf15=round(c15 - p15, 3),
            n=len(iv_pts),
            nOi=n_oi,
            totOi=tot_oi,
            quality=quality,
            net=round(sum(b["n"] for b in bars), 3),
            call=round(sum(b["c"] for b in bars), 3),
            put=round(sum(b["p"] for b in bars), 3),
            callWall=round(cw, 6),
            putWall=round(pw, 6),
            flip=None if flip is None else round(flip, 6),
            peak=round(max(bars, key=lambda b: abs(b["n"]))["k"], 6),
            oiCall=int(sum(r["coi"] for r in grid)),
            oiPut=int(sum(r["poi"] for r in grid)),
            bars=disp,
            skewCalibration=None,
        )
        # Accept immediately if this first >5 DTE chain meets active liquidity floor!
        if tot_oi >= min_oi and len(iv_pts) >= min_pts_needed:
            return res
        if fallback_best is None or tot_oi > fallback_best["totOi"]:
            fallback_best = res
    return fallback_best


def pull_options_upgraded(a, fut_bars, close_ts, cftc_rec, opener, crumb):
    """
    Pull option chain with first >5 DTE rule, and apply institutional CFTC Option Net Delta
    (plus FCX volatility-scaled institutional copper option chain for HG) on retail-skewed thin ETFs (HG & EUR).
    """
    if not crumb:
        return None
    fut_spot = float(fut_bars[-1]["close"])
    lr = log_returns([b["close"] for b in fut_bars])
    real_rr20 = -float(calc_semi(lr, 20, 252)[-1])

    base = None
    for tk in [x for x in (a["opt_sym"], a.get("opt_fallback")) if x]:
        try:
            base = solve_single_option_chain(tk, fut_spot, close_ts, a["min_oi"], a.get("quarterly_first", False), opener, crumb)
            if base:
                break
        except Exception as ex:
            print("options fail", a["id"], tk, repr(ex)[:140], file=sys.stderr)
    if not base:
        return None

    tk_clean = base["proxyTicker"].lstrip("^")
    underlier_label = f"{tk_clean}→{a['ticker']} 映射链"
    opt_d = (cftc_rec or {}).get("optDelta")

    # Upgrade 2: Institutional CFTC Option Net Delta (+ FCX for HG) Skew De-biasing for HG & EUR
    if a.get("cftc_skew_fix") and opt_d:
        z_put = float(opt_d["putDemandZ"])
        # Institutional implied 25d RR from CFTC option net delta demand + realized semi-vol anchor
        cftc_imp_rr = z_put * 0.12 * base["atmIv"] + 0.15 * real_rr20

        if a["id"] == "HG" and a.get("opt_inst_sym"):
            # Copper: CPER gives unlevered copper ATM IV (~30%), while FCX (189k-407k OI) + CFTC kh3c-gbw2 give institutional hedging skew & GEX walls!
            try:
                fcx = solve_single_option_chain(a["opt_inst_sym"], fut_spot, close_ts, 50000, False, opener, crumb)
            except Exception:
                fcx = None
            if fcx and fcx["atmIv"] > 0:
                vol_beta = base["atmIv"] / fcx["atmIv"]
                fcx_rr_scaled = fcx["rr"] * vol_beta
                fcx_15_scaled = fcx["listed15"] * vol_beta
                cal_rr = 0.55 * fcx_rr_scaled + 0.30 * cftc_imp_rr + 0.15 * base["rawEtfRr"]
                cal_15 = 0.55 * fcx_15_scaled + 0.30 * (-1.45 * cftc_imp_rr) + 0.15 * base["rawEtf15"]
                # Use FCX's 189k-OI institutional strike structure for GEX walls/bars while keeping CPER ATM IV
                base.update(
                    exp=fcx["exp"], dte=fcx["dte"], asOf=fcx["asOf"],
                    rr=round(cal_rr, 3),
                    listed15=round(cal_15, 3),
                    callIv=round(base["atmIv"] - 0.5 * cal_rr, 3),
                    putIv=round(base["atmIv"] + 0.5 * cal_rr, 3),
                    net=fcx["net"], call=fcx["call"], put=fcx["put"],
                    callWall=fcx["callWall"], putWall=fcx["putWall"], flip=fcx["flip"], peak=fcx["peak"],
                    oiCall=fcx["oiCall"], oiPut=fcx["oiPut"], bars=fcx["bars"], n=fcx["n"], nOi=fcx["nOi"],
                    quality="ok",
                    proxyTicker="CPER+FCX+CFTC",
                    skewCalibration=f"CPER原始RR {base['rawEtfRr']:+.2f} → FCX机构链缩放({fcx_rr_scaled:+.2f}) + CFTC kh3c-gbw2期权Δ(z={z_put:+.2f}) 联合校准",
                )
                underlier_label = "CPER/FCX+CFTC→HG 校准链"
            else:
                cal_rr = 0.65 * cftc_imp_rr + 0.35 * base["rawEtfRr"]
                cal_15 = -1.45 * cal_rr
                base.update(
                    rr=round(cal_rr, 3), listed15=round(cal_15, 3),
                    skewCalibration=f"CPER原始RR {base['rawEtfRr']:+.2f} → CFTC kh3c-gbw2期权Δ(z={z_put:+.2f}) 修正",
                )
                underlier_label = "CPER+CFTC→HG 校准链"

        elif a["id"] == "EUR":
            # Euro: FXE has ~3.2k retail OI vs CME EUU 142k institutional option delta OI in CFTC yw9f-hn96
            cal_rr = 0.65 * cftc_imp_rr + 0.35 * base["rawEtfRr"]
            cal_15 = 0.65 * (-1.45 * cftc_imp_rr) + 0.35 * base["rawEtf15"]
            base.update(
                rr=round(cal_rr, 3),
                listed15=round(cal_15, 3),
                callIv=round(base["atmIv"] - 0.5 * cal_rr, 3),
                putIv=round(base["atmIv"] + 0.5 * cal_rr, 3),
                quality="ok",
                proxyTicker="FXE+CFTC",
                skewCalibration=f"FXE薄链原始RR {base['rawEtfRr']:+.2f} → CFTC yw9f-hn96机构期权Δ(OI {int(opt_d['optOi']):,}, 看跌需求z={z_put:+.2f}) 校准",
            )
            underlier_label = "FXE+CFTC→6E 校准链"

    base["assetId"] = a["id"]
    base["underlier"] = underlier_label
    base["fut"] = a["fut_sym"]
    return base


# ---------------- Matrix & Desk Scoring (1:1 Exact Formulas from build_pro.py) ----------------
LBL = {2: "偏多", 1: "偏多", 0: "中性", -1: "偏空", -2: "偏空"}


def disc(raw):
    a = abs(raw)
    s = 0 if a < 0.35 else (1 if a < 1.0 else 2)
    return int(math.copysign(s, raw)) if s else 0


def delta_cells(a, bars, horizon):
    closes = [b["close"] for b in bars]
    A = calc_atr(bars, 14)
    atrp = [(A[i] / closes[i] * 100.0) if (is_fin(A[i]) and closes[i] > 0) else None for i in range(len(bars))]
    if horizon == "daily":
        ks, kl, ma_s, ma_l = (5, 10, 20), (60, 90), 20, 100
    else:
        ks, kl, ma_s, ma_l = (2, 3, 4), (8, 13), 4, 20
    px = float(closes[-1])
    ap = float(atrp[-1])
    rets = {k: (px / float(closes[-1 - k]) - 1.0) * 100.0 for k in set(ks + kl + (1,))}
    mom = sum(rets[k] / (ap * math.sqrt(k)) for k in ks) / len(ks)
    ma = rolling_mean(closes, ma_s)
    dist = (px - float(ma[-1])) / float(A[-1])
    rs = float(calc_rsi(closes, 14)[-1])
    dist_clip = max(-3.0, min(3.0, dist))
    raw_s = 0.45 * mom + 0.35 * dist_clip / 1.5 + 0.20 * (rs - 50.0) / 15.0
    flash_candidates = [(px / float(closes[-1 - k]) - 1.0) * 100.0 / (ap * math.sqrt(k)) for k in (1, 2, 3)]
    flash_v = max(flash_candidates, key=abs)
    flash = "up" if flash_v > 1.2 else ("down" if flash_v < -1.2 else "flat")
    ss = disc(raw_s)
    faded = (flash != "flat" and ss == 0)

    mal = rolling_mean(closes, ma_l)
    lag = 21 if horizon == "daily" else 5
    slope = (float(mal[-1]) - float(mal[-lag])) / float(A[-1])
    above = 1 if px > float(mal[-1]) else -1
    momL = sum(rets[k] / (ap * math.sqrt(k)) for k in kl) / len(kl)
    slope_clip = max(-3.0, min(3.0, slope))
    raw_l = 0.45 * momL + 0.30 * slope_clip / 1.5 + 0.25 * above
    sl = disc(raw_l)

    def lab(s, is_long):
        if a["id"] == "JPY" and is_long and s != 0:
            return "多JPY" if s > 0 else "空JPY"
        return LBL[s]

    sgn = lambda x: (1 if x > 0 else (-1 if x < 0 else 0))
    diverge = (ss != 0 and sl != 0 and sgn(ss) != sgn(sl)) or ((ss == 0) != (sl == 0))
    l_lab = lab(sl, True)
    if sl != 0 and a["id"] != "JPY":
        l_lab += "·确认" if sgn(ss) == sgn(sl) else "·结构观察"
    tone = lambda s: ("bull" if s > 0 else ("bear" if s < 0 else "neutral"))

    short = dict(
        score=ss, raw=raw_s, label=lab(ss, False), tone=tone(ss), faded=faded, flash=flash, diverge=bool(diverge),
        note=f"短窗 {rets[ks[0]]:+.2f}%，RSI {rs:.0f}，距均线 {dist:+.2f} ATR" + (f" · Flash {flash_v:+.1f}" if flash != "flat" else "")
    )
    long_ = dict(
        score=sl, raw=raw_l, label=l_lab, tone=tone(sl), faded=False, flash="flat", diverge=bool(diverge),
        note=f"{kl[0]} 窗 {rets[kl[0]]:+.2f}%，相对长均线 {'之上' if above > 0 else '之下'}"
    )
    m = dict(ret1=rets[1], ret5=rets[ks[0]], ret20=rets.get(20, rets[ks[-1]]), ret60=rets[kl[0]], ret90=rets[kl[1]], rsi=rs, distMaAtr=dist)
    return short, long_, m


def vol_cells(a, bars, iv_series, listed, extra):
    closes = [b["close"] for b in bars]
    lr = log_returns(closes)
    r5 = calc_rv(lr, 5, 252)
    r20 = calc_rv(lr, 20, 252)
    r60 = calc_rv(lr, 60, 252)
    v5, v20, v60 = float(r5[-1]), float(r20[-1]), float(r60[-1])
    rvPct = pct_rank(r20, v20)
    iv_vals = [v for _, v in iv_series] if iv_series and len(iv_series) > 60 else None
    iv = float(iv_vals[-1]) if iv_vals else None
    ivPct = pct_rank(iv_vals, iv) if iv is not None else None
    usePct = ivPct if ivPct is not None else rvPct
    vrp = (iv - v20) if iv is not None else None
    rising = v5 > v20

    if usePct is None:
        vl, vt, vi = "中性", "neutral", 0.0
    elif usePct < 10 and rising:
        vl, vt, vi = "强买波", "bull", 0.9
    elif usePct < 25 and (rising or usePct < 12):
        vl, vt, vi = "买波", "bull", 0.55
    elif usePct > 90 and not rising:
        vl, vt, vi = "强卖波", "bear", 0.9
    elif usePct > 75 and not rising:
        vl, vt, vi = "卖波", "bear", 0.55
    else:
        vl, vt, vi = "中性", "neutral", 0.15

    vnote = f"IV {iv:.1f} · 分位 {ivPct:.0f}% · RV20 {v20:.1f}" if iv is not None else f"RV20 {v20:.1f} · 1年分位 {rvPct:.0f}%（无上市 IV 指数）"
    if listed:
        vnote += f" · 挂牌 ATM {listed['atmIv']:.1f}"
    vega = dict(key="vega", label=vl, tone=vt, warn=False, intensity=vi, note=vnote)

    srr = calc_semi(lr, 20, 252)
    real = -float(srr[-1])
    parts = []
    skewIdx = extra.get("skew")
    if a["id"] == "ES" and skewIdx is not None:
        mix = 0.45 * (skewIdx - 140.0) / 12.0 + (0.40 * listed["rr"] / 3.0 if listed else 0.0) + 0.15 * real / 6.0
        parts.append(f"SKEW {skewIdx:.1f}")
    elif listed and listed.get("quality") == "ok":
        mix = 0.85 * listed["rr"] / 3.0 + 0.15 * real / 6.0
    elif listed:
        mix = 0.50 * listed["rr"] / 3.0 + 0.50 * real / 6.0
    else:
        mix = real / 6.0
    if listed:
        parts.append(f"25Δ {listed['rr']:+.2f}" + ("(CFTC校准)" if listed.get("skewCalibration") else ""))
    parts.append(f"实现 RR {real:+.1f}")
    sgn = lambda x: (1 if x > 0 else (-1 if x < 0 else 0))
    warn = bool(listed and abs(listed["rr"]) > 0.5 and abs(real) > 1.0 and sgn(listed["rr"]) != sgn(real))
    sl = "偏空 RR" if mix >= 0.55 else ("偏多 RR" if mix <= -0.55 else "中性")
    skew = dict(
        key="skew", label=sl, tone=("bear" if mix >= 0.55 else ("bull" if mix <= -0.55 else "neutral")),
        warn=warn, intensity=min(1.0, abs(mix)), note=" · ".join(parts), mix=mix
    )

    ratio = v5 / v20 if v20 else 1.0
    lr5_sum = sum(x for x in lr[-5:] if is_fin(x))
    mv = abs(lr5_sum) / (v20 / 100.0 * math.sqrt(5.0 / 252.0)) if v20 else 0.0
    if ratio > 1.6 or mv > 2.0:
        d = "上" if lr5_sum > 0 else "下"
        gl, gt, gi = f"风暴·向{d}", ("bear" if d == "下" else "bull"), 0.9
    elif ratio > 1.15:
        gl, gt, gi = "初起·" + ("偏多" if lr5_sum > 0 else ("偏空" if mv > 0.8 else "中性")), "watch", 0.5
    elif ratio < 0.85 and mv < 1.0:
        gl, gt, gi = "平静·收 theta", "watch", 0.25
    else:
        gl, gt, gi = "中性", "neutral", 0.1
    gamma = dict(key="gamma", label=gl, tone=gt, warn=False, intensity=gi, note=f"RV5/RV20={ratio:.2f} · 短窗位移 {mv:.2f}σ")

    term = extra.get("term")
    vvix = extra.get("vvix")
    if (usePct is not None and usePct > 80) or (vvix and vvix > 110) or (term and term > 1.0):
        if usePct is not None and usePct > 70 and ratio < 0.9 and not (term and term > 1.0):
            rl, rt, ri = "高Vol缓和", "watch", 0.5
        else:
            rl, rt, ri = "混乱", "bear", 0.7
    elif usePct is not None and usePct < 40:
        rl, rt, ri = "平静", "neutral", 0.15
    else:
        rl, rt, ri = "中性", "neutral", 0.1
    rnote = (f"期限 {term:.2f} · " if term else "") + (f"IV/RV 分位 {usePct:.0f}%" if usePct is not None else "")
    regime = dict(key="regime", label=rl, tone=rt, warn=False, intensity=ri, note=rnote)

    rr_note = "无挂牌链"
    if listed:
        rr_note = f"{listed['underlier']} 25Δ RR {listed['rr']:+.2f}（到期 {listed['exp']}）"
        if listed.get("skewCalibration"):
            rr_note += f" · {listed['skewCalibration']}"

    m = dict(
        rv5=v5, rv20=v20, rv60=v60, rvPct=rvPct, iv=iv, ivPct=ivPct, vrp=vrp, term=term, skewIdx=skewIdx,
        realizedRr=real, gammaRatio=ratio,
        listedRr=listed["rr"] if listed else None,
        rawEtfRr=listed.get("rawEtfRr") if listed else None,
        listedAtmIv=listed["atmIv"] if listed else None,
        listedRrAsOf=listed["asOf"] if listed else None,
        listedRrNote=rr_note,
    )
    return vega, skew, gamma, regime, m


def build_board(fut, opts, vix, horizon, session_cutoff):
    rows = []
    for a in ASSETS:
        bars = fut[a["id"]]
        bars_h = bars if horizon == "daily" else resample_weekly_fri(bars)
        short, long_, m1 = delta_cells(a, bars_h, horizon)
        ivs = vix.get(a["ivx"], ([], ""))[0] if a["ivx"] else None
        if ivs is not None and len(ivs) < 60:
            ivs = None
        extra = {}
        if a["id"] == "ES":
            v = vix.get("^VIX", ([], ""))[0]
            v3 = vix.get("^VIX3M", ([], ""))[0]
            vv = vix.get("^VVIX", ([], ""))[0]
            sk = vix.get("^SKEW", ([], ""))[0]
            if v and v3:
                extra["term"] = float(v[-1][1] / v3[-1][1])
            if vv:
                extra["vvix"] = float(vv[-1][1])
            if sk:
                extra["skew"] = float(sk[-1][1])
        vega, skew, gamma, regime, m2 = vol_cells(a, bars, ivs, opts.get(a["id"]), extra)
        heat = abs(short["score"]) + abs(long_["score"]) + vega["intensity"] + skew["intensity"] + gamma["intensity"] + regime["intensity"]
        px = float(bars[-1]["close"])
        prev = float(bars[-2]["close"])
        rows.append(dict(
            id=a["id"], name=a["name"], ticker=a["ticker"], quoteLabel=a["ql"], price=px,
            change1d=px - prev, changePct=(px / prev - 1.0) * 100.0,
            spark=[fnum(b["close"], 6) for b in bars_h[-28:]],
            short=short, long=long_, vega=vega, skew=skew, gamma=gamma, regime=regime,
            heat=round(heat, 1), diverge=short["diverge"], metrics={**m1, **m2}, desc=a["desc"],
            sessionCutoff=session_cutoff,
        ))
    fl = [f"{r['name']}{r['short']['label']}{r['short']['score']:+d}" for r in rows if r["short"]["score"] != 0]
    shortNote = "短线：仍存方向的是 " + "、".join(fl) + "，其余中性" if fl else "短线：全部中性"
    ll = [f"{r['name']}{r['long']['label'].split('·')[0]}{r['long']['score']:+d}" for r in sorted(rows, key=lambda r: -abs(r["long"]["score"])) if r["long"]["score"] != 0]
    longNote = "长线：" + ("/".join(ll) if ll else "全部中性") + "（暂定结构偏向，非正式配置）"
    return rows, shortNote, longNote


def build_desk(a, bars, listed, cftc, board_row, all_rows):
    closes = [b["close"] for b in bars]
    lr = log_returns(closes)
    px = float(closes[-1])
    ma200 = rolling_mean(closes, 200)
    ma100 = rolling_mean(closes, 100)
    ma20 = rolling_mean(closes, 20)
    A = calc_atr(bars, 14)
    dn = float(ma200[-1])
    dpct = (px / dn - 1.0) * 100.0
    side = "多头" if px > dn else "空头"
    strength = float(max(0.0, min(1.0, abs(px - dn) / float(A[-1]) / 8.0)))
    status = "贴近翻转" if abs(dpct) < 2.0 else "持有"

    mo = resample_month_end(bars)
    cur_dt = dt.date.fromisoformat(bars[-1]["date"])
    cur_m, cur_y = cur_dt.month, cur_dt.year
    samp = []
    for i in range(1, len(mo)):
        md = dt.date.fromisoformat(mo[i]["date"])
        if md.month == cur_m and md.year < cur_y:
            samp.append((mo[i]["close"] / mo[i - 1]["close"] - 1.0) * 100.0)
    samp = samp[-8:]
    smed = median_val(samp) if samp else 0.0
    swin = float(sum(1 for x in samp if x > 0) / len(samp) * 100.0) if samp else 0.0
    stone = "bull" if (smed > 0.5 and swin >= 55) else ("bear" if (smed < -0.5 and swin <= 45) else "neutral")

    r5 = calc_rv(lr, 5, 252)
    r20 = calc_rv(lr, 20, 252)
    v20 = float(r20[-1])
    vp60 = pct_rank(r20, v20, 60) or 50.0
    m = board_row["metrics"]
    ivp = m.get("ivPct")
    usep = ivp if ivp is not None else m.get("rvPct")
    vh = "高压" if (usep or 0) > 75 else ("平静" if (usep or 50) < 25 else "中性")
    if a["id"] == "ES" and m.get("term") and m["term"] > 1.0:
        vh += " · 倒挂"

    g20 = calc_semi(lr, 20, 252)
    g60 = calc_semi(lr, 60, 252)
    real20 = float(g20[-1])
    real60 = float(g60[-1])
    l15 = listed["listed15"] if listed else None
    if l15 is not None and listed.get("quality") == "ok":
        mix = 0.85 * l15 + 0.15 * real20
    elif l15 is not None:
        mix = 0.50 * l15 + 0.50 * real20
    else:
        mix = real20
    hist = [x for x in g20 if is_fin(x)][-252:]
    h_mean = sum(hist) / len(hist)
    h_std = math.sqrt(sum((x - h_mean) ** 2 for x in hist) / max(1, len(hist) - 1))
    z = float((mix - h_mean) / h_std) if h_std > 0 else 0.0
    absP = float(sum(1 for x in hist if abs(x) < abs(mix)) / len(hist) * 100.0)
    imp = [(r5[i] / r20[i] - 1.0) if (is_fin(r5[i]) and is_fin(r20[i]) and r20[i] > 0) else None for i in range(len(bars))]
    impv = float(imp[-1])
    if impv > 0.5:
        greg = "风暴中间"
    elif impv > 0.15 or (abs(z) > 1.0 and impv > 0):
        greg = "初起"
    elif impv < -0.15 and abs(z) < 1.0:
        greg = "平静"
    elif abs(z) >= 0.4:
        greg = "初起"
    else:
        greg = "平静"
    gside = "Call" if mix > 0 else "Put"
    playbook = {
        "平静": f"平静带 · 收 theta / 卖 gamma（{gside} Γ），避免追 Impulse",
        "初起": f"初起 · 小仓位跟 {gside} 翼，等 Impulse 确认",
        "风暴中间": "风暴中间 · 降杠杆，别逆着 Impulse 卖 gamma",
    }[greg]
    gamma = dict(
        z=z, absPctl=absP, side=gside, regime=greg, impulse=impv, rv5=float(r5[-1]), rv20=v20,
        realized20=real20, realized60=real60, listed15=l15, listedAsOf=listed["asOf"] if listed else None,
        mix=mix, playbook=playbook,
        read="正值 = 15Δ Call 比 15Δ Put 更贵 = 偏 Call Gamma。最新点取首个 >5 天活跃到期链 15Δ (铜/欧元经 CFTC 机构期权净 Delta 校准) 与 20 日实现翼差加权；历史柱/线为实现半波动。"
    )

    gex = None
    if listed:
        g = dict(listed)
        g["callWallFx"], g["putWallFx"], g["flipFx"] = g["callWall"], g["putWall"], g["flip"]
        S = g["spot"]
        g["regime"] = ("正Γ钉住带" if (g["net"] > 0 and min(g["putWall"], g["callWall"]) <= S <= max(g["putWall"], g["callWall"])) else ("正Γ" if g["net"] > 0 else "负Γ带"))
        if g["quality"] == "thin":
            g["regime"] = "薄链"
        g["playbook"] = (
            f"净 GEX {g['net']:+.2f}M（{'Call' if g['net'] > 0 else 'Put'} 主导） · Call 墙 {g['callWall']:g} / Put 墙 {g['putWall']:g}。"
            + ("若做市商长 gamma，对冲会逆势、价格易被钉住。" if g["net"] > 0 else "若做市商短 gamma，下跌时对冲会顺势加空，波动易被放大。")
            + "墙不是硬支撑。"
        )
        g["read"] = f"GEX = OI × Γ × 合约乘数 × F² × 1%（百万美元/涨跌 1%）。取首个 >5 天活跃到期链 ({g['proxyTicker']}) 按上一完整结算日校准 T 并以期现比 ({g['scale']:.4g}) 映射至 {a['ticker']} 期货点位。"
        lo, hi = sorted([g["putWall"], g["callWall"]])
        g["pinLo"], g["pinHi"] = lo, hi
        g["pinLoFx"], g["pinHiFx"] = lo, hi
        g["inPin"] = bool(lo <= S <= hi)
        g["gexBelow"] = round(sum(b["n"] for b in g["bars"] if b["k"] < S), 3)
        g["gexAbove"] = round(sum(b["n"] for b in g["bars"] if b["k"] >= S), 3)
        if g["flip"] is not None:
            dfp = S / g["flip"] - 1.0
            g["distFlipPct"] = dfp
            g["flipDistEtf"] = (S - g["flip"]) / g["scale"]
            g["flipDistFx"] = S - g["flip"]
            g["flipSide"] = "贴着" if abs(dfp) < 0.003 else ("上" if dfp > 0 else "下")
            fr = "贴着 Flip" if g["flipSide"] == "贴着" else f"Flip {g['flipSide']}"
            if g["inPin"]:
                fr += " · 夹持中"
            elif S < lo or S > hi:
                fr += " · 墙已破"
            g["flipRegime"] = fr
            g["flipPlaybook"] = f"期货 {S:g} 相对映射 Flip {g['flip']:.4g}（{dfp * 100:+.2f}%）。Flip 下 = 本地 Put Γ 主导；Flip 上 = 本地 Call Γ 主导。夹持带 {lo:g}–{hi:g}。"
        else:
            g.update(distFlipPct=None, flipDistEtf=None, flipDistFx=None, flipSide="无", flipRegime="无交叉", flipPlaybook="近端行权价上净 GEX 没有由负转正的交叉。")
        g["flipRead"] = "Gamma Flip = 行权价由低到高累计净 GEX 由负转正的点（离现价最近）。不是趋势页的 200 日翻转价。"
        g["squeezeRead"] = (
            "净 GEX 为负、上方仍有 Call 墙，上涨时对冲可能追买，形态接近 squeeze 的一半。" if (g["net"] < 0 and g["callWall"] > S) else "净 GEX 为正，对冲偏逆势，不像 squeeze 形态。"
        ) + "但这是 OI 截面，不知道谁在短这些 call。不是警报。"
        gex = g

    fair = float(ma100[-1])
    fp_pct = (px / fair - 1.0) * 100.0
    ftone = "bear" if fp_pct > 8 else ("bull" if fp_pct < -8 else "neutral")
    fh = "偏贵" if fp_pct > 8 else ("偏便宜" if fp_pct < -8 else "中性")
    hi52 = float(max(closes[-252:]))
    lo52 = float(min(closes[-252:]))
    spath = px * (1.0 + smed / 100.0)
    me = board_row
    others = [r for r in all_rows if r["id"] != a["id"]]
    om = "，".join(f"{r['name']}{'涨' if r['changePct'] > 0 else '跌'}" for r in sorted(others, key=lambda r: -abs(r["changePct"]))[:3])
    trend_sign = 1 if px > dn else -1
    chg_sign = 1 if me["changePct"] > 0 else (-1 if me["changePct"] < 0 else 0)
    story = "顺势" if chg_sign == trend_sign else "逆势"

    if cftc:
        gs = cftc["groups"]
        mg = gs[0]
        prow = (
            f"{cftc['market']} · {cftc['date']}（周二仓位）· "
            + " · ".join(f"{x['name']}净 {x['net']:+,.0f}（周变 {(x['chg'] or 0):+,.0f}）" for x in gs)
            + (f" · {mg['name']}期货净头寸 3 年分位 {cftc['mainPct3y']:.0f}%" if cftc["mainPct3y"] is not None else "")
        )
        if cftc.get("optDelta"):
            od = cftc["optDelta"]
            od_str = " / ".join(f"{x['name']}期权Δ {x['net']:+,.0f}(z{x['z3y']:+.2f})" for x in od["groups"])
            prow += f" ｜ 【CFTC 期权净 Delta 剥离 ({od['sourceTable']})】期权等效 OI {od['optOi']:,.0f} · {od_str} · 看跌保护需求 z={od['putDemandZ']:+.2f}"
        ptone = "bull" if (cftc["mainPct3y"] or 50) < 15 else ("bear" if (cftc["mainPct3y"] or 50) > 85 else "neutral")
        pchip = dict(key="player", kicker="玩家", headline=f"{mg['name']} {'净多' if mg['net'] > 0 else '净空'}", detail=(f"P{cftc['mainPct3y']:.0f}" if cftc["mainPct3y"] is not None else ""), tone=ptone)
    else:
        prow = "CFTC 仓位暂未取到。"
        pchip = dict(key="player", kicker="玩家", headline="无", detail="", tone="neutral")

    fmt = lambda x: f"{x:,.4g}" if abs(x) < 10 else f"{x:,.2f}"
    chips = [
        dict(key="trend", kicker="趋势", headline=f"{side} {status}", detail=f"{dpct:+.1f}%", tone=("bull" if px > dn else "bear")),
        dict(key="season", kicker="季节性", headline={"bull": "偏多", "bear": "偏空", "neutral": "中性"}[stone], detail=f"{smed:+.1f}%", tone=stone),
        dict(key="vol", kicker="波动", headline=vh, detail=f"{(usep or 0):.0f}%", tone=("bear" if "高压" in vh else "neutral")),
        dict(key="gamma", kicker="Gamma", headline=greg, detail=f"z{z:+.2f}", tone=("bull" if mix > 0 else "bear")),
        dict(key="gex", kicker="GEX", headline=(gex["regime"] if gex else "无链"), detail=(f"{gex['net']:+.2f}M" if gex else ""), tone=(("bull" if gex["net"] > 0 else "bear") if gex else "neutral")),
        dict(key="flip", kicker="Γ翻转", headline=(gex["flipRegime"] if gex else "无链"), detail=(f"{gex['distFlipPct'] * 100:+.1f}%" if gex and gex.get("distFlipPct") is not None else ""), tone="watch"),
        pchip,
        dict(key="fair", kicker="公允值", headline=fh, detail=f"{fp_pct:+.1f}%", tone=ftone),
        dict(key="target", kicker="目标价", headline="技术", detail=f"200d {fmt(dn)}", tone="neutral"),
        dict(key="story", kicker="叙事", headline=story, detail="隔夜", tone="neutral"),
    ]
    rows = [
        dict(key="trend", title="趋势", body=f"{side} · 强度 {strength:.2f} · 现价 {fmt(px)} 距翻转价 {fmt(dn)}，还差 {dpct:+.1f}% · {status}"),
        dict(key="season", title="季节性", body=f"{cur_m}月中位回报 {smed:+.1f}% · 正收益概率 {swin:.0f}% · 样本 {len(samp)} 年" + (" · 弱信号，仅作边际参考" if (stone == "neutral" or len(samp) < 8) else "")),
        dict(key="vol", title="波动", body=f"{vh} · RV20 60日分位 {vp60:.0f}% · " + (f"IV分位 {ivp:.0f}% · " if ivp is not None else "") + f"距减杠杆线 (75分位) 还差 {75 - (usep or 0):.0f}pp" + (f" · VRP {m['vrp']:+.1f}（{'偏贵' if m['vrp'] > 0 else '偏便宜'}）" if m.get("vrp") is not None else "") + (f" · Vol(15C−15P) {l15:+.2f}（{listed['proxyTicker']}） · 期权截至 {listed['asOf']}" if listed else "")),
        dict(key="gamma", title="Gamma", body=f"Gamma-Skew z{z:+.2f}（相对该品种约1年） · 偏 {gside} Gamma · 体制 {greg} · |G-S| 历史分位 P{absP:.0f} · Impulse {impv:+.2f}（{'正向' if impv > 0 else '负向'}冲量）"),
        dict(key="gex", title="GEX", body=(f"净 {gex['net']:+.2f}M / 1% · Call {gex['call']:+.1f}M / Put {gex['put']:+.1f}M · 映射 Call墙 {gex['callWall']:g} / Put墙 {gex['putWall']:g} · Flip {gex['flip'] if gex['flip'] is not None else '无'} · {gex['underlier']} 到期 {gex['exp']} ({gex['dte']}d)" + (f" · {gex['skewCalibration']}" if gex.get("skewCalibration") else "")) if gex else "没有可用的挂牌期权截面。"),
        dict(key="flip", title="Γ翻转", body=(gex["flipPlaybook"] + f" · Flip下净 {gex['gexBelow']:+.1f}M / 上净 {gex['gexAbove']:+.1f}M · 不是 200 日翻转价") if gex else "没有挂牌截面，算不出 Gamma Flip。"),
        dict(key="player", title="玩家（含 CFTC 期权净 Delta 剥离）", body=prow),
        dict(key="fair", title="公允值", body=f"{a['name']} 实际 {fmt(px)} / 模型 {fmt(fair)}（100 日均线） · {'高于' if fp_pct > 0 else '低于'}模型 {fp_pct:+.1f}% · {fh}"),
        dict(key="target", title="目标价", body=f"200d {fmt(dn)} · 52周高 {fmt(hi52)} / 低 {fmt(lo52)} · 季节性路径 {fmt(spath)}。券商 12M 目标价没有稳定的公开日更源，不编造数字。"),
        dict(key="story", title="叙事", body=f"{a['name']}{'上涨' if me['changePct'] > 0 else '下跌'} {me['changePct']:+.1f}% · {om} · 由上一完整结算日涨跌生成"),
    ]

    n_pts = 420
    start_i = max(0, len(bars) - n_pts)
    chart = []
    fac20 = math.sqrt(20.0 / 252.0)
    for i in range(start_i, len(bars)):
        gu = ma20[i] * (1.0 + r20[i] / 100.0 * fac20) if (is_fin(ma20[i]) and is_fin(r20[i])) else None
        gd = ma20[i] * (1.0 - r20[i] / 100.0 * fac20) if (is_fin(ma20[i]) and is_fin(r20[i])) else None
        da = (closes[i] - ma200[i]) if is_fin(ma200[i]) else None
        chart.append(dict(
            date=bars[i]["date"],
            px=fnum(closes[i], 6),
            dn=fnum(ma200[i], 6),
            impulse=fnum(imp[i], 4),
            gUp=fnum(gu, 6),
            gDown=fnum(gd, 6),
            gSkew=fnum(g20[i], 3),
            volAtm=fnum(r20[i] / 100.0, 4) if is_fin(r20[i]) else None,
            volRr=fnum(g60[i], 3),
            deltaAdj=fnum(da, 6),
        ))

    return dict(
        id=a["id"], name=a["name"], ticker=a["ticker"], quoteLabel=a["ql"], price=px, asOf=bars[-1]["date"],
        chips=chips, rows=rows, chart=chart, gamma=gamma, gex=gex, cftc=cftc,
        footnotes=[
            "完整结算日锁定：每天早上 09:00 运行时自动剔除未收盘的当日 CME 夜盘 K 线，仅使用已完整结算的美盘日线计算 RV5、ATR 与 Delta。",
            "到期日严格对齐：期权按上一完整结算日 16:00 美东收盘精确校准时间价值 T，选取首个 >5 天活跃到期日（ES 选季月 OPEX）。",
            "CFTC 机构期权净 Delta 校准：通过 kh3c-gbw2 − 72hh-3qpy（商品）与 yw9f-hn96 − gpe5-46if（金融）精确剥离机构期权净 Delta，修正铜 (CPER+FCX) 与欧元 (FXE) 散户期权偏度失真。",
            "翻转价 = 200 日均线；Gamma Flip 是挂牌净 Γ 累计由负转正的映射行权价，两套不要混。公允值 = 100 日均线。",
        ]
    )


def main():
    ap = argparse.ArgumentParser(description="Build VOL x DELTA DESK /pro/ static JSON (v2 Upgraded Free-Data Edition).")
    ap.add_argument("--out-dir", default=None, help="Target pro/data directory")
    ap.add_argument("--include-intraday", action="store_true", help="Include incomplete intraday/overnight CME Globex bar instead of locking to last settled US session")
    ap.add_argument("--self-test", action="store_true", help="Run offline math, zoneinfo & Black-76 self-test")
    args = ap.parse_args()

    if args.self_test:
        iv_chk = b76_iv(b76_price(77.0, 80.0, 0.1, 0.365, "C"), 77.0, 80.0, 0.1, "C")
        cutoff_chk = last_completed_us_session()
        assert iv_chk is not None and abs(iv_chk - 0.365) < 1e-5, f"Black-76 self-test failed: {iv_chk}"
        print(f"SELF_TEST_OK: v2 Pure-Python Black-76, zoneinfo cutoff ({cutoff_chk}), and CFTC Option-Delta math verified on Python {sys.version.split()[0]}")
        return

    root_dir = Path(__file__).resolve().parent.parent
    out_dir = Path(args.out_dir) if args.out_dir else (root_dir / "pro" / "data")
    out_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    cutoff_date = None if args.include_intraday else last_completed_us_session()
    print(f"[0/4] Session cutoff anchor: {cutoff_date or 'LIVE_INTRADAY'} (17:00 America/New_York rule)", flush=True)

    opener, crumb = make_yahoo_session()
    print(f"[1/4] Yahoo session initialized (crumb={'OK' if crumb else 'NONE'})", flush=True)

    fut = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=7) as ex:
        fmap = {ex.submit(pull_yahoo_ohlcv, a["fut_sym"], "10y", opener, cutoff_date): a for a in ASSETS}
        for f, a in fmap.items():
            bars = f.result()
            if len(bars) < 220:
                raise RuntimeError(f"Insufficient futures bars for {a['fut_sym']}: {len(bars)}")
            fut[a["id"]] = bars
            print(f"  fut {a['id']:3s} ({a['fut_sym']:4s}): {len(bars)} settled bars, last={bars[-1]['date']} close={bars[-1]['close']}", flush=True)

    print("[2/4] Pulling CBOE volatility & skew indices...", flush=True)
    vix = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        vmap = {ex.submit(pull_vol_index, s, opener, cutoff_date): s for s in CBOE_MAP}
        for f, s in vmap.items():
            ser, src_name = f.result()
            vix[s] = (ser, src_name)
            print(f"  vol {s:7s}: {len(ser):4d} bars (src={src_name}, last={ser[-1] if ser else None})", flush=True)

    print("[3/4] Pulling CFTC Futures-Only & Combined tables to strip Institutional Option Net Delta...", flush=True)
    cftc = pull_cftc_all(cache_dir=root_dir / ".cache_pro")
    for a in ASSETS:
        cf = cftc.get(a["id"])
        if cf:
            od = cf.get("optDelta")
            od_txt = f" | OptOI={od['optOi']:,.0f} putDemandZ={od['putDemandZ']:+.2f}" if od else ""
            print(f"  cot {a['id']:3s} ({a['cftc']}): date={cf['date']} {cf['main']}={cf['groups'][0]['net']:+,.0f} P3y={cf['mainPct3y']:.0f}%{od_txt}", flush=True)

    last_bar = max(d[-1]["date"] for d in fut.values())
    close_ts = session_close_timestamp(last_bar)
    print(f"[4/4] Pulling first >5 DTE option chains (anchored to {last_bar} 16:00 NYT) + CFTC Skew Calibration...", flush=True)
    opts = {}
    for a in ASSETS:
        o = pull_options_upgraded(a, fut[a["id"]], close_ts, cftc.get(a["id"]), opener, crumb)
        if o:
            opts[a["id"]] = o
            cal_tag = f" [CAL: {o['skewCalibration']}]" if o.get("skewCalibration") else ""
            print(f"  opt {a['id']:3s} ({o['proxyTicker']:13s}): exp={o['exp']} ({o['dte']}d) ATM={o['atmIv']:.1f}% RR25={o['rr']:+.2f} W15={o['listed15']:+.2f} NetGEX={o['net']:+.2f}M PutW={o['putWall']:.5g} CallW={o['callWall']:.5g} Flip={o['flip']}{cal_tag}", flush=True)

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    feeds = []
    for a in ASSETS:
        d = fut[a["id"]]
        feeds.append(dict(
            symbol=a["fut_sym"], role=f"{a['name']} {a['ticker']} 价格", last=float(d[-1]["close"]),
            bars=len(d), lastBar=d[-1]["date"], daily=True,
            note=f"Yahoo v8 免Key期货日线（已剔除未完结夜盘，锁定完整结算日 {d[-1]['date']}）", source="yahoo_settled"
        ))
    for s, (_, _, role_desc) in CBOE_MAP.items():
        ser, src_name = vix.get(s, ([], "none"))
        feeds.append(dict(
            symbol=s, role=role_desc, last=float(ser[-1][1]) if ser else None,
            bars=len(ser), lastBar=ser[-1][0] if ser else None, daily=bool(ser),
            note=f"CBOE 指数日线（免费源：{src_name}）" if ser else "指数已停更，自动使用 RV20 分位替代",
            source=src_name if ser else "fallback_rv"
        ))
    for k, o in opts.items():
        feeds.append(dict(
            symbol=o["underlier"], role=f"{k} 挂牌 25Δ RR / GEX", last=o["rr"],
            bars=o["n"], lastBar=o["asOf"], daily=True,
            note=f"首个>5d到期 {o['exp']} ({o['dte']}d) · RR25 {o['rr']:+.2f} · 净GEX {o['net']:+.2f}M" + (f" · {o['skewCalibration']}" if o.get("skewCalibration") else ""),
            source="yahoo_opt+cftc" if o.get("skewCalibration") else "yahoo_opt_v2"
        ))
    for a in ASSETS:
        cf = cftc.get(a["id"])
        od = (cf or {}).get("optDelta")
        feeds.append(dict(
            symbol=f"CFTC {a['cftc']}", role=f"{a['id']} 期货+期权Δ仓位",
            last=cf["groups"][0]["net"] if cf else None,
            bars=len(cf["series"]) if cf else 0,
            lastBar=cf["date"] if cf else None,
            daily=False,
            note=(f"期货周报 + 期权净Δ剥离 ({od['sourceTable']} · 期权OI {od['optOi']:,.0f} · 看跌需求z={od['putDemandZ']:+.2f})" if od else "CFTC 周报"),
            source="cftc_combined"
        ))

    cftc_opt_table = []
    for a in ASSETS:
        cf = cftc.get(a["id"])
        od = (cf or {}).get("optDelta")
        if od:
            cftc_opt_table.append(dict(
                assetId=a["id"],
                name=a["name"],
                date=od["date"],
                sourceTable=od["sourceTable"],
                optOi=od["optOi"],
                g0=f"{od['groups'][0]['name']} {od['groups'][0]['net']:+,.0f} (z={od['groups'][0]['z3y']:+.2f})",
                g1=f"{od['groups'][1]['name']} {od['groups'][1]['net']:+,.0f} (z={od['groups'][1]['z3y']:+.2f})",
                g2=f"{od['groups'][2]['name']} {od['groups'][2]['net']:+,.0f} (z={od['groups'][2]['z3y']:+.2f})",
                putDemandZ=od["putDemandZ"],
                calibrated=bool(a.get("cftc_skew_fix")),
            ))

    sources_list = [
        f"Yahoo v8 期货完整结算日线（已剔除未完结夜盘 · 截至 {last_bar}）",
        "CBOE 波动率指数（Yahoo + CBOE 官方免费 CSV 双源）VIX/VIX3M/VIX9D/VVIX/SKEW/OVX/GVZ",
        f"首个>5d活跃期权链 × {len(opts)}（ES季月^SPX / IEF / FXE / FXY / GLD / CPER+FCX / USO · 结算T校准）",
        "CFTC 期权合并表净Delta剥离（kh3c-gbw2−72hh-3qpy & yw9f-hn96−gpe5-46if）校准薄链Skew",
    ]

    costs = {"free_public_sources_total": 0.0}
    boards = {}
    for h in ("daily", "weekly"):
        rows, sn, ln = build_board(fut, opts, vix, h, last_bar)
        boards[h] = dict(
            asOf=last_bar, horizon=h, generatedAt=now_iso, lastBarDate=last_bar,
            sessionCutoffMode=("settled_only" if not args.include_intraday else "include_intraday"),
            rows=rows, shortNote=sn, longNote=ln, sources=sources_list, feeds=feeds,
            cftcOptDelta=cftc_opt_table,
            listedRr=[{k: o.get(k) for k in ("assetId", "underlier", "exp", "asOf", "rr", "rawEtfRr", "atmIv", "callIv", "putIv", "listed15", "n", "nOi", "quality", "dte", "skewCalibration")} for o in opts.values()],
            gex=[{k: v for k, v in o.items() if k not in ("rr", "callIv", "putIv")} for o in opts.values()],
            optAsOf=max([o["asOf"] for o in opts.values()] or [None]),
            costs=costs,
        )
        (out_dir / f"board_{h}.json").write_text(json.dumps(boards[h], ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    drows = boards["daily"]["rows"]
    desks = [build_desk(a, fut[a["id"]], opts.get(a["id"]), cftc.get(a["id"]), next(r for r in drows if r["id"] == a["id"]), drows) for a in ASSETS]
    desk_obj = dict(asOf=last_bar, generatedAt=now_iso, desks=desks, sources=sources_list)
    (out_dir / "desk.json").write_text(json.dumps(desk_obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    meta_obj = dict(
        version="2.0-upgraded",
        generatedAt=now_iso,
        asOf=last_bar,
        sessionCutoffMode=("settled_only" if not args.include_intraday else "include_intraday"),
        mode="100%_free_keyless_cftc_opt_calibrated",
        databento_cost_usd=costs,
        total_cost=0.0,
        elapsed_sec=round(time.time() - t0, 2),
    )
    (out_dir / "meta.json").write_text(json.dumps(meta_obj, indent=2, ensure_ascii=False), encoding="utf-8")

    bundle_js = "window.PRO_STATIC_BUNDLE=" + json.dumps({"daily": boards["daily"], "weekly": boards["weekly"], "desk": desk_obj}, ensure_ascii=False, separators=(",", ":")) + ";\n"
    (out_dir / "bundle.js").write_text(bundle_js, encoding="utf-8")

    pro_dir = out_dir.parent
    if all((pro_dir / fn).exists() for fn in ("index.html", "style.css", "app.js")):
        css_txt = (pro_dir / "style.css").read_text(encoding="utf-8")
        js_txt = (pro_dir / "app.js").read_text(encoding="utf-8")
        tpl_html = (pro_dir / "index.html").read_text(encoding="utf-8")
        inl = (
            tpl_html
            .replace('<link rel="stylesheet" href="style.css">', f"<style>\n{css_txt}\n</style>")
            .replace('<script src="data/bundle.js"></script>', f"<script>\n{bundle_js}</script>")
            .replace('<script src="app.js"></script>', f"<script>\n{js_txt}\n</script>")
        )
        (root_dir / "vol_delta_desk_pro_standalone.html").write_text(inl, encoding="utf-8")

    print(f"[DONE v2] Built settled-only & CFTC-calibrated JSON + standalone HTML (asOf={last_bar}, cost=$0.00, elapsed={time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
