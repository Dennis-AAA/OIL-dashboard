#!/usr/bin/env python3
"""Main OIL-dashboard free refresh: Yahoo CL=F + Cboe OVX + Yahoo USO→CL mapped options.

Reuses helpers from scripts/build_pro_free.py (stdlib Yahoo/Cboe/Black-76/settled cutoff).
No paid API keys. Writes seven data files under --out-dir. Non-zero exit on failure;
never writes empty/invented option chains.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import importlib.util
import json
import math
import sys
import time
import urllib.parse
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
NY_TZ = ZoneInfo("America/New_York")
START = dt.date(2023, 9, 15)
MIN_OI = 25000
SRC = "yahoo_uso_mapped"
SRC_DETAIL = (
    "Free Yahoo Finance USO equity options (v7) mapped to CL points by scale=F_CL/F_USO; "
    "not CME LO futures options. Prices: Yahoo CL=F settled bars; OVX: Cboe OVX_History.csv "
    "(+ Yahoo ^OVX fallback). Black-76 r=0.04; first active USO expiry with DTE>5 from "
    "completed US session 16:00 America/New_York."
)


def die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr, flush=True)
    raise SystemExit(code)


def load_pro():
    path = ROOT / "scripts" / "build_pro_free.py"
    spec = importlib.util.spec_from_file_location("build_pro_free", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def sample_stdev(xs):
    n = len(xs)
    if n < 2:
        return None
    m = sum(xs) / n
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    return math.sqrt(var)


def pull_ovx(pro, opener, cutoff_date):
    import csv as csvlib
    import io

    cboe = {}
    try:
        raw = pro.fetch_bytes(
            "https://cdn.cboe.com/api/global/us_indices/daily_prices/OVX_History.csv", timeout=20
        ).decode("utf-8", "ignore")
        for row in csvlib.DictReader(io.StringIO(raw)):
            try:
                ds = dt.datetime.strptime(row["DATE"].strip(), "%m/%d/%Y").date().isoformat()
                val = float(row["OVX"])
                if cutoff_date and ds > cutoff_date:
                    continue
                if pro.is_fin(val) and val > 0:
                    cboe[ds] = round(val, 2)
            except (KeyError, TypeError, ValueError):
                continue
    except Exception as e:
        print(f"warn: Cboe OVX failed: {e}", flush=True)
    yahoo = {}
    try:
        bars = pro.pull_yahoo_ohlcv("^OVX", rng="5y", opener=opener, cutoff_date=cutoff_date)
        for b in bars:
            yahoo[b["date"]] = round(b["close"], 2)
    except Exception as e:
        print(f"warn: Yahoo ^OVX failed: {e}", flush=True)
    if not cboe and not yahoo:
        die("no OVX history from Cboe or Yahoo")
    return cboe, yahoo


def build_public_series(pro, base_series, cl_bars, cboe_ovx, yahoo_ovx, cutoff):
    old_rows = {r["date"]: r for r in (base_series.get("series") or [])}
    wti = {b["date"]: float(b["close"]) for b in cl_bars if dt.date.fromisoformat(b["date"]) >= START}
    if not wti:
        die("no CL=F bars after START")
    rows = []
    primary = fallback = 0
    for date in sorted(wti):
        if date in cboe_ovx:
            ovx_value = cboe_ovx[date]
            primary += 1
        elif date in yahoo_ovx:
            ovx_value = yahoo_ovx[date]
            fallback += 1
        else:
            continue
        prior = old_rows.get(date)
        if prior is None:
            keys = list((base_series.get("series") or [{}])[-1].keys()) if base_series.get("series") else [
                "uso_atm_iv",
                "uso_rr25",
            ]
            prior = {k: None for k in keys}
        row = dict(prior)
        row["date"] = date
        row["wti"] = round(wti[date], 2)
        row["ovx"] = ovx_value
        rows.append(row)
    if len(rows) < 60:
        die(f"public series too short: {len(rows)}")
    wti_p = [wti[r["date"]] for r in rows]
    for i, row in enumerate(rows):
        for n, key in ((10, "rv10"), (20, "rv20")):
            if i < n:
                row[key] = None
            else:
                rets = [math.log(wti_p[j] / wti_p[j - 1]) for j in range(i - n + 1, i + 1)]
                sd = sample_stdev(rets)
                row[key] = None if sd is None else round(sd * math.sqrt(252) * 100, 4)
        row["iv_rv20"] = None if row.get("rv20") is None else round(row["ovx"] - row["rv20"], 4)
        for n, key in ((50, "sma50"), (200, "sma200")):
            window = wti_p[max(0, i - n + 1) : i + 1]
            row[key] = round(sum(window) / len(window), 4)
        row["wti_vs_sma50"] = round(row["wti"] - row["sma50"], 4)
        ovxs = [rows[j]["ovx"] for j in range(i + 1)]
        rank = sum(1 for x in ovxs if x <= row["ovx"])
        row["ovx_pctile"] = round(100.0 * rank / len(ovxs), 4)
        row.setdefault("uso_atm_iv", None)
        row.setdefault("uso_rr25", None)
    last = rows[-1]
    summary = {
        "as_of": last["date"],
        "wti_last": last["wti"],
        "ovx_last": last["ovx"],
        "rv10": last.get("rv10"),
        "rv20": last.get("rv20"),
        "iv_rv20": last.get("iv_rv20"),
        "sma50": last.get("sma50"),
        "sma200": last.get("sma200"),
        "ovx_pctile": last.get("ovx_pctile"),
        "n_points": len(rows),
        "sources": {
            "wti": f"Yahoo Finance CL=F settled daily close through {last['date']} (cutoff {cutoff}; incomplete Globex bar dropped)",
            "ovx": f"Cboe OVX_History.csv primary ({primary} rows) + Yahoo ^OVX fallback ({fallback} rows)",
            "options": SRC_DETAIL,
            "computed": "RV10/RV20=sample stdev(log returns,n)*sqrt(252)*100; iv_rv20=ovx-rv20; SMA rolling; ovx_pctile expanding rank",
        },
        "start": rows[0]["date"],
        "end": last["date"],
        "wti_vs_sma50": last.get("wti_vs_sma50"),
        "ovx_primary_rows_used": primary,
        "ovx_yahoo_gap_rows_used": fallback,
        "session_cutoff": cutoff,
    }
    return rows, summary


def solve_uso_mapped(pro, opener, crumb, F_cl, close_ts):
    if not crumb:
        die("Yahoo crumb unavailable; cannot fetch USO options")
    base_url = (
        "https://query2.finance.yahoo.com/v7/finance/options/USO?crumb="
        + urllib.parse.quote(crumb)
    )
    try:
        root = pro.fetch_json(base_url, opener=opener, timeout=20)["optionChain"]["result"]
    except Exception as e:
        die(f"USO options root fetch failed: {e}")
    if not root:
        die("USO optionChain empty")
    r0 = root[0]
    S_uso = float(r0.get("quote", {}).get("regularMarketPrice") or 0.0)
    if S_uso <= 0:
        die("USO spot missing")
    exps = r0.get("expirationDates") or []
    valid = []
    for e in exps:
        ed = dt.datetime.fromtimestamp(e, dt.timezone.utc).date()
        exp_close_ts = dt.datetime(ed.year, ed.month, ed.day, 16, 0, tzinfo=NY_TZ).timestamp()
        dte = (exp_close_ts - close_ts) / 86400.0
        if 5.0 < dte <= 110.0:
            valid.append((e, ed.isoformat(), dte))
    if not valid:
        die("no USO expiry with DTE>5")
    fallback = None
    for exp_ts, exp_str, dte in valid[:8]:
        try:
            ch_res = pro.fetch_json(f"{base_url}&date={exp_ts}", opener=opener, timeout=20)[
                "optionChain"
            ]["result"]
        except Exception as e:
            print(f"warn: expiry {exp_str} fetch failed: {e}", flush=True)
            continue
        if not ch_res or not ch_res[0].get("options"):
            continue
        od = ch_res[0]["options"][0]
        calls, puts = od.get("calls") or [], od.get("puts") or []
        tot_oi = sum(int(x.get("openInterest") or 0) for x in calls) + sum(
            int(x.get("openInterest") or 0) for x in puts
        )
        if tot_oi < 200:
            continue
        T = max(dte / 365.0, 1.0 / 365.0)
        ltds = [
            int(x.get("lastTradeDate") or 0)
            for x in (calls + puts)
            if int(x.get("lastTradeDate") or 0) > 0
        ]
        max_ltd = max(ltds) if ltds else int(close_ts)
        as_of_str = dt.datetime.fromtimestamp(min(max_ltd, int(close_ts + 7200)), NY_TZ).strftime(
            "%Y-%m-%d"
        )
        by_k = {}
        for side, arr in (("C", calls), ("P", puts)):
            for x in arr:
                k = float(x.get("strike") or 0.0)
                if k <= 0:
                    continue
                rec = by_k.setdefault(k, {"c_oi": 0, "p_oi": 0, "c_vol": None, "p_vol": None})
                rec[f"{side.lower()}_oi"] += int(x.get("openInterest") or 0)
                vol = x.get("volume")
                rec[f"{side.lower()}_vol"] = int(vol) if vol is not None else None
                bid = float(x.get("bid") or 0.0)
                ask = float(x.get("ask") or 0.0)
                last = float(x.get("lastPrice") or 0.0)
                ltd = int(x.get("lastTradeDate") or 0)
                age_days = (max_ltd - ltd) / 86400.0 if ltd > 0 else 999.0
                px_clean = None
                if (
                    bid > 0
                    and ask >= bid
                    and (ask - bid) <= max(0.15, 0.40 * 0.5 * (bid + ask))
                    and age_days <= 6.0
                ):
                    px_clean = 0.5 * (bid + ask)
                elif last >= 0.03 and age_days <= 4.5:
                    px_clean = last
                rec[f"{side.lower()}_px"] = px_clean
                rec[f"{side.lower()}_age"] = age_days
        df = math.exp(-pro.R_FREE * T)
        f_ests = []
        for k, rec in by_k.items():
            if 0.90 * S_uso <= k <= 1.10 * S_uso and rec.get("c_px") and rec.get("p_px"):
                if rec.get("c_age", 99) <= 3.5 and rec.get("p_age", 99) <= 3.5:
                    f_imp = k + (rec["c_px"] - rec["p_px"]) / df
                    if 0.85 * S_uso < f_imp < 1.15 * S_uso:
                        f_ests.append(f_imp)
        F_uso = pro.median_val(f_ests) if f_ests else (S_uso * math.exp(pro.R_FREE * T))
        if not pro.is_fin(F_uso) or F_uso <= 0:
            continue
        scale = F_cl / F_uso
        iv_pts = []
        for k in sorted(by_k):
            if not (0.65 * F_uso <= k <= 1.35 * F_uso):
                continue
            rec = by_k[k]
            cp = "C" if k >= F_uso else "P"
            s = pro.b76_iv(rec.get("c_px" if cp == "C" else "p_px"), F_uso, k, T, cp)
            if s is None:
                alt = "P" if cp == "C" else "C"
                s = pro.b76_iv(rec.get("p_px" if cp == "C" else "c_px"), F_uso, k, T, alt)
            if s and 0.02 <= s <= 2.50:
                w = math.sqrt(max(1.0, rec["c_oi"] + rec["p_oi"])) / (
                    1.0 + 4.0 * abs(math.log(k / F_uso))
                )
                iv_pts.append((k, s, w))
        if len(iv_pts) < 4:
            continue
        near_ivs = [s for k, s, _ in iv_pts if abs(k / F_uso - 1.0) <= 0.08] or [
            s for _, s, _ in iv_pts
        ]
        med_iv = pro.median_val(near_ivs)
        iv_pts = [(k, s, w) for k, s, w in iv_pts if 0.35 * med_iv <= s <= 2.8 * med_iv]
        if len(iv_pts) < 4:
            continue
        min_pts = 6 if med_iv < 0.15 else 8
        quad = pro.fit_quad_weighted(
            [math.log(k / F_uso) for k, _, _ in iv_pts],
            [s for _, s, _ in iv_pts],
            [w for _, _, w in iv_pts],
        )

        def eval_smile_iv(k):
            xc = max(-0.25, min(0.25, math.log(k / F_uso)))
            q_iv = (quad[0] + quad[1] * xc + quad[2] * xc * xc) if quad else med_iv
            q_iv = max(0.35 * med_iv, min(2.5 * med_iv, q_iv))
            if len(iv_pts) >= 22:
                emp = pro.interp_1d(k, [p[0] for p in iv_pts], [p[1] for p in iv_pts])
                return 0.70 * emp + 0.30 * q_iv
            return q_iv

        atm_iv = eval_smile_iv(F_uso) * 100.0
        rows_out = []
        grid = []
        for k in sorted(by_k):
            if not (0.55 * F_uso <= k <= 1.45 * F_uso):
                continue
            s = eval_smile_iv(k)
            cd, pd_, gm = pro.b76_greeks(F_uso, k, T, s)
            # extend vega/theta like databento_refresh
            rt = math.sqrt(T)
            d1 = (math.log(F_uso / k) + 0.5 * s * s * T) / (s * rt)
            dfc = math.exp(-pro.R_FREE * T)
            vega = dfc * F_uso * pro.norm_pdf(d1) * rt / 100.0
            theta = -dfc * F_uso * pro.norm_pdf(d1) * s / (2.0 * rt) / 365.0
            rec = by_k[k]
            k_cl = round(k * scale, 2)
            dens_c = gm * rec["c_oi"]
            dens_p = gm * rec["p_oi"]
            gex = gm * (rec["c_oi"] - rec["p_oi"]) * 1000.0 * F_cl * F_cl * 0.01
            c_px, p_px = rec.get("c_px"), rec.get("p_px")
            row = {
                "strike": k_cl,
                "strike_uso": k,
                "call": pro.fnum(c_px, 4),
                "put": pro.fnum(p_px, 4),
                "call_settle": pro.fnum(c_px, 4),
                "put_settle": pro.fnum(p_px, 4),
                "call_oi": int(rec["c_oi"]),
                "put_oi": int(rec["p_oi"]),
                "call_volume": rec.get("c_vol"),
                "put_volume": rec.get("p_vol"),
                "vol": round(s * 100.0, 2),
                "call_delta": pro.fnum(cd, 4),
                "put_delta": pro.fnum(pd_, 4),
                "gamma": pro.fnum(gm, 5),
                "vega": pro.fnum(vega, 5),
                "theta": pro.fnum(theta, 4),
                "straddle": pro.fnum((c_px or 0) + (p_px or 0), 4) if (c_px or p_px) else None,
                "dens_call": pro.fnum(dens_c, 3),
                "dens_put": pro.fnum(dens_p, 3),
                "dens_total": pro.fnum(dens_c + dens_p, 3),
                "gex_usd_1pct": pro.fnum(gex, 1),
                "row_class": "",
                "oi_join_strike": k_cl,
            }
            rows_out.append(row)
            grid.append(
                dict(
                    k=k_cl,
                    k_uso=k,
                    iv=s * 100.0,
                    cd=cd,
                    pd=pd_,
                    coi=rec["c_oi"],
                    poi=rec["p_oi"],
                    dens_c=dens_c,
                    dens_p=dens_p,
                    gex=gex,
                    s=s,
                    gm=gm,
                    vega=vega,
                    theta=theta,
                )
            )
        if len(grid) < 8:
            continue
        c_curve = sorted((r["cd"], r["iv"]) for r in grid)
        p_curve = sorted((r["pd"], r["iv"]) for r in grid)
        c25 = pro.interp_1d(0.25, [x for x, _ in c_curve], [y for _, y in c_curve])
        p25 = pro.interp_1d(-0.25, [x for x, _ in p_curve], [y for _, y in p_curve])
        if c25 is None or p25 is None:
            continue
        rr = c25 - p25  # main-board: call IV − put IV
        vol_95 = pro.interp_1d(0.95 * F_cl, [r["k"] for r in grid], [r["iv"] for r in grid])
        vol_105 = pro.interp_1d(1.05 * F_cl, [r["k"] for r in grid], [r["iv"] for r in grid])
        with_oi = [r for r in grid if (r["coi"] + r["poi"]) > 0]
        if not with_oi:
            continue
        call_wall_row = max(with_oi, key=lambda r: r["dens_c"])
        put_wall_row = max(with_oi, key=lambda r: r["dens_p"])
        peak = max(with_oi, key=lambda r: r["dens_c"] + r["dens_p"])
        atm = min(grid, key=lambda r: abs(r["k"] - F_cl))
        uso_cw = max(with_oi, key=lambda r: r["dens_c"])["k_uso"]
        uso_pw = max(with_oi, key=lambda r: r["dens_p"])["k_uso"]
        smile, gex_uso = [], []
        for r in sorted(grid, key=lambda x: x["k_uso"]):
            if abs(r["k_uso"] / F_uso - 1.0) > 0.25:
                continue
            smile.append(
                {
                    "strike": r["k_uso"],
                    "call_iv": round(r["iv"], 2) if r["k_uso"] >= F_uso else None,
                    "put_iv": round(r["iv"], 2) if r["k_uso"] <= F_uso else None,
                }
            )
            if r["coi"] + r["poi"] > 0:
                gex_uso.append(
                    {
                        "strike": r["k_uso"],
                        "call_g": round(r["dens_c"], 3),
                        "put_g": round(r["dens_p"], 3),
                        "gamma_density": round(r["dens_c"] + r["dens_p"], 3),
                    }
                )
        res = {
            "F_cl": F_cl,
            "F_uso": round(F_uso, 6),
            "S_uso": round(S_uso, 4),
            "scale": round(scale, 6),
            "exp": exp_str,
            "dte": round(dte, 2),
            "as_of": as_of_str,
            "atm_iv": round(atm_iv, 2),
            "rr_25d": round(rr, 2),
            "vol_25c": round(c25, 2),
            "vol_25p": round(p25, 2),
            "vol_95": pro.fnum(vol_95, 2),
            "vol_105": pro.fnum(vol_105, 2),
            "call_wall": round(call_wall_row["k"], 2),
            "put_wall": round(put_wall_row["k"], 2),
            "call_wall_dens": round(call_wall_row["dens_c"], 3),
            "put_wall_dens": round(put_wall_row["dens_p"], 3),
            "gamma_peak_strike": round(peak["k"], 2),
            "gamma_peak_dens": round(peak["dens_c"] + peak["dens_p"], 3),
            "atm_gamma": pro.fnum(atm["gm"], 5),
            "atm_vega": pro.fnum(atm["vega"], 5),
            "atm_theta": pro.fnum(atm["theta"], 4),
            "call_oi_total": int(sum(r["coi"] for r in grid)),
            "put_oi_total": int(sum(r["poi"] for r in grid)),
            "tot_oi": tot_oi,
            "n_rows": len(rows_out),
            "n_oi": sum(1 for r in grid if r["coi"] + r["poi"] > 0),
            "net_gex_usd_1pct": round(sum(r["gex"] for r in grid), 1),
            "rows": rows_out,
            "uso_call_wall": round(uso_cw, 2),
            "uso_put_wall": round(uso_pw, 2),
            "smile": smile,
            "gex_uso": gex_uso,
            "quality": "ok" if (tot_oi >= MIN_OI and len(iv_pts) >= min_pts) else "thin",
        }
        if tot_oi >= MIN_OI and len(iv_pts) >= min_pts:
            return res
        if fallback is None or tot_oi > fallback["tot_oi"]:
            fallback = res
        time.sleep(0.4)
    if fallback is None:
        die("failed to solve any usable USO→CL option chain")
    if fallback["quality"] == "thin" and fallback["tot_oi"] < 4000:
        die(f"USO chain too thin: totOi={fallback['tot_oi']} quality={fallback['quality']}")
    return fallback


def write_outputs(pro, out_dir: Path, base: dict, rows, pub, opt, cutoff: str):
    out_dir.mkdir(parents=True, exist_ok=True)
    trade_date = pub["as_of"]
    asof_page = dt.datetime.now(NY_TZ).date().isoformat()
    expiry = opt["exp"]
    F = opt["F_cl"]
    rr_note = (
        f"Black-76 25Δ call IV ({opt['vol_25c']}) minus 25Δ put IV ({opt['vol_25p']}) "
        f"from Yahoo USO mids mapped to CL (scale={opt['scale']}); negative = put wing richer"
    )
    extract = {
        "source": SRC,
        "source_detail": SRC_DETAIL,
        "asof": asof_page,
        "asof_page": asof_page,
        "trade_date": trade_date,
        "settlement_date": trade_date,
        "oi_trade_date": opt["as_of"],
        "vol_curve_date": opt["as_of"],
        "F": F,
        "underlying_F": F,
        "underlying_change": None,
        "range": None,
        "ref_vol": opt["atm_iv"],
        "ref_vol_units": "percent",
        "expiry": "USO→CL",
        "expiry_label": expiry,
        "expiry_date": expiry,
        "dte": opt["dte"],
        "product": "USO equity options mapped to WTI CL points (free)",
        "option_symbol": f"USO {expiry}",
        "underlying_symbol": "CL=F",
        "heading": (
            f"USO→CL {expiry} ({opt['dte']} DTE) vs {F} at {opt['atm_iv']}% "
            f"(Yahoo USO mapped, scale={opt['scale']})"
        ),
        "skew": {"rr_25d": opt["rr_25d"], "vol_25c": opt["vol_25c"], "vol_25p": opt["vol_25p"]},
        "rows": opt["rows"],
        "F_uso": opt["F_uso"],
        "S_uso": opt["S_uso"],
        "scale": opt["scale"],
    }
    snap = {
        "source": SRC,
        "source_detail": SRC_DETAIL,
        "asof_page": asof_page,
        "trade_date": trade_date,
        "F": F,
        "ref_vol": opt["atm_iv"],
        "expiry": "USO→CL",
        "expiry_date": expiry,
        "dte": opt["dte"],
        "atm_vol": opt["atm_iv"],
        "vol_95": opt["vol_95"],
        "vol_105": opt["vol_105"],
        "rr_25d": opt["rr_25d"],
        "rr_note": rr_note,
        "call_wall": opt["call_wall"],
        "call_wall_dens": opt["call_wall_dens"],
        "put_wall": opt["put_wall"],
        "put_wall_dens": opt["put_wall_dens"],
        "gamma_peak_strike": opt["gamma_peak_strike"],
        "gamma_peak_dens": opt["gamma_peak_dens"],
        "atm_gamma": opt["atm_gamma"],
        "atm_vega": opt["atm_vega"],
        "atm_theta": opt["atm_theta"],
        "oi_put_call": round(opt["put_oi_total"] / opt["call_oi_total"], 2)
        if opt["call_oi_total"]
        else None,
        "call_oi_total": opt["call_oi_total"],
        "put_oi_total": opt["put_oi_total"],
        "net_gex_usd_1pct": opt["net_gex_usd_1pct"],
        "oi_scope": f"USO_{expiry}_mapped_to_CL",
        "futures_backwardation": [],
        "blockers": [
            "Not CME LO listings; USO equity option mids mapped by F_CL/F_USO",
            "range (session high-low) not sourced; null",
        ],
        "source_url": "https://finance.yahoo.com/quote/USO/options + https://finance.yahoo.com/quote/CL=F",
        "root": "USO→CL",
        "settle_date": trade_date,
        "extract_date": asof_page,
        "scale": opt["scale"],
        "F_uso": opt["F_uso"],
        "S_uso": opt["S_uso"],
        "wti": pub["wti_last"],
        "ovx": pub["ovx_last"],
    }
    summ = {
        "source": SRC,
        "asof": asof_page,
        "trade_date": trade_date,
        "F": F,
        "ref_vol": opt["atm_iv"],
        "rr_25d": opt["rr_25d"],
        "call_wall": opt["call_wall"],
        "put_wall": opt["put_wall"],
        "expiry": "USO→CL",
        "expiry_date": expiry,
        "dte": opt["dte"],
        "n_rows": opt["n_rows"],
        "oi_matched": opt["n_oi"],
        "scale": opt["scale"],
        "S_uso": opt["S_uso"],
        "F_uso": opt["F_uso"],
        "tot_oi": opt["tot_oi"],
        "quality": opt["quality"],
        "blockers": snap["blockers"],
        "session_cutoff": cutoff,
    }
    uso_options = {
        "asof": opt["as_of"],
        "spot": opt["S_uso"],
        "expiry": expiry,
        "dte": opt["dte"],
        "atm_strike": round(
            min(opt["rows"], key=lambda r: abs(r["strike_uso"] - opt["F_uso"]))["strike_uso"], 2
        )
        if opt["rows"]
        else None,
        "atm_iv": opt["atm_iv"],
        "rr25": opt["rr_25d"],
        "rr_detail": {
            "vol_25c": opt["vol_25c"],
            "vol_25p": opt["vol_25p"],
            "note": "call IV − put IV (same as latest_snapshot.rr_25d)",
        },
        "call_wall": opt["uso_call_wall"],
        "put_wall": opt["uso_put_wall"],
        "call_wall_dens": opt["call_wall_dens"],
        "put_wall_dens": opt["put_wall_dens"],
        "atm_gamma": opt["atm_gamma"],
        "atm_vega": opt["atm_vega"],
        "atm_theta": opt["atm_theta"],
        "call_oi": float(opt["call_oi_total"]),
        "put_oi": float(opt["put_oi_total"]),
        "put_call_oi_ratio": snap["oi_put_call"],
        "smile": opt["smile"],
        "gex": opt["gex_uso"],
        "meta": {
            "source": SRC,
            "source_detail": SRC_DETAIL,
            "scale_to_cl": opt["scale"],
            "F_cl": F,
            "F_uso": opt["F_uso"],
        },
        "source": SRC,
    }
    snap["uso_options"] = {
        "asof": uso_options["asof"],
        "atm_iv": uso_options["atm_iv"],
        "rr25": uso_options["rr25"],
        "call_wall": uso_options["call_wall"],
        "put_wall": uso_options["put_wall"],
        "expiry": expiry,
        "dte": opt["dte"],
        "spot": opt["S_uso"],
    }
    for r in rows:
        if r["date"] == trade_date:
            r["uso_atm_iv"] = opt["atm_iv"]
            r["uso_rr25"] = opt["rr_25d"]
    chain_js = []
    for r in opt["rows"]:
        if abs(float(r["strike"]) - F) > 25:
            continue
        chain_js.append(
            {
                "strike": r["strike"],
                "call": r["call"],
                "put": r["put"],
                "call_settle": r["call_settle"],
                "put_settle": r["put_settle"],
                "vol": r["vol"],
                "call_delta": r["call_delta"],
                "put_delta": r["put_delta"],
                "gamma": r["gamma"],
                "vega": r["vega"],
                "theta": r["theta"],
                "straddle": r["straddle"],
                "call_oi": r["call_oi"],
                "put_oi": r["put_oi"],
                "call_volume": r["call_volume"],
                "put_volume": r["put_volume"],
                "dens_call": r["dens_call"],
                "dens_put": r["dens_put"],
                "dens_total": r["dens_total"],
            }
        )
    s = dict(base)
    s["series"] = rows
    s["as_of"] = trade_date
    s["start"] = rows[0]["date"]
    s["end"] = trade_date
    notes = dict(s.get("notes") or {})
    notes.update(
        {
            "wti": pub["sources"]["wti"],
            "ovx": pub["sources"]["ovx"],
            "uso_atm_iv": "USO ATM IV (%) from Yahoo v7 options (free), first expiry DTE>5",
            "uso_rr25": "USO→CL mapped 25Δ RR = call IV − put IV (vol pts); equity options proxy, not CME LO",
            "uso_options": SRC_DETAIL,
            "quikstrike_refresh": f"{SRC} {expiry} scale={opt['scale']}",
        }
    )
    s["notes"] = notes
    s["uso_options"] = uso_options
    s["quikstrike"] = {
        "meta": {
            "asof": asof_page,
            "expiry": "USO→CL",
            "expiry_date": expiry,
            "F": F,
            "ref_vol": opt["atm_iv"],
            "rr_25d": opt["rr_25d"],
            "n_chain": len(chain_js),
            "n_extract_rows": opt["n_rows"],
            "source": SRC,
            "scale": opt["scale"],
        },
        "chain": chain_js,
    }
    latest = dict(s.get("latest_snapshot") or {})
    for k, v in snap.items():
        latest[k] = v
    latest["wti"] = pub["wti_last"]
    latest["ovx"] = pub["ovx_last"]
    s["latest_snapshot"] = latest
    if "wti_scorecard" in base:
        s["wti_scorecard"] = base["wti_scorecard"]
    if "multi_pref_matrix" in base:
        s["multi_pref_matrix"] = base["multi_pref_matrix"]

    def dump(name, obj):
        (out_dir / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")

    dump("quikstrike_extract.json", extract)
    dump("quikstrike_snapshot.json", snap)
    dump("quikstrike_refresh_summary.json", summ)
    dump("public_refresh_summary.json", pub)
    dump("series_3y.json", s)
    (out_dir / "series.js").write_text(
        "window.OIL_DASHBOARD_DATA = " + json.dumps(s, ensure_ascii=False) + ";\n"
    )
    gex_fields = [
        "strike",
        "call",
        "put",
        "call_settle",
        "put_settle",
        "vol",
        "call_delta",
        "put_delta",
        "gamma",
        "vega",
        "theta",
        "straddle",
        "call_oi",
        "put_oi",
        "call_volume",
        "put_volume",
        "dens_call",
        "dens_put",
        "dens_total",
        "gex_usd_1pct",
    ]
    with (out_dir / "quikstrike_gex.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=gex_fields, extrasaction="ignore")
        w.writeheader()
        for r in opt["rows"]:
            w.writerow({k: r.get(k) for k in gex_fields})
    print(
        json.dumps(
            {
                "ok": True,
                "trade_date": trade_date,
                "as_of": trade_date,
                "F": F,
                "S_uso": opt["S_uso"],
                "F_uso": opt["F_uso"],
                "scale": opt["scale"],
                "expiry": expiry,
                "dte": opt["dte"],
                "atm_vol": opt["atm_iv"],
                "rr_25d": opt["rr_25d"],
                "call_wall": opt["call_wall"],
                "put_wall": opt["put_wall"],
                "n_rows": opt["n_rows"],
                "n_chain": len(chain_js),
                "tot_oi": opt["tot_oi"],
                "ovx": pub["ovx_last"],
                "quality": opt["quality"],
                "out_dir": str(out_dir),
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )


def main():
    ap = argparse.ArgumentParser(description="Refresh main OIL-dashboard with free USO→CL mapped data")
    ap.add_argument("--out-dir", default=str(ROOT / "data"))
    ap.add_argument("--base-series", default=str(ROOT / "data" / "series_3y.json"))
    ap.add_argument("--cutoff", default=None, help="YYYY-MM-DD settled session override")
    args = ap.parse_args()
    out_dir = Path(args.out_dir)
    base_path = Path(args.base_series)
    if not base_path.exists():
        die(f"base series not found: {base_path}")
    base = json.loads(base_path.read_text())
    pro = load_pro()
    cutoff = args.cutoff or pro.last_completed_us_session()
    print(f"session cutoff (settled): {cutoff}", flush=True)
    opener, crumb = pro.make_yahoo_session()
    print(f"yahoo crumb={'OK' if crumb else 'NONE'}", flush=True)
    try:
        cl_bars = pro.pull_yahoo_ohlcv("CL=F", rng="5y", opener=opener, cutoff_date=cutoff)
    except Exception as e:
        die(f"CL=F fetch failed: {e}")
    if len(cl_bars) < 60:
        die(f"CL=F bars too few: {len(cl_bars)}")
    if cl_bars[-1]["date"] > cutoff:
        die(f"CL last bar {cl_bars[-1]['date']} > cutoff {cutoff}")
    if cl_bars[-1]["date"] < cutoff:
        print(
            f"warn: CL last bar {cl_bars[-1]['date']} < cutoff {cutoff}; using last bar",
            flush=True,
        )
    cboe, yovx = pull_ovx(pro, opener, cutoff)
    rows, pub = build_public_series(pro, base, cl_bars, cboe, yovx, cutoff)
    F_cl = float(pub["wti_last"])
    close_ts = pro.session_close_timestamp(pub["as_of"])
    opt = solve_uso_mapped(pro, opener, crumb, F_cl, close_ts)
    if opt["n_rows"] < 10 or opt["call_oi_total"] <= 0 or opt["put_oi_total"] <= 0:
        die(
            f"option output incomplete: n_rows={opt['n_rows']} oi={opt['call_oi_total']}/{opt['put_oi_total']}"
        )
    write_outputs(pro, out_dir, base, rows, pub, opt, cutoff)


if __name__ == "__main__":
    main()
