"""
台指期 (TXFF) / 台股大盤 (^TWII) 即時多空力道看盤系統 - Streamlit Cloud 版 (streamlit_app.py)
支援手機響應式介面、雙標的切換、自訂更新頻率 (10s/20s/30s/1m/5m) 與 ZigZag 參數微調。
"""

import asyncio
import json
import threading
from typing import Dict, Tuple

import streamlit as st
import streamlit.components.v1 as components

from crawler import TaiexMarketService, get_bucket_start_ts
from indicators import (
    DEFAULT_THRESHOLDS,
    _run_wave_state_machine,
    calculate_dynamic_threshold,
    evaluate_all_timeframes,
    evaluate_taiji_resonance,
)

st.set_page_config(
    page_title="台股陰陽波段觀測",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# 深色看盤室樣式與手機響應式排版
st.markdown(
    """
    <style>
      .stApp {
        background-color: #070b14;
        color: #f8fafc;
      }
      /* 強制所有原生元件文字在手機深色背景上保持高對比亮色 */
      .stSelectbox label, .stSelectbox p,
      .stTextInput label, .stTextInput input,
      .stButton button, .stCaption, .stCaption p,
      .stCheckbox label, .stCheckbox p {
        color: #f8fafc !important;
      }
      /* 台指期 / 個股 選項與 太極選股 標題統一放大白色 */
      div[data-testid="stRadio"] label p,
      div[data-testid="stRadio"] label span,
      div[data-testid="stExpander"] summary p,
      div[data-testid="stExpander"] summary span {
        font-size: 18px !important;
        font-weight: 800 !important;
        color: #f8fafc !important;
      }
      div[data-testid="stRadio"] > div[role="radiogroup"] {
        flex-direction: row !important;
        flex-wrap: wrap !important;
        gap: 18px !important;
      }
      /* 手機直立 RWD：太極選股 條件(轉陽/轉陰/開始查詢)強制維持同一列 */
      div[data-testid="stExpanderDetails"] div[data-testid="stHorizontalBlock"] {
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        align-items: center !important;
        gap: 6px !important;
      }
      div[data-testid="stExpanderDetails"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
        min-width: 0 !important;
      }
      .pick-btn {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        padding: 4px 10px;
        border-radius: 6px;
        background: #1e293b;
        border: 1px solid #475569;
        color: #f8fafc !important;
        font-weight: 700;
        font-size: 12.5px;
        text-decoration: none !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
        transition: background 0.15s, border-color 0.15s, transform 0.1s;
      }
      .pick-btn:hover {
        background: #334155;
        border-color: #38bdf8;
      }
      .pick-btn:active {
        transform: scale(0.96);
      }
      .stTextInput input {
        background-color: #0f172a !important;
        border: 1px solid #334155 !important;
      }
      .stButton button {
        background-color: #1e293b !important;
        border: 1px solid #334155 !important;
      }
      .stButton button:hover {
        background-color: #334155 !important;
      }
      .block-container {
        padding-top: 3.2rem;
        padding-bottom: 1.5rem;
        max-width: 1100px;
      }
      .quote-card {
        background: #0f172a;
        border: 1px solid #1e293b;
        border-radius: 12px;
        padding: 16px 20px;
        margin-bottom: 14px;
      }
      .outlook-card {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        padding: 8px 12px;
        border-radius: 10px;
        flex: 1 1 340px;
        max-width: 560px;
        min-width: 0;
        box-sizing: border-box;
      }
      .outlook-text {
        min-width: 0;
        flex: 1;
      }
      @media (max-width: 640px) {
        .quote-card {
          padding: 12px 14px;
        }
        .outlook-card {
          flex: 1 1 100%;
          max-width: 100%;
          padding: 8px 10px;
          gap: 8px;
        }
      }
      .matrix-card {
        background: #0f172a;
        border: 1px solid #1e293b;
        border-radius: 12px;
        overflow: hidden;
      }
      .tf-row {
        display: flex;
        flex-direction: column;
        gap: 10px;
        padding: 12px 16px;
        border-bottom: 1px solid #1e293b;
      }
      .tf-row:last-child { border-bottom: none; }
      .tf-header {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 10px;
      }
      .tf-chart-wrap {
        width: 100%;
      }
      .badge-bull {
        display: inline-block; width: 54px; padding: 4px 0; border-radius: 6px;
        background: #e11d48; color: #fff; font-weight: 800; font-size: 14px; text-align: center;
      }
      .badge-bear {
        display: inline-block; width: 54px; padding: 4px 0; border-radius: 6px;
        background: #059669; color: #fff; font-weight: 800; font-size: 14px; text-align: center;
      }
      .badge-flat {
        display: inline-block; width: 54px; padding: 4px 0; border-radius: 6px;
        background: #334155; color: #f8fafc; font-weight: 800; font-size: 14px; text-align: center;
      }
      .bar-track {
        position: relative;
        height: 34px;
        background: #020617;
        border: 1px solid #1e293b;
        border-radius: 8px;
        overflow: hidden;
      }
      .bar-zero {
        position: absolute; top: 0; bottom: 0; left: 50%;
        width: 2px; background: rgba(203,213,225,0.85); transform: translateX(-50%); z-index: 2;
      }
      .bar-fill-bull {
        position: absolute; top: 4px; bottom: 4px; left: 50%;
        background: linear-gradient(90deg, #e11d48, #f43f5e);
        border-radius: 0 4px 4px 0;
        display: flex; align-items: center; justify-content: flex-end; padding-right: 8px;
        color: #fff; font-size: 13px; font-weight: 800; white-space: nowrap;
      }
      .bar-fill-bear {
        position: absolute; top: 4px; bottom: 4px; right: 50%;
        background: linear-gradient(270deg, #059669, #10b981);
        border-radius: 4px 0 0 4px;
        display: flex; align-items: center; justify-content: flex-start; padding-left: 8px;
        color: #fff; font-size: 13px; font-weight: 800; white-space: nowrap;
      }
      .bar-weak-bull {
        position: absolute; top: 6px; bottom: 6px; left: 50%; width: 6.25%;
        background: rgba(71,85,105,0.8); border-right: 2px solid #fb7185; border-radius: 0 3px 3px 0;
      }
      .bar-weak-bear {
        position: absolute; top: 6px; bottom: 6px; right: 50%; width: 6.25%;
        background: rgba(71,85,105,0.8); border-left: 2px solid #34d399; border-radius: 3px 0 0 3px;
      }
      .tabular { font-variant-numeric: tabular-nums; }
      @keyframes pulseGlow {
        0%, 100% { opacity: 1; transform: scale(1); }
        50% { opacity: 0.55; transform: scale(1.18); }
      }
      .rev-bull {
        display: inline-flex; align-items: center; gap: 6px; margin-top: 5px;
        padding: 3px 10px; border-radius: 999px; font-size: 13px; font-weight: 700;
        background: rgba(225,29,72,0.22); color: #fecdd3; border: 1px solid rgba(244,63,94,0.65);
      }
      .rev-bear {
        display: inline-flex; align-items: center; gap: 6px; margin-top: 5px;
        padding: 3px 10px; border-radius: 999px; font-size: 13px; font-weight: 700;
        background: rgba(5,150,105,0.22); color: #a7f3d0; border: 1px solid rgba(16,185,129,0.65);
      }
      .rev-taiji-bull {
        background: linear-gradient(90deg, rgba(225,29,72,0.38), rgba(244,63,94,0.2));
        border: 1.5px solid #fb7185;
        box-shadow: 0 0 12px rgba(244,63,94,0.45);
        color: #fff1f2;
      }
      .rev-taiji-bear {
        background: linear-gradient(90deg, rgba(5,150,105,0.38), rgba(16,185,129,0.2));
        border: 1.5px solid #34d399;
        box-shadow: 0 0 12px rgba(16,185,129,0.45);
        color: #ecfdf5;
      }
      .dot-red {
        width: 8px; height: 8px; border-radius: 50%; background: #f43f5e;
        box-shadow: 0 0 8px #f43f5e; animation: pulseGlow 1.3s infinite;
      }
      .dot-green {
        width: 8px; height: 8px; border-radius: 50%; background: #10b981;
        box-shadow: 0 0 8px #10b981; animation: pulseGlow 1.3s infinite;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def get_market_runtime(_version: str = "v15") -> Tuple[TaiexMarketService, asyncio.AbstractEventLoop, threading.Lock]:
    """全域共用爬蟲實例與持久事件迴圈，避免多次 asyncio.run() 造成連線池關閉"""
    loop = asyncio.new_event_loop()
    lock = threading.Lock()
    svc = TaiexMarketService()
    with lock:
        loop.run_until_complete(svc.initialize_history())
    return svc, loop, lock


service, _bg_loop, _loop_lock = get_market_runtime("v15")
if (
    not hasattr(service, "ensure_stock_loaded")
    or not hasattr(service, "resolve_stock_query")
    or not hasattr(service, "scan_market_stocks")
    or not hasattr(service, "_screener_30m_cache")
    or not hasattr(service, "_merge_txf_1m_into_target")
    or not hasattr(service, "_close_synced_slot")
):
    st.cache_resource.clear()
    st.rerun()


def run_async(coro):
    with _loop_lock:
        return _bg_loop.run_until_complete(coro)


def _get_1400_anchor_key() -> str:
    """週一至週五台北時間 06:50 與 13:50 切換快取鍵值"""
    from datetime import datetime, timedelta, timezone

    tz_tw = timezone(timedelta(hours=8))
    now_tw = datetime.now(tz_tw)
    hhmm = now_tw.hour * 100 + now_tw.minute
    if now_tw.weekday() < 5:
        if hhmm >= 1350:
            return f"{now_tw.date().isoformat()} 13:50"
        if hhmm >= 650:
            return f"{now_tw.date().isoformat()} 06:50"
    prev_day = now_tw.date() - timedelta(days=1)
    while prev_day.weekday() >= 5:
        prev_day = prev_day - timedelta(days=1)
    return f"{prev_day.isoformat()} 13:50"


def _df_to_candles(df) -> list:
    candles = []
    if df is None or df.empty:
        return candles
    for idx, row in df.iterrows():
        o, h, l, c = row.get("Open"), row.get("High"), row.get("Low"), row.get("Close")
        if any(v is None or v != v for v in (o, h, l, c)):
            continue
        candles.append({
            "timestamp": int(idx.timestamp()),
            "open": round(float(o), 2),
            "high": round(float(h), 2),
            "low": round(float(l), 2),
            "close": round(float(c), 2),
        })
    return candles


def _build_wave_series(candles: list, threshold: float) -> list:
    _, _, transitions = _run_wave_state_machine(candles, threshold=threshold)
    sig_map = {t["abs_idx"]: (1 if t["signal"] == "bull_reversal" else -1) for t in transitions}
    series = []
    cur = 0
    for i in range(len(candles)):
        if i in sig_map:
            cur = sig_map[i]
        series.append(cur)
    return series


def _calc_ma20_series(candles: list) -> list:
    out, s = [], 0.0
    for i, c in enumerate(candles):
        s += c["close"]
        if i >= 20:
            s -= candles[i - 20]["close"]
        out.append((s / 20.0) if i >= 19 else None)
    return out


def _simulate_3m_lots_backtest(
    timeline: list,
    cutoff_ts: int,
    mode: str = "multi_tf",
) -> Dict[str, object]:
    """依指定條件模擬近 3 個月口數進出（multi_tf: 雙陽/陰+2、轉陽/陰+1；ma20_30m: 30K 20T均線濾網±1）"""
    lots = 0
    avg_entry = 0.0
    closed_pnls = []
    for item in timeline:
        ts, close, b_ph, s_ph = item[0], item[1], item[2], item[3]
        ma20 = item[4] if len(item) > 4 else None
        if ts < cutoff_ts:
            continue
        if mode == "ma20_30m":
            if s_ph == "在陽" and (ma20 is None or close >= ma20):
                tgt = 1
            elif s_ph == "在陰" and (ma20 is None or close <= ma20):
                tgt = -1
            else:
                tgt = 0
        else:
            if b_ph == "在陽" and s_ph == "在陽":
                tgt = 2 if (ma20 is None or close >= ma20) else 1
            elif b_ph == "陰動" and s_ph == "在陽":
                tgt = 1
            elif b_ph == "在陰" and s_ph == "在陰":
                tgt = -2 if (ma20 is None or close <= ma20) else -1
            elif b_ph == "陽動" and s_ph == "在陰":
                tgt = -1
            else:
                tgt = 0

        if tgt == lots:
            continue
        if lots != 0:
            if tgt == 0 or (lots * tgt < 0):
                closed_pnls.append((close - avg_entry) * lots)
                lots = 0
                avg_entry = 0.0
            elif abs(tgt) < abs(lots):
                diff = abs(lots) - abs(tgt)
                closed_pnls.append((close - avg_entry) * (diff if lots > 0 else -diff))
                lots = tgt
        if lots == 0 and tgt != 0:
            lots = tgt
            avg_entry = close
        elif lots != 0 and abs(tgt) > abs(lots) and (lots * tgt > 0):
            add = abs(tgt) - abs(lots)
            avg_entry = (avg_entry * abs(lots) + close * add) / abs(tgt)
            lots = tgt

    trades = len(closed_pnls)
    wins = sum(1 for p in closed_pnls if p > 0)
    win_rate = round((wins / trades) * 100.0, 1) if trades > 0 else 0.0
    total_pts = round(sum(closed_pnls), 1)
    if mode == "ma20_30m":
        open_dir = "在陽統計中" if lots > 0 else ("在陰統計中" if lots < 0 else "")
    else:
        open_dir = "雙陽統計中" if lots == 2 else ("轉陽統計中" if lots == 1 else ("雙陰統計中" if lots == -2 else ("轉陰統計中" if lots == -1 else "")))
    open_pts = 0.0
    if lots != 0 and timeline:
        last_close = timeline[-1][1]
        open_pts = round((last_close - avg_entry) * lots, 1)
    return {
        "trades": trades,
        "wins": wins,
        "win_rate": win_rate,
        "points": total_pts,
        "open_dir": open_dir,
        "open_pts": open_pts,
    }


@st.cache_data(show_spinner=False)
def compute_3m_backtest_summary(anchor_key: str, _v: int = 7) -> Dict[str, object]:
    """計算近 3 個月（最多 60 交易日 / ~90 日曆天）台指期 (TXFF) 波段與短線回測數據，週一至五 06:50 / 13:50 更新"""
    import time
    from datetime import datetime, timedelta, timezone
    import yfinance as yf

    tz_tw = timezone(timedelta(hours=8))
    now_tw = datetime.now(tz_tw)

    candles_1d = list(service.candles_by_target.get("TXFF", {}).get("1d") or [])
    txf_30m_live = list(service.candles_by_target.get("TXFF", {}).get("30m") or [])

    df_30m = None
    last_err = None
    for attempt in range(3):
        try:
            ticker = yf.Ticker("^TWII")
            df_30m = ticker.history(period="60d", interval="30m", auto_adjust=False)
            if not candles_1d:
                df_1d = ticker.history(period="1y", interval="1d", auto_adjust=False)
                candles_1d = _df_to_candles(df_1d)
            if df_30m is not None and not df_30m.empty:
                break
        except Exception as e:
            last_err = str(e)
        time.sleep(0.8 * (attempt + 1))

    hist_30m = _df_to_candles(df_30m)
    if txf_30m_live:
        # 保留 60d 歷史前段，並以 TAIFEX 真實當盤(夜盤+日盤)30m 銜接最新走勢
        live_cut = max(txf_30m_live[0]["timestamp"], int((now_tw - timedelta(days=3)).timestamp()))
        live_part = [c for c in txf_30m_live if c["timestamp"] >= live_cut]
        if live_part:
            candles_30m = [c for c in hist_30m if c["timestamp"] < live_part[0]["timestamp"]] + live_part
        else:
            candles_30m = hist_30m or txf_30m_live
    else:
        candles_30m = hist_30m

    if not candles_1d or not candles_30m:
        return {"ok": False, "error": last_err or "無法取得台指期回測歷史資料"}

    cutoff_ts = max(
        candles_30m[0]["timestamp"],
        int((now_tw - timedelta(days=90)).timestamp()),
    )
    start_date = datetime.fromtimestamp(cutoff_ts, tz_tw).strftime("%Y-%m-%d")
    end_date = now_tw.strftime("%Y-%m-%d")

    candles_1wk = TaiexMarketService._resample_candles(candles_1d, "1wk", align_0845=True)
    th_1wk = calculate_dynamic_threshold(candles_1wk, DEFAULT_THRESHOLDS["1wk"])
    th_1d = calculate_dynamic_threshold(candles_1d, DEFAULT_THRESHOLDS["1d"])
    th_30m = calculate_dynamic_threshold(candles_30m, DEFAULT_THRESHOLDS["30m"])
    states_1wk = _build_wave_series(candles_1wk, th_1wk)
    states_1d = _build_wave_series(candles_1d, th_1d)
    states_30m = _build_wave_series(candles_30m, th_30m)
    ma20_1d = _calc_ma20_series(candles_1d)
    ma20_30m = _calc_ma20_series(candles_30m)

    def _phase_of(confirmed_state: int, forming_dir: int) -> str:
        if confirmed_state == 1:
            return "陽動" if forming_dir == -1 else "在陽"
        if confirmed_state == -1:
            return "陰動" if forming_dir == 1 else "在陰"
        return "盤整"

    day_idx_by_bts = {c["timestamp"]: i for i, c in enumerate(candles_1d)}
    wk_idx_by_bts = {c["timestamp"]: i for i, c in enumerate(candles_1wk)}

    wk_open_by_bts = {}
    for c in candles_1d:
        wb = get_bucket_start_ts(c["timestamp"], "1wk", align_0845=True)
        if wb not in wk_open_by_bts:
            wk_open_by_bts[wb] = c["open"]

    swing_tl = []
    for i, c in enumerate(candles_1d):
        ts = c["timestamp"]
        wb = get_bucket_start_ts(ts, "1wk", align_0845=True)
        w_idx = wk_idx_by_bts.get(wb)
        prev_w_st = states_1wk[w_idx - 1] if (w_idx is not None and w_idx > 0) else 0
        w_open = wk_open_by_bts.get(wb, c["open"])
        w_fdir = 1 if c["close"] > w_open else (-1 if c["close"] < w_open else 0)
        swing_tl.append((ts, c["close"], _phase_of(prev_w_st, w_fdir), _phase_of(states_1d[i], 0), ma20_1d[i]))

    day_open_by_bts = {}
    for c in candles_30m:
        db = get_bucket_start_ts(c["timestamp"], "1d", align_0845=True)
        if db not in day_open_by_bts:
            day_open_by_bts[db] = c["open"]

    short_tl = []
    for i, c in enumerate(candles_30m):
        ts = c["timestamp"]
        db = get_bucket_start_ts(ts, "1d", align_0845=True)
        d_idx = day_idx_by_bts.get(db)
        prev_d_st = states_1d[d_idx - 1] if (d_idx is not None and d_idx > 0) else 0
        d_open = day_open_by_bts.get(db, c["open"])
        d_fdir = 1 if c["close"] > d_open else (-1 if c["close"] < d_open else 0)
        short_tl.append((ts, c["close"], _phase_of(prev_d_st, d_fdir), _phase_of(states_30m[i], 0), ma20_30m[i]))

    swing_res = _simulate_3m_lots_backtest(swing_tl, cutoff_ts)
    short_res = _simulate_3m_lots_backtest(short_tl, cutoff_ts)
    ma20_res = _simulate_3m_lots_backtest(short_tl, cutoff_ts, mode="ma20_30m")

    # 計算相對於前一次更新基準（06:50 <-> 13:50）的筆數與點數增減
    try:
        a_dt = datetime.strptime(anchor_key, "%Y-%m-%d %H:%M").replace(tzinfo=tz_tw)
    except Exception:
        a_dt = now_tw
    if (a_dt.hour * 100 + a_dt.minute) >= 1350:
        prev_dt = a_dt.replace(hour=6, minute=50, second=0, microsecond=0)
    else:
        prev_day = a_dt - timedelta(days=1)
        while prev_day.weekday() >= 5:
            prev_day = prev_day - timedelta(days=1)
        prev_dt = prev_day.replace(hour=13, minute=50, second=0, microsecond=0)
    prev_end_ts = int(prev_dt.timestamp())

    prev_swing = _simulate_3m_lots_backtest([x for x in swing_tl if x[0] <= prev_end_ts], cutoff_ts)
    prev_short = _simulate_3m_lots_backtest([x for x in short_tl if x[0] <= prev_end_ts], cutoff_ts)
    prev_ma20 = _simulate_3m_lots_backtest([x for x in short_tl if x[0] <= prev_end_ts], cutoff_ts, mode="ma20_30m")

    swing_res["delta_trades"] = swing_res["trades"] - prev_swing["trades"]
    swing_res["delta_points"] = round(swing_res["points"] - prev_swing["points"], 1)
    short_res["delta_trades"] = short_res["trades"] - prev_short["trades"]
    short_res["delta_points"] = round(short_res["points"] - prev_short["points"], 1)
    ma20_res["delta_trades"] = ma20_res["trades"] - prev_ma20["trades"]
    ma20_res["delta_points"] = round(ma20_res["points"] - prev_ma20["points"], 1)

    return {
        "ok": True,
        "anchor_key": anchor_key,
        "prev_anchor_key": prev_dt.strftime("%Y-%m-%d %H:%M"),
        "period_label": f"{start_date} ~ {end_date}",
        "swing": swing_res,
        "short": short_res,
        "ma20_30m": ma20_res,
    }


def _get_0600_anchor_key() -> str:
    """每日 06:00 鎖定一次投資早報基準，不隨登入時間重算"""
    from datetime import datetime, timedelta, timezone

    tz_tw = timezone(timedelta(hours=8))
    now = datetime.now(tz_tw)
    if now.weekday() < 5 and now.hour >= 6:
        dt = now.replace(hour=6, minute=0, second=0, microsecond=0)
    else:
        dt = (now - timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
        while dt.weekday() >= 5:
            dt = dt - timedelta(days=1)
    return dt.strftime("%Y-%m-%d %H:%M")


@st.cache_data(show_spinner=False)
def _fetch_external_outlook_factors(anchor_key: str, _v: int = 4) -> Dict[str, Any]:
    """依每日 06:00 基準抓取盤勢推演指標（美股、06:00 台幣匯率、外資現貨買賣超、外資期貨未平倉）"""
    from datetime import datetime, timedelta, timezone
    import math
    import httpx
    import yfinance as yf

    tz_tw = timezone(timedelta(hours=8))
    try:
        anchor_dt = datetime.strptime(anchor_key, "%Y-%m-%d %H:%M").replace(tzinfo=tz_tw)
    except Exception:
        anchor_dt = datetime.now(tz_tw).replace(hour=6, minute=0, second=0, microsecond=0)

    out: Dict[str, Any] = {
        "sox_pct": None,
        "ixic_pct": None,
        "tsm_pct": None,
        "twd_rate": None,
        "twd_pct": None,
        "foreign_spot_yi": None,
        "foreign_oi": None,
        "foreign_oi_chg": None,
    }

    us_max_date = anchor_dt.date() - timedelta(days=1)
    for key, sym in (("sox_pct", "^SOX"), ("ixic_pct", "^IXIC"), ("tsm_pct", "TSM")):
        try:
            hist = yf.Ticker(sym).history(period="7d", interval="1d", auto_adjust=False)
            if hist is not None and not hist.empty:
                hist_sub = hist.dropna(subset=["Close"])
                hist_sub = hist_sub[hist_sub.index.date <= us_max_date]
                if len(hist_sub) >= 2:
                    c0 = float(hist_sub["Close"].iloc[-2])
                    c1 = float(hist_sub["Close"].iloc[-1])
                    if math.isfinite(c0) and math.isfinite(c1) and c0 > 0:
                        out[key] = round((c1 - c0) / c0 * 100.0, 2)
        except Exception:
            pass

    try:
        twd_30m = yf.Ticker("TWD=X").history(period="5d", interval="30m", auto_adjust=False)
        twd_1d = yf.Ticker("TWD=X").history(period="7d", interval="1d", auto_adjust=False)
        anchor_ts = anchor_dt.timestamp()
        c1 = None
        if twd_30m is not None and not twd_30m.empty:
            bars_before = [
                (ts.timestamp(), float(row["Close"]))
                for ts, row in twd_30m.iterrows()
                if ts.timestamp() <= anchor_ts + 1800
            ]
            if bars_before:
                c1 = bars_before[-1][1]
        c0 = None
        if twd_1d is not None and not twd_1d.empty:
            prev_1d = twd_1d[twd_1d.index.date < anchor_dt.date()]
            if not prev_1d.empty:
                c0 = float(prev_1d["Close"].iloc[-1])
                if c1 is None:
                    c1 = float(twd_1d["Close"].iloc[-1])
        if c1 is not None and c0 is not None and c0 > 0:
            out["twd_rate"] = round(c1, 2)
            out["twd_pct"] = round((c1 - c0) / c0 * 100.0, 2)
    except Exception:
        pass

    try:
        r_spot = httpx.get(
            "https://www.twse.com.tw/rwd/zh/fund/BFI82U?response=json",
            timeout=6.0,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        if r_spot.status_code == 200:
            rows = (r_spot.json() or {}).get("data") or []
            for row in rows:
                if row and "外資及陸資" in str(row[0]):
                    val_str = str(row[-1]).replace(",", "").strip()
                    out["foreign_spot_yi"] = round(float(val_str) / 1e8, 1)
                    break
    except Exception:
        pass

    try:
        anchor_day_str = anchor_dt.strftime("%Y-%m-%d")
        start_d = (anchor_dt - timedelta(days=10)).strftime("%Y-%m-%d")
        r_oi = httpx.get(
            "https://api.finmindtrade.com/api/v4/data",
            params={"dataset": "TaiwanFuturesInstitutionalInvestors", "data_id": "TX", "start_date": start_d},
            timeout=6.0,
        )
        if r_oi.status_code == 200:
            data = [
                x for x in ((r_oi.json() or {}).get("data") or [])
                if x.get("institutional_investors") == "外資" and str(x.get("date", "")) < anchor_day_str
            ]
            data.sort(key=lambda x: str(x.get("date", "")))
            if data:
                last = data[-1]
                net_last = int(last.get("long_open_interest_balance_volume", 0)) - int(last.get("short_open_interest_balance_volume", 0))
                out["foreign_oi"] = net_last
                if len(data) >= 2:
                    prev = data[-2]
                    net_prev = int(prev.get("long_open_interest_balance_volume", 0)) - int(prev.get("short_open_interest_balance_volume", 0))
                    out["foreign_oi_chg"] = net_last - net_prev
    except Exception:
        pass

    return out


def _extract_txff_night_session(candles_30m: list, anchor_key: str = "") -> Tuple[Optional[float], Optional[float]]:
    """從 TXFF 30 分 K 擷取該日 09:00 基準前最近一次完整夜盤（15:00 ~ 次日 05:00）漲跌點數與幅度%"""
    from datetime import datetime, timedelta, timezone

    if not candles_30m:
        return None, None

    tz_tw = timezone(timedelta(hours=8))
    max_s_key = anchor_key[:10] if anchor_key else ""
    sessions: Dict[str, list] = {}
    for c in candles_30m:
        dt = datetime.fromtimestamp(c["timestamp"], tz_tw)
        hhmm = dt.hour * 100 + dt.minute
        if hhmm >= 1500:
            s_key = dt.strftime("%Y-%m-%d")
        elif hhmm < 500:
            s_key = (dt - timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            continue
        if max_s_key and s_key >= max_s_key:
            continue
        sessions.setdefault(s_key, []).append(c)

    if not sessions:
        return None, None

    latest_key = max(sessions.keys())
    bars = sorted(sessions[latest_key], key=lambda x: x["timestamp"])
    if not bars:
        return None, None

    first_open = float(bars[0]["open"])
    last_close = float(bars[-1]["close"])
    if first_open <= 0:
        return None, None
    chg = round(last_close - first_open, 0)
    pct = round((last_close - first_open) / first_open * 100.0, 2)
    return chg, pct


def _build_outlook_svg(points: list, stroke: str, uid: str = "txf") -> str:
    """產生輕量 SVG 日內走勢示意縮圖（含昨收虛線、路徑與目前時間紅點）"""
    from datetime import datetime, timedelta, timezone

    pts_str = " ".join(f"{x},{y}" for x, y in points)
    area_str = f"0,34 {pts_str} 96,34"
    sx, sy = points[0]
    ex, ey = points[-1]

    now_tw = datetime.now(timezone(timedelta(hours=8)))
    cur_mins = now_tw.hour * 60 + now_tw.minute
    if cur_mins <= 8 * 60 + 45:
        t_ratio = 0.0
    elif cur_mins >= 13 * 60 + 45:
        t_ratio = 1.0
    else:
        t_ratio = (cur_mins - (8 * 60 + 45)) / 300.0

    x_open = points[1][0] if len(points) > 1 else points[0][0]
    x_close = points[-1][0]
    cur_x = x_open + t_ratio * (x_close - x_open)
    cur_y = points[-1][1]
    for i in range(len(points) - 1):
        x1, y1 = points[i]
        x2, y2 = points[i + 1]
        if x1 <= cur_x <= x2 and x2 > x1:
            cur_y = y1 + (cur_x - x1) / (x2 - x1) * (y2 - y1)
            break

    return (
        f'<svg width="96" height="36" viewBox="0 0 96 36" style="display:block;flex-shrink:0;" xmlns="http://www.w3.org/2000/svg">'
        f'<defs><linearGradient id="og_{uid}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{stroke}" stop-opacity="0.32"/>'
        f'<stop offset="100%" stop-color="{stroke}" stop-opacity="0.02"/>'
        f'</linearGradient></defs>'
        f'<line x1="0" y1="18" x2="96" y2="18" stroke="#475569" stroke-width="1" stroke-dasharray="3,2"/>'
        f'<polygon points="{area_str}" fill="url(#og_{uid})"/>'
        f'<polyline points="{pts_str}" fill="none" stroke="{stroke}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="{sx}" cy="{sy}" r="2.2" fill="#cbd5e1"/>'
        f'<circle cx="{ex}" cy="{ey}" r="2.4" fill="{stroke}"/>'
        f'<circle cx="{cur_x:.1f}" cy="{cur_y:.1f}" r="3.4" fill="#ef4444" stroke="#fecaca" stroke-width="1.1"/>'
        f'</svg>'
    )


def _evaluate_market_outlook(candles_30m: list) -> Dict[str, str]:
    """綜合台指夜盤、美股、外資現貨/期貨與台幣匯率產出當日 06:00 投資早報文字與縮圖"""
    import math
    anchor_key = _get_0600_anchor_key()
    ext = _fetch_external_outlook_factors(anchor_key, _v=4)
    night_chg, night_pct = _extract_txff_night_session(candles_30m, anchor_key=anchor_key)

    # 1. 開盤氣勢 (夜盤 + 美股科技/ADR)
    us_vals = [
        (ext.get("tsm_pct"), 0.50),
        (ext.get("sox_pct"), 0.35),
        (ext.get("ixic_pct"), 0.15),
    ]
    us_num = sum(v * w for v, w in us_vals if v is not None and math.isfinite(v))
    us_den = sum(w for v, w in us_vals if v is not None and math.isfinite(v))
    us_comp = (us_num / us_den) if us_den > 0 else None

    open_signal = 0.0
    if night_pct is not None and us_comp is not None:
        open_signal = 0.65 * night_pct + 0.35 * us_comp
    elif night_pct is not None:
        open_signal = night_pct
    elif us_comp is not None:
        open_signal = us_comp

    open_score = 1 if open_signal >= 0.25 else (-1 if open_signal <= -0.25 else 0)

    # 2. 盤中續航力 (外資現貨 + 期貨未平倉增減 + 台幣匯率)
    trend_score = 0.0
    spot_yi = ext.get("foreign_spot_yi")
    if spot_yi is not None:
        if spot_yi >= 80:
            trend_score += 1.5
        elif spot_yi >= 20:
            trend_score += 0.5
        elif spot_yi <= -80:
            trend_score -= 1.5
        elif spot_yi <= -20:
            trend_score -= 0.5

    oi = ext.get("foreign_oi")
    oi_chg = ext.get("foreign_oi_chg")
    if oi_chg is not None:
        if oi_chg >= 1500:
            trend_score += 1.0
        elif oi_chg <= -1500:
            trend_score -= 1.0
    if oi is not None:
        if oi <= -45000:
            trend_score -= 0.5
        elif oi >= 10000:
            trend_score += 0.5

    twd_pct = ext.get("twd_pct")
    if twd_pct is not None:
        if twd_pct <= -0.08:
            trend_score += 1.0
        elif twd_pct >= 0.08:
            trend_score -= 1.0

    # 3. 對應專業期貨走勢劇本
    if open_score >= 1 and trend_score >= 1.0:
        title = "開高走高・偏多架構"
        desc = "夜盤美股強且外資台幣偏多，買盤易續推高點"
        fg, bg, bd, stroke = "#fb7185", "rgba(225,29,72,0.16)", "rgba(244,63,94,0.48)", "#fb7185"
        pts = [(4, 24), (16, 15), (40, 17), (68, 10), (92, 5)]
    elif open_score >= 1 and trend_score <= -1.0:
        title = "開高遇壓・慎防回落"
        desc = "夜盤美股帶動開高，但外資偏空且台幣偏貶，防開高走低"
        fg, bg, bd, stroke = "#fcd34d", "rgba(245,158,11,0.14)", "rgba(251,191,36,0.45)", "#fbbf24"
        pts = [(4, 24), (16, 8), (40, 7), (68, 18), (92, 26)]
    elif open_score >= 1:
        title = "開高震盪・高檔整理"
        desc = "夜盤偏多開高，籌碼匯率中性，易呈高檔橫盤拉鋸"
        fg, bg, bd, stroke = "#fda4af", "rgba(244,63,94,0.11)", "rgba(251,113,133,0.38)", "#fda4af"
        pts = [(4, 24), (16, 12), (42, 9), (68, 14), (92, 11)]
    elif open_score <= -1 and trend_score <= -1.0:
        title = "開低走低・測撐架構"
        desc = "美股夜盤走弱疊加外資台幣偏空，留意下殺測低風險"
        fg, bg, bd, stroke = "#34d399", "rgba(5,150,105,0.16)", "rgba(16,185,129,0.48)", "#34d399"
        pts = [(4, 8), (16, 16), (42, 15), (68, 24), (92, 30)]
    elif open_score <= -1 and trend_score >= 1.0:
        title = "開低承接・震盪走高"
        desc = "雖受夜盤拖累開低，但外資與台幣偏多，低檔具買盤承接"
        fg, bg, bd, stroke = "#38bdf8", "rgba(56,189,248,0.14)", "rgba(56,189,248,0.45)", "#38bdf8"
        pts = [(4, 9), (16, 25), (42, 26), (68, 17), (92, 10)]
    elif open_score <= -1:
        title = "開低震盪・低檔築底"
        desc = "夜盤偏弱低開，籌碼匯率未明顯表態，盤中低檔拉鋸"
        fg, bg, bd, stroke = "#6ee7b7", "rgba(16,185,129,0.11)", "rgba(52,211,153,0.38)", "#6ee7b7"
        pts = [(4, 9), (16, 22), (42, 25), (68, 19), (92, 21)]
    elif trend_score >= 1.0:
        title = "平開偏多・緩步墊高"
        desc = "早盤平盤開出，外資與台幣匯率偏多支撐，易緩步墊高"
        fg, bg, bd, stroke = "#fda4af", "rgba(244,63,94,0.11)", "rgba(251,113,133,0.38)", "#fda4af"
        pts = [(4, 18), (20, 17), (46, 13), (70, 11), (92, 7)]
    elif trend_score <= -1.0:
        title = "平開偏空・震盪壓回"
        desc = "早盤平盤附近，外資偏空且台幣偏貶，反彈易遇調節"
        fg, bg, bd, stroke = "#6ee7b7", "rgba(16,185,129,0.11)", "rgba(52,211,153,0.38)", "#6ee7b7"
        pts = [(4, 16), (20, 17), (46, 21), (70, 23), (92, 27)]
    else:
        title = "平盤開出・區間震盪"
        desc = "夜盤美股與外資匯率力道抵銷，盤勢以區間來回為主"
        fg, bg, bd, stroke = "#e2e8f0", "rgba(51,65,85,0.35)", "rgba(148,163,184,0.40)", "#94a3b8"
        pts = [(4, 18), (24, 13), (48, 22), (72, 14), (92, 18)]

    def _icon(val: Optional[float], invert: bool = False) -> str:
        if val is None or val == 0:
            return '<span style="color:#94a3b8;">▬</span>'
        is_up = val > 0
        bullish = (not is_up) if invert else is_up
        col = "#fb7185" if bullish else "#34d399"
        sym = "▲" if is_up else "▼"
        return f'<span style="color:{col};">{sym}</span>'

    # 4. 精簡四維度數據標籤（含較前日增減圖示）
    chips = []
    if night_chg is not None:
        ns = "+" if night_chg > 0 else ""
        chips.append(f'{_icon(night_chg)}夜盤 {ns}{night_chg:,.0f}')
    if ext.get("sox_pct") is not None:
        sp = ext["sox_pct"]
        chips.append(f'{_icon(sp)}費半 {"+" if sp > 0 else ""}{sp:.1f}%')
    if spot_yi is not None:
        chips.append(f'{_icon(spot_yi)}外資 {"+" if spot_yi > 0 else ""}{spot_yi:,.0f}億')
    if oi is not None:
        oi_label = f"淨多{oi/1e4:.1f}萬" if oi >= 0 else f"淨空{abs(oi)/1e4:.1f}萬"
        if oi_chg is not None and oi_chg != 0:
            if oi < 0:
                chg_ico = '<span style="color:#34d399;">▲</span>' if oi_chg < 0 else '<span style="color:#fb7185;">▼</span>'
            else:
                chg_ico = '<span style="color:#fb7185;">▲</span>' if oi_chg > 0 else '<span style="color:#34d399;">▼</span>'
            oi_delta = f'({chg_ico}{abs(oi_chg):,})'
        else:
            oi_delta = ""
        chips.append(f"期{oi_label}{oi_delta}")
    if ext.get("twd_rate") is not None:
        tp = twd_pct or 0.0
        twd_dir = "貶" if tp >= 0.08 else ("升" if tp <= -0.08 else "平")
        twd_ico = '<span style="color:#34d399;">▲</span>' if tp >= 0.08 else ('<span style="color:#fb7185;">▼</span>' if tp <= -0.08 else '<span style="color:#94a3b8;">▬</span>')
        chips.append(f"台幣 {ext['twd_rate']:.2f}({twd_ico}{twd_dir})")

    return {
        "anchor_date": f"{anchor_key[5:7]}/{anchor_key[8:10]}",
        "title": title,
        "desc": desc,
        "factors": ' <span style="color:#475569;">|</span> '.join(chips) if chips else "載入盤前指標中",
        "fg": fg,
        "bg": bg,
        "bd": bd,
        "svg": _build_outlook_svg(pts, stroke),
    }


def _fmt(val) -> str:
    if val is None:
        return "--"
    return f"{val:,.2f}"


def _pattern_svg(pattern: str) -> str:
    """回傳對應太極陰陽 / 反轉型態的迷你 K 線與波浪 SVG 圖示 (32x22)"""
    svgs = {
        "鎚子": '<svg width="32" height="22" viewBox="0 0 28 20"><line x1="14" y1="2" x2="14" y2="18" stroke="#fb7185" stroke-width="1.8"/><rect x="10" y="2" width="8" height="5" rx="1" fill="#f43f5e"/></svg>',
        "多頭吞噬": '<svg width="32" height="22" viewBox="0 0 28 20"><rect x="5" y="6" width="6" height="7" rx="1" fill="#10b981"/><line x1="19" y1="1" x2="19" y2="19" stroke="#fb7185" stroke-width="1.5"/><rect x="15" y="2" width="8" height="16" rx="1" fill="#f43f5e"/></svg>',
        "多頭貫穿": '<svg width="32" height="22" viewBox="0 0 28 20"><rect x="5" y="3" width="6" height="12" rx="1" fill="#10b981"/><line x1="2" y1="9" x2="26" y2="9" stroke="#fbbf24" stroke-width="1" stroke-dasharray="2,2"/><rect x="16" y="6" width="7" height="12" rx="1" fill="#f43f5e"/></svg>',
        "多頭島型反轉": '<svg width="32" height="22" viewBox="0 0 28 20"><rect x="2" y="2" width="5" height="6" rx="1" fill="#10b981"/><rect x="11.5" y="13" width="5" height="5" rx="1" fill="#fbbf24"/><rect x="21" y="2" width="5" height="7" rx="1" fill="#f43f5e"/><line x1="1" y1="10.5" x2="27" y2="10.5" stroke="#fbbf24" stroke-width="1" stroke-dasharray="2,2"/></svg>',
        "破底翻": '<svg width="32" height="22" viewBox="0 0 28 20"><line x1="2" y1="12" x2="26" y2="12" stroke="#94a3b8" stroke-width="1.2" stroke-dasharray="2,2"/><path d="M3,8 Q10,19 16,13 T25,4" fill="none" stroke="#f43f5e" stroke-width="2" stroke-linecap="round"/><polyline points="21,4 25,4 25,8" fill="none" stroke="#f43f5e" stroke-width="1.8" stroke-linecap="round"/></svg>',
        "流星": '<svg width="32" height="22" viewBox="0 0 28 20"><line x1="14" y1="2" x2="14" y2="18" stroke="#34d399" stroke-width="1.8"/><rect x="10" y="13" width="8" height="5" rx="1" fill="#10b981"/></svg>',
        "吊人": '<svg width="32" height="22" viewBox="0 0 28 20"><line x1="14" y1="2" x2="14" y2="18" stroke="#34d399" stroke-width="1.8"/><rect x="10" y="2" width="8" height="5" rx="1" fill="#10b981"/></svg>',
        "空頭吞噬": '<svg width="32" height="22" viewBox="0 0 28 20"><rect x="5" y="6" width="6" height="7" rx="1" fill="#f43f5e"/><line x1="19" y1="1" x2="19" y2="19" stroke="#34d399" stroke-width="1.5"/><rect x="15" y="2" width="8" height="16" rx="1" fill="#10b981"/></svg>',
        "烏雲罩日": '<svg width="32" height="22" viewBox="0 0 28 20"><rect x="5" y="5" width="6" height="12" rx="1" fill="#f43f5e"/><line x1="2" y1="11" x2="26" y2="11" stroke="#fbbf24" stroke-width="1" stroke-dasharray="2,2"/><rect x="16" y="2" width="7" height="12" rx="1" fill="#10b981"/></svg>',
        "空頭島型反轉": '<svg width="32" height="22" viewBox="0 0 28 20"><rect x="2" y="12" width="5" height="6" rx="1" fill="#f43f5e"/><rect x="11.5" y="2" width="5" height="5" rx="1" fill="#fbbf24"/><rect x="21" y="11" width="5" height="7" rx="1" fill="#10b981"/><line x1="1" y1="9.5" x2="27" y2="9.5" stroke="#fbbf24" stroke-width="1" stroke-dasharray="2,2"/></svg>',
        "假突破翻黑": '<svg width="32" height="22" viewBox="0 0 28 20"><line x1="2" y1="8" x2="26" y2="8" stroke="#94a3b8" stroke-width="1.2" stroke-dasharray="2,2"/><path d="M3,12 Q10,1 16,7 T25,16" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round"/><polyline points="21,16 25,16 25,12" fill="none" stroke="#10b981" stroke-width="1.8" stroke-linecap="round"/></svg>',
        "連2陽K": '<svg width="32" height="22" viewBox="0 0 28 20"><rect x="6" y="9" width="6" height="8" rx="1" fill="#f43f5e"/><rect x="16" y="4" width="6" height="10" rx="1" fill="#f43f5e"/></svg>',
        "連2陰K": '<svg width="32" height="22" viewBox="0 0 28 20"><rect x="6" y="4" width="6" height="8" rx="1" fill="#10b981"/><rect x="16" y="7" width="6" height="10" rx="1" fill="#10b981"/></svg>',
        "突破轉陰高點": '<svg width="32" height="22" viewBox="0 0 28 20"><line x1="2" y1="10" x2="26" y2="10" stroke="#94a3b8" stroke-width="1.2" stroke-dasharray="2,2"/><rect x="6" y="10" width="5" height="7" rx="1" fill="#10b981"/><rect x="16" y="3" width="6" height="11" rx="1" fill="#f43f5e"/></svg>',
        "跌破轉陽低點": '<svg width="32" height="22" viewBox="0 0 28 20"><line x1="2" y1="10" x2="26" y2="10" stroke="#94a3b8" stroke-width="1.2" stroke-dasharray="2,2"/><rect x="6" y="3" width="5" height="7" rx="1" fill="#f43f5e"/><rect x="16" y="6" width="6" height="11" rx="1" fill="#10b981"/></svg>',
    }
    return svgs.get(pattern, "")


def _fmt_short_time(mt: str) -> str:
    """將 '2026-11-28 04:59:59' 精簡為 '11/28 04:59'（不含年度與秒數）"""
    if not mt:
        return "--"
    import re
    s = str(mt).strip().replace("-", "/")
    m = re.search(r"(\d{1,2}/\d{1,2})\s+(\d{1,2}:\d{2})", s)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return s


def _status_icon_only(status: str, pattern: str) -> str:
    """回傳表格第1列用的陰陽狀態圖示 HTML"""
    if status == "陽":
        svg = _pattern_svg(pattern) if pattern else ""
        if svg:
            return f'<span class="rev-bull rev-taiji-bull" style="margin-top:0;padding:2px 6px;"><span class="dot-red"></span>{svg}</span>'
        return '<span class="dot-red" style="display:inline-block;"></span>'
    if status == "陰":
        svg = _pattern_svg(pattern) if pattern else ""
        if svg:
            return f'<span class="rev-bear rev-taiji-bear" style="margin-top:0;padding:2px 6px;"><span class="dot-green"></span>{svg}</span>'
        return '<span class="dot-green" style="display:inline-block;"></span>'
    return '<span class="badge-flat" style="width:auto;padding:2px 6px;font-size:11px;">盤整</span>'


def _status_bars_text(status: str, bars: int = None, unit: str = "") -> str:
    """回傳表格第2列用的已在陽/陰週數或日數"""
    if bars is None or status not in ("陽", "陰"):
        return ""
    col = "#fda4af" if status == "陽" else "#6ee7b7"
    return f'<span style="font-size:11.5px;font-weight:800;color:{col};">{bars}{unit}</span>'


top_bar_ph = st.empty()
top_bar_ph.markdown(
    '<div class="tabular" style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px;">'
    '<span style="padding:3px 10px;border-radius:999px;font-size:13px;font-weight:700;background:rgba(245,158,11,0.18);color:#fcd34d;">--</span>'
    '<span style="font-size:13px;color:#cbd5e1;">資料：--</span>'
    '</div>',
    unsafe_allow_html=True,
)

with st.expander("🔍 太極選股", expanded=False):
    qc1, qc2, qc3 = st.columns([1, 1, 1])
    with qc1:
        chk_swing_bull = st.checkbox("波段雙陽", value=False, help="週在陽 ＋ 日在陽")
    with qc2:
        chk_bias_bull = st.checkbox("波段轉陽", value=False, help="週陰動 ＋ 日在陽")
    with qc3:
        chk_short_bull = st.checkbox("短線雙陽", value=False, help="日在陽 ＋ 30分在陽")

    qc4, qc5, qc6 = st.columns([1, 1, 1])
    with qc4:
        chk_swing_bear = st.checkbox("波段雙陰", value=False, help="週在陰 ＋ 日在陰")
    with qc5:
        chk_bias_bear = st.checkbox("波段轉陰", value=False, help="週陽動 ＋ 日在陰")
    with qc6:
        chk_short_bear = st.checkbox("短線雙陰", value=False, help="日在陰 ＋ 30分在陰")

    ql1, ql2 = st.columns([1.1, 1.4])
    with ql1:
        min_lots_opt = st.selectbox(
            "最低成交張數",
            options=[0, 1000, 3000, 5000, 10000],
            index=1,
            format_func=lambda x: "不限" if x == 0 else f"≥ {x:,} 張",
        )
    with ql2:
        scan_clicked = st.button("開始查詢", use_container_width=True)

    need_30m = chk_short_bull or chk_short_bear

    if scan_clicked:
        spin_msg = (
            "正在掃描大中型股（0050 / 0051 成分股）週 / 日 / 30分 K 線..."
            if need_30m
            else "正在掃描大中型股（0050 / 0051 成分股）週 / 日 K 線..."
        )
        with st.spinner(spin_msg):
            st.session_state["screener_all"] = run_async(
                service.scan_market_stocks(min_lots=0, include_30m=need_30m)
            )
            st.session_state["screener_has_30m"] = need_30m

    screener_all = st.session_state.get("screener_all")
    if screener_all is not None:
        all_rows = screener_all.get("matched", [])
        has_30m_data = bool(st.session_state.get("screener_has_30m")) and any(
            r.get("30分狀態") for r in all_rows
        )
        any_selected = (
            chk_swing_bull
            or chk_bias_bull
            or chk_short_bull
            or chk_swing_bear
            or chk_bias_bear
            or chk_short_bear
        )
        if need_30m and not has_30m_data:
            st.info("已勾選短線條件，請點選「開始查詢」載入 30分K 資料。")

        filtered = []
        for r in all_rows:
            if (r.get("成交張數") or 0) < min_lots_opt:
                continue
            wk_ph = r.get("週陰陽態") or ("在陽" if r["週狀態"] == "陽" else ("在陰" if r["週狀態"] == "陰" else "盤整"))
            is_swing_bull = (r["週狀態"] == "陽") and (r["日狀態"] == "陽")
            is_bias_bull = (wk_ph == "陰動") and (r["日狀態"] == "陽")
            is_short_bull = (r["日狀態"] == "陽") and (r.get("30分狀態") == "陽")
            is_swing_bear = (r["週狀態"] == "陰") and (r["日狀態"] == "陰")
            is_bias_bear = (wk_ph == "陽動") and (r["日狀態"] == "陰")
            is_short_bear = (r["日狀態"] == "陰") and (r.get("30分狀態") == "陰")

            if any_selected:
                matched_cond = (
                    (chk_swing_bull and is_swing_bull)
                    or (chk_bias_bull and is_bias_bull)
                    or (chk_short_bull and is_short_bull)
                    or (chk_swing_bear and is_swing_bear)
                    or (chk_bias_bear and is_bias_bear)
                    or (chk_short_bear and is_short_bear)
                )
                if not matched_cond:
                    continue
            filtered.append(r)

        st.caption(f"符合條件：{len(filtered)} 檔（共 {len(all_rows)} 檔大中型股）")
        if filtered:
            trs = []
            for r in filtered:
                chg = r.get("漲跌")
                p_col = "#fb7185" if (chg is not None and chg > 0) else ("#34d399" if (chg is not None and chg < 0) else "#e2e8f0")
                wk_icon = _status_icon_only(r["週狀態"], r.get("週型態名", ""))
                d_icon = _status_icon_only(r["日狀態"], r.get("日型態名", ""))
                wk_cnt = _status_bars_text(r["週狀態"], r.get("週距今"), "週")
                d_cnt = _status_bars_text(r["日狀態"], r.get("日距今"), "日")
                m30_td_top = ""
                m30_td_bot = ""
                if has_30m_data:
                    m30_st = r.get("30分狀態") or "盤整"
                    m30_icon = _status_icon_only(m30_st, r.get("30分型態名", ""))
                    m30_cnt = _status_bars_text(m30_st, r.get("30分距今"), "K")
                    m30_td_top = f'<td style="padding:6px 4px 2px 4px;text-align:center;">{m30_icon}</td>'
                    m30_td_bot = f'<td style="padding:0 4px 6px 4px;text-align:center;">{m30_cnt}</td>'
                trs.append(
                    f'<tr style="border-top:1px solid #1e293b;">'
                    f'<td style="padding:6px 6px 2px 6px;white-space:nowrap;">'
                    f'<a href="?pick_stock={r["代號"]}" target="_self" class="pick-btn">{r["代號"]}</a>'
                    f'</td>'
                    f'<td style="padding:6px 6px 2px 6px;font-weight:800;color:{p_col};text-align:right;white-space:nowrap;">{_fmt(r["收盤價"])}</td>'
                    f'<td style="padding:6px 4px 2px 4px;text-align:center;">{wk_icon}</td>'
                    f'<td style="padding:6px 4px 2px 4px;text-align:center;">{d_icon}</td>'
                    f'{m30_td_top}'
                    f'</tr>'
                    f'<tr>'
                    f'<td style="padding:0 6px 6px 8px;white-space:nowrap;">'
                    f'<a href="?pick_stock={r["代號"]}" target="_self" style="color:#cbd5e1;font-size:12px;font-weight:600;text-decoration:none;">{r["名稱"]}</a>'
                    f'</td>'
                    f'<td style="padding:0 6px 6px 6px;"></td>'
                    f'<td style="padding:0 4px 6px 4px;text-align:center;">{wk_cnt}</td>'
                    f'<td style="padding:0 4px 6px 4px;text-align:center;">{d_cnt}</td>'
                    f'{m30_td_bot}'
                    f'</tr>'
                )
            m30_th = '<th style="padding:7px 4px;text-align:center;">30分</th>' if has_30m_data else ""
            table_html = (
                '<div style="max-height:380px;overflow-y:auto;border:1px solid #1e293b;border-radius:10px;background:#0f172a;">'
                '<table class="tabular" style="width:100%;border-collapse:collapse;font-size:12.5px;">'
                '<thead><tr style="background:#020617;color:#94a3b8;font-size:11.5px;">'
                '<th style="padding:7px 6px;text-align:left;">代號/名稱</th>'
                '<th style="padding:7px 6px;text-align:right;">收盤價</th>'
                '<th style="padding:7px 4px;text-align:center;">週</th>'
                '<th style="padding:7px 4px;text-align:center;">日</th>'
                f'{m30_th}'
                '</tr></thead>'
                f'<tbody>{"".join(trs)}</tbody>'
                '</table></div>'
            )
            st.markdown(table_html, unsafe_allow_html=True)
        else:
            st.info("目前條件下無符合個股。")

# 處理從太極選股點擊個股代號的跳轉
picked_code = st.query_params.get("pick_stock", "")
if picked_code:
    st.session_state["target_choice"] = "STOCK"
    st.session_state["stock_code"] = str(picked_code).strip().upper()
    st.session_state["auto_force_stock"] = True
    st.query_params.clear()

# 頂部控制列
target_choice = st.radio(
    "監控標的",
    options=["TXFF", "STOCK"],
    format_func=lambda x: "台指期 (TXFF)" if x == "TXFF" else "個股",
    horizontal=True,
    label_visibility="collapsed",
    key="target_choice",
)
force_clicked = bool(st.session_state.pop("auto_force_stock", False))

stock_code_input = ""
if target_choice == "STOCK":
    sc1, sc2 = st.columns([3, 1])
    with sc1:
        raw_input = st.text_input(
            "台股代號或股名",
            value=st.session_state.get("stock_code", ""),
            placeholder="輸入台股代號或股名 (例: 2330、台積電、定穎)",
            label_visibility="collapsed",
        ).strip()
        if raw_input:
            resolved_code = run_async(service.resolve_stock_query(raw_input))
            if resolved_code and resolved_code != raw_input:
                st.session_state["stock_code"] = resolved_code
                st.rerun()
            stock_code_input = resolved_code or raw_input
            st.session_state["stock_code"] = stock_code_input
        else:
            st.session_state.pop("stock_code", None)
    with sc2:
        if st.button("查詢個股", use_container_width=True):
            force_clicked = True


def _pattern_legend_html() -> str:
    """產生頁面下方的陰陽狀態圖示對照說明"""
    bull_items = [
        ("連2陽K", "連2陽K"),
        ("突破轉陰高點", "突破轉陰高點"),
        ("鎚子", "鎚子"),
        ("多頭吞噬", "吞噬"),
        ("多頭貫穿", "貫穿"),
        ("多頭島型反轉", "島型反轉"),
        ("破底翻", "破底翻"),
    ]
    bear_items = [
        ("連2陰K", "連2陰K"),
        ("跌破轉陽低點", "跌破轉陽低點"),
        ("流星", "流星"),
        ("吊人", "吊人"),
        ("空頭吞噬", "吞噬"),
        ("烏雲罩日", "烏雲罩日"),
        ("空頭島型反轉", "島型反轉"),
        ("假突破翻黑", "假突破翻黑"),
    ]

    def _chips(items: list, bd_col: str, bg_col: str, tx_col: str) -> str:
        return "".join(
            f'<span style="display:inline-flex;align-items:center;gap:4px;padding:2px 8px;border-radius:999px;'
            f'background:{bg_col};border:1px solid {bd_col};color:{tx_col};font-size:11.5px;font-weight:700;">'
            f'{_pattern_svg(key)}<span>{label}</span></span>'
            for key, label in items
        )

    bull_row = _chips(bull_items, "rgba(244,63,94,0.45)", "rgba(225,29,72,0.14)", "#fecdd3")
    bear_row = _chips(bear_items, "rgba(16,185,129,0.45)", "rgba(5,150,105,0.14)", "#a7f3d0")
    return (
        '<div style="margin-top:8px;padding-top:8px;border-top:1px solid #1e293b;display:flex;flex-direction:column;gap:6px;">'
        f'<div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;"><span style="color:#fda4af;font-weight:800;font-size:12px;">▲ 轉陽圖示：</span>{bull_row}</div>'
        f'<div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;"><span style="color:#6ee7b7;font-weight:800;font-size:12px;">▼ 轉陰圖示：</span>{bear_row}</div>'
        '</div>'
    )


def _resolve_phase_state(tf: dict) -> dict:
    """依已確認狀態與最新 K 棒顏色（含 forming 或剛收盤首根反向 K）判定五段陰陽態"""
    confirmed = (tf.get("streak") or {}).get("status", "盤整")
    candles = tf.get("mini_candles") or []
    latest_k = candles[-1] if candles else None

    if confirmed == "陽":
        base_score = 2
        if latest_k is not None and latest_k.get("c", 0) < latest_k.get("o", 0):
            return {"confirmed": confirmed, "phase": "陽動", "score": 0, "base_score": base_score}
        return {"confirmed": confirmed, "phase": "在陽", "score": 2, "base_score": base_score}

    if confirmed == "陰":
        base_score = -2
        if latest_k is not None and latest_k.get("c", 0) > latest_k.get("o", 0):
            return {"confirmed": confirmed, "phase": "陰動", "score": 0, "base_score": base_score}
        return {"confirmed": confirmed, "phase": "在陰", "score": -2, "base_score": base_score}

    return {"confirmed": confirmed, "phase": "盤整", "score": 0, "base_score": 0}


def _compute_yinyang_index(timeframes: list) -> dict:
    """計算加權陰陽指數（30分×1 + 日×5 + 週×25，範圍 -62 ~ +62）與消長箭頭"""
    tf_map = {t["timeframe"]: t for t in timeframes}
    p30 = _resolve_phase_state(tf_map.get("30m", {}))
    p1d = _resolve_phase_state(tf_map.get("1d", {}))
    pwk = _resolve_phase_state(tf_map.get("1wk", {}))

    score = p30["score"] * 1 + p1d["score"] * 5 + pwk["score"] * 25
    base_score = p30["base_score"] * 1 + p1d["base_score"] * 5 + pwk["base_score"] * 25

    def _dir_force(ph: str) -> int:
        if ph in ("陽", "在陽"):
            return 2
        if ph == "陰動":
            return 1
        if ph == "陽動":
            return -1
        if ph in ("陰", "在陰"):
            return -2
        return 0

    momentum = _dir_force(p30["phase"]) * 1 + _dir_force(p1d["phase"]) * 2 + _dir_force(pwk["phase"]) * 1

    if score >= 62:
        arrow_char, arrow_label, arrow_color = "▲", "陽盛延續", "#fb7185"
    elif score <= -62:
        arrow_char, arrow_label, arrow_color = "▼", "陰盛延續", "#34d399"
    elif momentum > 0:
        arrow_label = "向陽增長" if score >= 0 else "向陰消減"
        arrow_char, arrow_color = "↗", "#fb7185"
    elif momentum < 0:
        arrow_label = "向陽消減" if score >= 0 else "向陰增長"
        arrow_char, arrow_color = "↘", "#34d399"
    else:
        arrow_char, arrow_label, arrow_color = "▶", "多空拉鋸", "#cbd5e1"

    if score >= 30:
        zone_label = "陽盛"
    elif score > 0:
        zone_label = "偏陽"
    elif score == 0:
        zone_label = "消長平衡"
    elif score > -30:
        zone_label = "偏陰"
    else:
        zone_label = "陰盛"

    return {
        "score": score,
        "base_score": base_score,
        "arrow_char": arrow_char,
        "arrow_label": arrow_label,
        "arrow_color": arrow_color,
        "zone_label": zone_label,
        "phases": {"30m": p30, "1d": p1d, "1wk": pwk},
    }


def _phase_dot(ph: str) -> str:
    """回傳五段陰陽狀態對應圓點 HTML（在陽紅、陰動半綠半紅、陽動半紅半綠、在陰綠、盤整灰）"""
    if ph in ("陽", "在陽"):
        return '<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:#f43f5e;box-shadow:0 0 6px #f43f5e;vertical-align:middle;margin:0 2px;"></span>'
    if ph == "陰動":
        return '<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:linear-gradient(90deg,#10b981 50%,#f43f5e 50%);vertical-align:middle;margin:0 2px;"></span>'
    if ph == "陽動":
        return '<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:linear-gradient(90deg,#f43f5e 50%,#10b981 50%);vertical-align:middle;margin:0 2px;"></span>'
    if ph in ("陰", "在陰"):
        return '<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:#10b981;box-shadow:0 0 6px #10b981;vertical-align:middle;margin:0 2px;"></span>'
    return '<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:#94a3b8;vertical-align:middle;margin:0 2px;"></span>'


def _in_chart_action_badge(prefix: str, st1: str, st2: str, combo: str, ma20_above=None) -> str:
    """產生客觀狀態膠囊（雙陽 / 轉陽 / 雙陰 / 轉陰 / 中性觀望）"""
    if st1 in ("陽", "在陽") and st2 in ("陽", "在陽") and ma20_above is not False:
        lbl, dot_bg, fg, bg, bd, glow, anim = (
            f"{prefix}雙陽", "#f43f5e", "#fb7185", "rgba(225,29,72,0.24)", "#fb7185",
            "box-shadow:0 0 10px rgba(244,63,94,0.6);", "animation:pulseGlow 1.3s infinite;"
        )
        dot_style = f"background:{dot_bg};box-shadow:0 0 6px {dot_bg};{anim}"
    elif (st1 in ("陽", "在陽") and st2 in ("陽", "在陽") and ma20_above is False) or (st1 == "陰動" and st2 in ("陽", "在陽")):
        lbl, fg, bg, bd, glow = (
            f"{prefix}轉陽", "#fda4af", "rgba(249,115,22,0.16)", "rgba(251,146,60,0.75)", ""
        )
        dot_style = "background:linear-gradient(90deg,#10b981 50%,#f43f5e 50%);"
    elif st1 in ("陰", "在陰") and st2 in ("陰", "在陰") and ma20_above is not True:
        lbl, dot_bg, fg, bg, bd, glow, anim = (
            f"{prefix}雙陰", "#10b981", "#34d399", "rgba(5,150,105,0.24)", "#34d399",
            "box-shadow:0 0 10px rgba(16,185,129,0.6);", "animation:pulseGlow 1.3s infinite;"
        )
        dot_style = f"background:{dot_bg};box-shadow:0 0 6px {dot_bg};{anim}"
    elif (st1 in ("陰", "在陰") and st2 in ("陰", "在陰") and ma20_above is True) or (st1 == "陽動" and st2 in ("陰", "在陰")):
        lbl, fg, bg, bd, glow = (
            f"{prefix}轉陰", "#5eead4", "rgba(20,184,166,0.16)", "rgba(45,212,191,0.75)", ""
        )
        dot_style = "background:linear-gradient(90deg,#f43f5e 50%,#10b981 50%);"
    else:
        lbl, fg, bg, bd, glow = (
            f"{prefix}觀望", "#f8fafc", "rgba(15,23,42,0.85)", "rgba(248,250,252,0.3)", ""
        )
        dot_style = "background:#f8fafc;box-shadow:0 0 6px #f8fafc;"
    return (
        f'<div style="display:flex;align-items:center;">'
        f'<span style="display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;'
        f'font-size:12.5px;font-weight:800;background:{bg};border:1.5px solid {bd};{glow}color:{fg};">'
        f'{lbl}<span style="width:9px;height:9px;border-radius:50%;{dot_style}"></span>'
        f'&nbsp;{combo}</span></div>'
    )


def _render_yinyang_index_card(timeframes: list) -> None:
    """獨立渲染陰陽指數（陰陽棒）與操作建議卡片"""
    yy = _compute_yinyang_index(timeframes)
    phases = yy["phases"]
    wk_conf = phases["1wk"]["confirmed"]
    d_conf = phases["1d"]["confirmed"]
    m30_conf = phases["30m"]["confirmed"]
    wk_ph = phases["1wk"]["phase"]
    d_ph = phases["1d"]["phase"]
    m30_ph = phases["30m"]["phase"]

    tf_map_local = {t["timeframe"]: t for t in timeframes}
    ma20_1d_above = (tf_map_local.get("1d", {}).get("ma20") or {}).get("above")
    ma20_30m_above = (tf_map_local.get("30m", {}).get("ma20") or {}).get("above")

    badge_30m_html = _in_chart_action_badge(
        "短線", d_ph, m30_ph, f"日{d_ph}{_phase_dot(d_ph)}&nbsp;&nbsp;30{m30_ph}{_phase_dot(m30_ph)}",
        ma20_above=ma20_30m_above,
    )
    badge_1d_html = _in_chart_action_badge(
        "波段", wk_ph, d_ph, f"週{wk_ph}{_phase_dot(wk_ph)}&nbsp;&nbsp;日{d_ph}{_phase_dot(d_ph)}",
        ma20_above=ma20_1d_above,
    )

    sc = yy["score"]
    sc_sign = "+" if sc > 0 else ""
    sc_color = "#fb7185" if sc > 0 else ("#34d399" if sc < 0 else "#f8fafc")
    bar_pct = min(50.0, abs(sc) / 62.0 * 50.0)
    if sc > 0:
        bar_fill_html = (
            f'<div style="position:absolute;top:0;bottom:0;left:50%;width:{bar_pct:.2f}%;'
            'background:linear-gradient(90deg,#e11d48,#fb7185);border-radius:0 999px 999px 0;'
            'box-shadow:0 0 10px rgba(244,63,94,0.65);"></div>'
        )
    elif sc < 0:
        bar_fill_html = (
            f'<div style="position:absolute;top:0;bottom:0;right:50%;width:{bar_pct:.2f}%;'
            'background:linear-gradient(270deg,#059669,#34d399);border-radius:999px 0 0 999px;'
            'box-shadow:0 0 10px rgba(16,185,129,0.65);"></div>'
        )
    else:
        bar_fill_html = (
            '<div style="position:absolute;top:-1px;bottom:-1px;left:calc(50% - 3px);width:6px;'
            'border-radius:999px;background:#f8fafc;box-shadow:0 0 6px rgba(248,250,252,0.8);"></div>'
        )

    card_html = (
        '<div class="tabular" style="margin:6px 0 12px 0;padding:12px 16px;background:#0f172a;'
        'border:1px solid #1e293b;border-radius:12px;display:flex;flex-direction:column;gap:9px;">'
        '<div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;">'
        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">'
        '<span style="font-size:15px;font-weight:800;color:#f8fafc;">☯️ 陰陽指數</span>'
        f'<span style="font-size:22px;font-weight:900;color:{sc_color};">{sc_sign}{sc}</span>'
        f'<span style="font-size:12px;font-weight:700;color:{sc_color};padding:2px 8px;border-radius:999px;'
        'background:rgba(2,6,23,0.75);border:1px solid #334155;">'
        f'{yy["zone_label"]}</span>'
        f'<span style="display:inline-flex;align-items:center;gap:4px;font-size:13px;font-weight:800;'
        f'color:{yy["arrow_color"]};padding:2px 9px;border-radius:999px;background:rgba(2,6,23,0.75);'
        f'border:1px solid {yy["arrow_color"]};">'
        f'<span style="font-size:15px;line-height:1;">{yy["arrow_char"]}</span>{yy["arrow_label"]}</span>'
        '</div>'
        '<span style="font-size:11.5px;color:#94a3b8;">'
        f'30分:{m30_ph}({phases["30m"]["score"]:+d}×1) · '
        f'日:{d_ph}({phases["1d"]["score"]:+d}×5) · '
        f'週:{wk_ph}({phases["1wk"]["score"]:+d}×25)'
        '</span>'
        '</div>'
        '<div style="display:flex;align-items:center;gap:10px;">'
        '<span style="font-size:11px;font-weight:700;color:#34d399;min-width:44px;">-62 陰盛</span>'
        '<div style="position:relative;flex:1;height:12px;border-radius:999px;background:#020617;border:1px solid #334155;overflow:visible;">'
        '<div style="position:absolute;top:-2px;bottom:-2px;left:50%;width:1.5px;background:#94a3b8;z-index:2;"></div>'
        f'{bar_fill_html}'
        '</div>'
        '<span style="font-size:11px;font-weight:700;color:#fb7185;min-width:44px;text-align:right;">+62 陽盛</span>'
        '</div>'
        '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding-top:2px;">'
        f'{badge_1d_html}'
        f'{badge_30m_html}'
        '</div>'
        '</div>'
    )
    st.markdown(card_html, unsafe_allow_html=True)


def _render_matrix_component(timeframes: list) -> None:
    """使用 components.html 渲染多週期 K 線看板，支援雙指縮放（15~150 根，預設 45 根）"""
    yy = _compute_yinyang_index(timeframes)
    phases = yy["phases"]
    wk_conf = phases["1wk"]["confirmed"]
    d_conf = phases["1d"]["confirmed"]
    m30_conf = phases["30m"]["confirmed"]
    wk_ph = phases["1wk"]["phase"]
    d_ph = phases["1d"]["phase"]
    m30_ph = phases["30m"]["phase"]

    tf_map_local = {t["timeframe"]: t for t in timeframes}
    ma20_1d_above = (tf_map_local.get("1d", {}).get("ma20") or {}).get("above")
    ma20_30m_above = (tf_map_local.get("30m", {}).get("ma20") or {}).get("above")

    badge_30m_html = _in_chart_action_badge(
        "短線", d_ph, m30_ph, f"日{d_ph}{_phase_dot(d_ph)}&nbsp;&nbsp;30{m30_ph}{_phase_dot(m30_ph)}",
        ma20_above=ma20_30m_above,
    )
    badge_1d_html = _in_chart_action_badge(
        "波段", wk_ph, d_ph, f"週{wk_ph}{_phase_dot(wk_ph)}&nbsp;&nbsp;日{d_ph}{_phase_dot(d_ph)}",
        ma20_above=ma20_1d_above,
    )

    rows_html = []
    chart_payload = {}
    for tf in timeframes:
        tf_key = tf["timeframe"]
        ph_info = phases.get(tf_key) or _resolve_phase_state(tf)
        ph_label = ph_info["phase"]
        if ph_label == "在陽":
            badge = '<span class="badge-bull">在陽</span>'
            tf_color = "#fb7185"
        elif ph_label == "陽動":
            badge = '<span class="badge-yang-move">陽動</span>'
            tf_color = "#fda4af"
        elif ph_label == "陰動":
            badge = '<span class="badge-yin-move">陰動</span>'
            tf_color = "#6ee7b7"
        elif ph_label == "在陰":
            badge = '<span class="badge-bear">在陰</span>'
            tf_color = "#34d399"
        else:
            badge = '<span class="badge-flat">盤整</span>'
            tf_color = "#ffffff"

        markers_list = tf.get("chart_markers") or []
        active_marker = next((m for m in reversed(markers_list) if not m.get("invalidated")), None)
        rev = tf.get("reversal") or {}
        disp_sig = (active_marker or {}).get("signal") or rev.get("signal")
        disp_pat = (active_marker or {}).get("pattern") or rev.get("pattern")
        rev_html = ""
        if disp_sig == "bull_reversal" and disp_pat:
            svg_icon = _pattern_svg(disp_pat)
            rev_html = f'<div class="rev-bull rev-taiji-bull" style="margin-top:0;"><span class="dot-red"></span>{svg_icon}</div>'
        elif disp_sig == "bear_reversal" and disp_pat:
            svg_icon = _pattern_svg(disp_pat)
            rev_html = f'<div class="rev-bear rev-taiji-bear" style="margin-top:0;"><span class="dot-green"></span>{svg_icon}</div>'

        chart_payload[tf_key] = {
            "candles": tf.get("mini_candles") or [],
            "reversal": rev,
            "markers": markers_list,
        }

        ctrl_html = (
            '<div class="kline-ctrl">'
            '<button type="button" class="kline-btn" data-act="zoom-in" title="放大（減少K棒）" aria-label="放大">+</button>'
            '<button type="button" class="kline-btn" data-act="zoom-out" title="縮小（增加K棒）" aria-label="縮小">−</button>'
            '<button type="button" class="kline-btn" data-act="reset" title="預設（45K）" aria-label="預設">'
            '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>'
            '</button>'
            '</div>'
        )

        above_chart_badge = badge_30m_html if tf_key == "30m" else (badge_1d_html if tf_key == "1d" else "")
        rows_html.append(
            f'<div class="tf-row tabular">'
            f'<div class="tf-header">'
            f'<span style="font-size:19px;font-weight:800;color:{tf_color};min-width:44px;">{tf["label"]}</span>'
            f'{badge}{rev_html}{ctrl_html}'
            f'</div>'
            f'{above_chart_badge}'
            f'<div class="tf-chart-wrap">'
            f'<div class="kline-box" data-tf="{tf_key}" style="position:relative;width:100%;height:226px;background:#020617;border:1px solid #1e293b;border-radius:8px;overflow:hidden;touch-action:pan-y;user-select:none;">'
            f'<div class="kline-stage" style="width:100%;height:100%;"></div>'
            f'</div>'
            f'</div>'
            f'</div>'
        )

    payload_json = json.dumps(chart_payload, ensure_ascii=False)
    comp_height = max(300, len(timeframes) * 290 + 76)
    html_doc = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8" />
<style>
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0; padding: 0; background: transparent;
    color: #e2e8f0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans TC", sans-serif;
  }}
  .tabular {{ font-variant-numeric: tabular-nums; }}
  .matrix-card {{
    background: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 12px;
    overflow: hidden;
  }}
  .tf-row {{
    display: flex; flex-direction: column; gap: 10px;
    padding: 12px 16px; border-bottom: 1px solid #1e293b;
  }}
  .tf-row:last-child {{ border-bottom: none; }}
  .tf-header {{ display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }}
  .tf-chart-wrap {{ width: 100%; }}
  .badge-bull {{
    display: inline-block; width: 54px; padding: 4px 0; border-radius: 6px;
    background: #e11d48; color: #fff; font-weight: 800; font-size: 14px; text-align: center;
  }}
  .badge-yang-move {{
    display: inline-block; width: 54px; padding: 3px 0; border-radius: 6px;
    background: linear-gradient(90deg, #e11d48, #0f766e); border: 1px solid #34d399;
    color: #fff; font-weight: 800; font-size: 13.5px; text-align: center;
  }}
  .badge-yin-move {{
    display: inline-block; width: 54px; padding: 3px 0; border-radius: 6px;
    background: linear-gradient(90deg, #059669, #be123c); border: 1px solid #fb7185;
    color: #fff; font-weight: 800; font-size: 13.5px; text-align: center;
  }}
  .badge-bear {{
    display: inline-block; width: 54px; padding: 4px 0; border-radius: 6px;
    background: #059669; color: #fff; font-weight: 800; font-size: 14px; text-align: center;
  }}
  .badge-flat {{
    display: inline-block; width: 54px; padding: 4px 0; border-radius: 6px;
    background: #334155; color: #f8fafc; font-weight: 800; font-size: 14px; text-align: center;
  }}
  .yy-top-panel {{
    padding: 12px 16px; border-bottom: 1px solid #1e293b;
    background: linear-gradient(180deg, rgba(15,23,42,0.95), rgba(15,23,42,0.6));
    display: flex; flex-direction: column; gap: 8px;
  }}
  .yy-head-row {{
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
  }}
  .yy-bar-wrap {{
    display: flex; align-items: center; gap: 10px;
  }}
  .yy-bar-track {{
    position: relative; flex: 1; height: 12px; border-radius: 999px;
    background: #020617; border: 1px solid #334155; overflow: visible;
  }}
  .yy-ops-row {{
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding-top: 2px;
  }}
  @keyframes pulseGlow {{
    0%, 100% {{ opacity: 1; transform: scale(1); }}
    50% {{ opacity: 0.55; transform: scale(1.18); }}
  }}
  .rev-bull {{
    display: inline-flex; align-items: center; gap: 6px;
    padding: 3px 10px; border-radius: 999px; font-size: 13px; font-weight: 700;
    background: rgba(225,29,72,0.22); color: #fecdd3; border: 1px solid rgba(244,63,94,0.65);
  }}
  .rev-bear {{
    display: inline-flex; align-items: center; gap: 6px;
    padding: 3px 10px; border-radius: 999px; font-size: 13px; font-weight: 700;
    background: rgba(5,150,105,0.22); color: #a7f3d0; border: 1px solid rgba(16,185,129,0.65);
  }}
  .rev-taiji-bull {{
    background: linear-gradient(90deg, rgba(225,29,72,0.38), rgba(244,63,94,0.2));
    border: 1.5px solid #fb7185; box-shadow: 0 0 12px rgba(244,63,94,0.45); color: #fff1f2;
  }}
  .rev-taiji-bear {{
    background: linear-gradient(90deg, rgba(5,150,105,0.38), rgba(16,185,129,0.2));
    border: 1.5px solid #34d399; box-shadow: 0 0 12px rgba(16,185,129,0.45); color: #ecfdf5;
  }}
  .dot-red {{
    width: 8px; height: 8px; border-radius: 50%; background: #f43f5e;
    box-shadow: 0 0 8px #f43f5e; animation: pulseGlow 1.3s infinite;
  }}
  .dot-green {{
    width: 8px; height: 8px; border-radius: 50%; background: #10b981;
    box-shadow: 0 0 8px #10b981; animation: pulseGlow 1.3s infinite;
  }}
  .kline-ctrl {{
    margin-left: auto;
    display: inline-flex; align-items: center; gap: 4px;
    background: #020617;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 2px;
  }}
  .kline-btn {{
    display: inline-flex; align-items: center; justify-content: center;
    width: 26px; height: 24px; padding: 0;
    border: none; border-radius: 4px;
    background: transparent; color: #e2e8f0;
    font-size: 16px; font-weight: 800; line-height: 1;
    cursor: pointer; transition: background 0.15s, color 0.15s;
  }}
  .kline-btn:hover {{ background: #334155; color: #ffffff; }}
  .kline-btn:active {{ background: #475569; transform: scale(0.94); }}
</style>
</head>
<body>
<div class="matrix-card">{"".join(rows_html)}</div>
<script>
(function() {{
  const DATA = {payload_json};
  const DEFAULT_COUNT = 45, MIN_COUNT = 15, MAX_COUNT = 150;

  function loadCount(tfKey, maxLen) {{
    let saved = DEFAULT_COUNT;
    try {{
      const v = parseInt(localStorage.getItem("kline_zoom_" + tfKey), 10);
      if (!isNaN(v)) saved = v;
    }} catch (e) {{}}
    const lo = Math.min(MIN_COUNT, maxLen);
    const hi = Math.min(MAX_COUNT, maxLen);
    return Math.max(lo, Math.min(hi, saved));
  }}

  function saveCount(tfKey, count) {{
    try {{ localStorage.setItem("kline_zoom_" + tfKey, String(count)); }} catch (e) {{}}
  }}

  function drawBox(box, tfKey, count) {{
    const stage = box.querySelector(".kline-stage");
    const entry = DATA[tfKey];
    if (!entry || !entry.candles || entry.candles.length === 0) {{
      stage.innerHTML = '<div style="font-size:12px;color:#64748b;padding:8px;">無 K 線資料</div>';
      return;
    }}
    const all = entry.candles;
    const total = all.length;
    const ma20 = new Array(total).fill(null);
    let sum20 = 0;
    for (let i = 0; i < total; i++) {{
      sum20 += all[i].c;
      if (i >= 20) sum20 -= all[i - 20].c;
      if (i >= 19) ma20[i] = sum20 / 20;
    }}
    const start = Math.max(0, total - count);
    const vis = all.slice(start);
    const n = vis.length;
    const w = 220, h = 226, padTop = 18, padBot = 18;
    let hi = -Infinity, lo = Infinity;
    for (let i = 0; i < n; i++) {{
      if (vis[i].h > hi) hi = vis[i].h;
      if (vis[i].l < lo) lo = vis[i].l;
      const mVal = ma20[start + i];
      if (mVal !== null) {{
        if (mVal > hi) hi = mVal;
        if (mVal < lo) lo = mVal;
      }}
    }}
    const span = Math.max(hi - lo, 0.01);
    const yOf = (p) => padTop + ((hi - p) / span) * (h - padTop - padBot);
    const step = w / Math.max(n, 1);
    const barW = Math.max(1.2, Math.min(11.0, step * 0.65));

    const elems = [];
    const coords = [];
    for (let i = 0; i < n; i++) {{
      const c = vis[i];
      const cx = i * step + step / 2;
      const yo = yOf(c.o), yh = yOf(c.h), yl = yOf(c.l), yc = yOf(c.c);
      coords.push(cx);
      const col = c.c > c.o ? "#f43f5e" : (c.c < c.o ? "#10b981" : "#94a3b8");
      const op = c.forming ? "0.55" : "1";
      const top = Math.min(yo, yc);
      const bh = Math.max(Math.abs(yc - yo), 2);
      elems.push(`<line x1="${{cx.toFixed(1)}}" y1="${{yh.toFixed(1)}}" x2="${{cx.toFixed(1)}}" y2="${{yl.toFixed(1)}}" stroke="${{col}}" stroke-width="1.2" opacity="${{op}}"/>`);
      elems.push(`<rect x="${{(cx - barW / 2).toFixed(1)}}" y="${{top.toFixed(1)}}" width="${{barW.toFixed(1)}}" height="${{bh.toFixed(1)}}" rx="0.6" fill="${{col}}" opacity="${{op}}"/>`);
    }}

    const maPts = [];
    for (let i = 0; i < n; i++) {{
      const mVal = ma20[start + i];
      if (mVal !== null) {{
        maPts.push(`${{coords[i].toFixed(1)}},${{yOf(mVal).toFixed(1)}}`);
      }}
    }}
    if (maPts.length >= 2) {{
      elems.push(`<polyline points="${{maPts.join(" ")}}" fill="none" stroke="#a855f7" stroke-width="0.6" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" opacity="0.92"/>`);
    }}

    const markers = [];
    (entry.markers || []).forEach(m => {{
      const li = m.vis_idx - start;
      if (li >= 0 && li < n) markers.push({{ idx: li, signal: m.signal, invalidated: !!m.invalidated }});
    }});
    const rev = entry.reversal || {{}};
    if (markers.length === 0 && (rev.signal === "bull_reversal" || rev.signal === "bear_reversal")) {{
      const hasForming = vis[n - 1].forming ? 1 : 0;
      const revIdx = n - 1 - hasForming - (rev.bars_ago || 0);
      if (revIdx >= 0 && revIdx < n) markers.push({{ idx: revIdx, signal: rev.signal, invalidated: false }});
    }}

    let overlay = "";
    markers.forEach(m => {{
      const rx = coords[m.idx];
      const leftPct = Math.max(8, Math.min(92, (rx / w) * 100));
      if (m.signal === "bull_reversal") {{
        const lineCol = m.invalidated ? "rgba(244,63,94,0.25)" : "rgba(244,63,94,0.55)";
        const st = m.invalidated
          ? "font-size:11px;font-weight:700;color:rgba(253,164,175,0.8);background:rgba(2,6,23,0.75);border:1px dashed rgba(244,63,94,0.65);padding:0px 5px;border-radius:4px;"
          : "font-size:11.5px;font-weight:800;color:#ffffff;background:#e11d48;box-shadow:0 0 8px rgba(244,63,94,0.8);padding:1px 6px;border-radius:4px;";
        elems.push(`<line x1="${{rx.toFixed(1)}}" y1="${{padTop - 4}}" x2="${{rx.toFixed(1)}}" y2="${{h - padBot + 2}}" stroke="${{lineCol}}" stroke-width="1.2" stroke-dasharray="2,2"/>`);
        overlay += `<div style="position:absolute;bottom:2px;left:${{leftPct.toFixed(1)}}%;transform:translateX(-50%);${{st}}white-space:nowrap;pointer-events:none;">▲轉陽</div>`;
      }} else if (m.signal === "bear_reversal") {{
        const lineCol = m.invalidated ? "rgba(16,185,129,0.25)" : "rgba(16,185,129,0.55)";
        const st = m.invalidated
          ? "font-size:11px;font-weight:700;color:rgba(110,231,183,0.8);background:rgba(2,6,23,0.75);border:1px dashed rgba(16,185,129,0.65);padding:0px 5px;border-radius:4px;"
          : "font-size:11.5px;font-weight:800;color:#ffffff;background:#059669;box-shadow:0 0 8px rgba(16,185,129,0.8);padding:1px 6px;border-radius:4px;";
        elems.push(`<line x1="${{rx.toFixed(1)}}" y1="${{padTop - 2}}" x2="${{rx.toFixed(1)}}" y2="${{h - padBot + 4}}" stroke="${{lineCol}}" stroke-width="1.2" stroke-dasharray="2,2"/>`);
        overlay += `<div style="position:absolute;top:2px;left:${{leftPct.toFixed(1)}}%;transform:translateX(-50%);${{st}}white-space:nowrap;pointer-events:none;">▼轉陰</div>`;
      }}
    }});

    overlay += `<div style="position:absolute;bottom:4px;right:6px;font-size:10px;font-weight:700;color:rgba(148,163,184,0.75);background:rgba(2,6,23,0.65);padding:1px 5px;border-radius:4px;pointer-events:none;">${{n}}K</div>`;
    box.querySelector(".kline-stage").innerHTML = `<svg width="100%" height="226" viewBox="0 0 ${{w}} ${{h}}" preserveAspectRatio="none" style="display:block;">${{elems.join("")}}</svg>${{overlay}}`;
  }}

  document.querySelectorAll(".kline-box").forEach(box => {{
    const tfKey = box.getAttribute("data-tf");
    const entry = DATA[tfKey] || {{ candles: [] }};
    const maxLen = entry.candles.length;
    const loBound = Math.min(MIN_COUNT, maxLen);
    const hiBound = Math.min(MAX_COUNT, maxLen);
    let count = loadCount(tfKey, maxLen);
    const applyCount = (next) => {{
      const clamped = Math.max(loBound, Math.min(hiBound, next));
      if (clamped !== count) {{
        count = clamped;
        saveCount(tfKey, count);
        drawBox(box, tfKey, count);
      }}
    }};
    drawBox(box, tfKey, count);

    const row = box.closest(".tf-row");
    (row ? row.querySelectorAll(".kline-btn") : []).forEach(btn => {{
      btn.addEventListener("click", (e) => {{
        e.stopPropagation();
        const act = btn.getAttribute("data-act");
        if (act === "zoom-in") applyCount(Math.min(count - 1, Math.round(count / 1.35)));
        else if (act === "zoom-out") applyCount(Math.max(count + 1, Math.round(count * 1.35)));
        else if (act === "reset") applyCount(DEFAULT_COUNT);
      }});
      btn.addEventListener("dblclick", (e) => e.stopPropagation());
    }});

    let startDist = 0, startCount = count;
    const getDist = (t1, t2) => Math.hypot(t1.clientX - t2.clientX, t1.clientY - t2.clientY);

    box.addEventListener("touchstart", (e) => {{
      if (e.touches.length === 2) {{
        e.preventDefault();
        startDist = getDist(e.touches[0], e.touches[1]);
        startCount = count;
      }}
    }}, {{ passive: false }});

    box.addEventListener("touchmove", (e) => {{
      if (e.touches.length === 2 && startDist > 0) {{
        e.preventDefault();
        const dist = getDist(e.touches[0], e.touches[1]);
        const next = Math.max(loBound, Math.min(hiBound, Math.round(startCount * (startDist / Math.max(dist, 1)))));
        if (next !== count) {{
          count = next;
          saveCount(tfKey, count);
          drawBox(box, tfKey, count);
        }}
      }}
    }}, {{ passive: false }});

    box.addEventListener("touchend", (e) => {{
      if (e.touches.length < 2) startDist = 0;
    }});
    box.addEventListener("touchcancel", () => {{ startDist = 0; }});

    box.addEventListener("wheel", (e) => {{
      if (e.ctrlKey || e.metaKey) {{
        e.preventDefault();
        const delta = e.deltaY > 0 ? 4 : -4;
        const next = Math.max(loBound, Math.min(hiBound, count + delta));
        if (next !== count) {{
          count = next;
          saveCount(tfKey, count);
          drawBox(box, tfKey, count);
        }}
      }}
    }}, {{ passive: false }});

    box.addEventListener("dblclick", () => {{
      count = Math.max(loBound, Math.min(hiBound, DEFAULT_COUNT));
      saveCount(tfKey, count);
      drawBox(box, tfKey, count);
    }});
  }});
}})();
</script>
</body>
</html>"""
    components.html(html_doc, height=comp_height, scrolling=False)


def render_live_board(target: str, stock_code: str, force: bool) -> None:
    if target == "STOCK" and not stock_code.strip():
        st.info("請輸入台股代號或股名（例如：2330、台積電、定穎）並按 Enter 或點擊「查詢個股」。")
        return

    expected_key = f"STOCK:{stock_code.strip().upper()}" if target == "STOCK" else target
    if service.active_target != expected_key:
        run_async(service.set_target(target, stock_code))
    else:
        run_async(service.poll_realtime_quote(expected_key, force=force))

    snap = run_async(service.get_snapshot())
    quote = snap["quote"]
    timeframes = evaluate_all_timeframes(
        candles_by_tf=snap["candles_by_tf"],
        current_price=quote["price"],
    )
    yy_top = _compute_yinyang_index(timeframes)
    wk_ph = yy_top["phases"]["1wk"]["phase"]
    d_ph = yy_top["phases"]["1d"]["phase"]
    tf_map_top = {t["timeframe"]: t for t in timeframes}
    ma20_1d_above = (tf_map_top.get("1d", {}).get("ma20") or {}).get("above")

    if wk_ph in ("陽", "在陽") and d_ph in ("陽", "在陽") and ma20_1d_above is not False:
        res_bg, res_fg, res_bd, res_action = "rgba(225,29,72,0.22)", "#fda4af", "rgba(244,63,94,0.65)", "雙陽"
    elif (wk_ph in ("陽", "在陽") and d_ph in ("陽", "在陽") and ma20_1d_above is False) or (wk_ph == "陰動" and d_ph in ("陽", "在陽")):
        res_bg, res_fg, res_bd, res_action = "rgba(249,115,22,0.18)", "#fda4af", "rgba(251,146,60,0.75)", "轉陽"
    elif wk_ph in ("陰", "在陰") and d_ph in ("陰", "在陰") and ma20_1d_above is not True:
        res_bg, res_fg, res_bd, res_action = "rgba(5,150,105,0.22)", "#6ee7b7", "rgba(16,185,129,0.65)", "雙陰"
    elif (wk_ph in ("陰", "在陰") and d_ph in ("陰", "在陰") and ma20_1d_above is True) or (wk_ph == "陽動" and d_ph in ("陰", "在陰")):
        res_bg, res_fg, res_bd, res_action = "rgba(20,184,166,0.18)", "#5eead4", "rgba(45,212,191,0.75)", "轉陰"
    else:
        res_bg, res_fg, res_bd, res_action = "rgba(51,65,85,0.4)", "#f8fafc", "rgba(148,163,184,0.45)", "觀望"

    wk_dot = _phase_dot(wk_ph)
    d_dot = _phase_dot(d_ph)

    chg = quote["change"]
    chg_pct = quote["change_pct"]
    sign = "+" if chg > 0 else ""
    price_color = "#fb7185" if chg > 0 else ("#34d399" if chg < 0 else "#f1f5f9")
    status_bg = "rgba(16,185,129,0.18)" if (quote["is_market_open"] and not quote["is_cached"]) else "rgba(245,158,11,0.18)"
    status_fg = "#6ee7b7" if (quote["is_market_open"] and not quote["is_cached"]) else "#fcd34d"

    # 最上方狀態標籤（左）與精簡資料時間（右）
    top_bar_ph.markdown(
        f'<div class="tabular" style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px;">'
        f'<span style="padding:3px 10px;border-radius:999px;font-size:12.5px;font-weight:700;background:{status_bg};color:{status_fg};white-space:nowrap;">{quote["status_text"]}</span>'
        f'<span style="font-size:12.5px;color:#cbd5e1;white-space:nowrap;">資料：{_fmt_short_time(quote["market_time"])}</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    stock_title_html = (
        f'<span style="font-size:16px;font-weight:800;color:#f8fafc;">{quote["name"]}</span>'
        if target == "STOCK"
        else ""
    )

    if target == "TXFF":
        ol = _evaluate_market_outlook(snap["candles_by_tf"].get("30m") or [])
        if res_action == "雙陽":
            act_dot_bg = "#f43f5e"
        elif res_action == "轉陽":
            act_dot_bg = "linear-gradient(90deg,#10b981 50%,#f43f5e 50%)"
        elif res_action == "雙陰":
            act_dot_bg = "#10b981"
        elif res_action == "轉陰":
            act_dot_bg = "linear-gradient(90deg,#f43f5e 50%,#10b981 50%)"
        else:
            act_dot_bg = "#f8fafc"
        act_dot = (
            f'<span style="display:inline-block;width:9px;height:9px;border-radius:50%;'
            f'background:{act_dot_bg};vertical-align:middle;margin:0 3px 1px 2px;"></span>'
        )
        swing_prefix = (
            f'<span style="color:#f8fafc;">波段{res_action}{act_dot}&nbsp;週{wk_ph}{wk_dot}日{d_ph}{d_dot}</span>'
        )
        right_panel_html = (
            f'<div class="outlook-card" style="background:{ol["bg"]};border:1px solid {ol["bd"]};">'
            f'<div class="outlook-text">'
            f'<div style="font-size:11px;font-weight:800;color:#93c5fd;letter-spacing:0.3px;margin-bottom:2px;">📰 投資早報 06:00（{ol["anchor_date"]}）</div>'
            f'<div style="font-size:13.5px;font-weight:900;color:#f8fafc;line-height:1.35;">☯️ {swing_prefix}</div>'
            f'<div style="font-size:12px;color:#e2e8f0;margin-top:2px;line-height:1.35;">{ol["desc"]}</div>'
            f'<div style="font-size:11px;color:#94a3b8;margin-top:3px;line-height:1.4;">{ol["factors"]}</div>'
            f'</div>'
            f'<div style="display:flex;flex-direction:column;align-items:center;gap:3px;flex-shrink:0;">'
            f'<div style="font-size:11.5px;font-weight:900;color:{ol["fg"]};line-height:1.2;white-space:nowrap;">{ol["title"]}</div>'
            f'{ol["svg"]}'
            f'</div>'
            f'</div>'
        )
    else:
        right_panel_html = (
            f'<div style="display:inline-flex;align-items:center;gap:4px;padding:5px 12px;border-radius:8px;font-size:14px;font-weight:700;background:{res_bg};color:{res_fg};border:1px solid {res_bd};flex-wrap:wrap;">'
            f'<span>☯️ 波段{res_action}&nbsp;&nbsp;週{wk_ph}</span>{wk_dot}<span>&nbsp;日{d_ph}</span>{d_dot}'
            f'</div>'
        )

    # 1. 報價總覽卡片（零縮排避免被 Markdown 誤判為 code block）
    quote_html = (
        '<div class="quote-card tabular">'
        '<div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;">'
        '<div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;">'
        f'{stock_title_html}'
        f'<span style="font-size:30px;font-weight:900;color:{price_color};">{_fmt(quote["price"])}</span>'
        f'<span style="font-size:16px;font-weight:800;color:{price_color};">{sign}{_fmt(chg)} ({sign}{chg_pct:.2f}%)</span>'
        '</div>'
        f'{right_panel_html}'
        '</div>'
        '</div>'
    )
    st.markdown(quote_html, unsafe_allow_html=True)

    # 2. 獨立陰陽指數與操作建議卡片
    _render_yinyang_index_card(timeframes)

    # 3. 多週期 K 線區（30分 / 日 / 週）收合方塊
    with st.expander("📈 多週期 K 線圖（30分 / 日 / 週）", expanded=False):
        _render_matrix_component(timeframes)
    with st.expander("📖 陰陽說明與指標架構", expanded=False):
        st.markdown(
            f"""<div style="padding:10px 14px;background:#0f172a;border:1px solid #1e293b;border-radius:10px;font-size:12.5px;line-height:1.6;color:#cbd5e1;">
<div><b style="color:#f8fafc;">陰陽狀態：</b>五段波段狀態追蹤（確認轉陽維持【在陽】、確認轉陰維持【在陰】；未收線 K 棒逆向時標記為【陽動／陰動】，振幅未達閾值則歸為【盤整】）。</div>
<div><b style="color:#fda4af;">▲轉陽亮紅燈：</b>觸發轉陽型態（連2陽K/突破轉陰高點/鎚子/吞噬/貫穿/島型反轉/破底翻），其中連2陽K須收盤高於前根收盤價。</div>
<div><b style="color:#6ee7b7;">▼轉陰亮綠燈：</b>觸發轉陰型態（連2陰K/跌破轉陽低點/流星/吊人/吞噬/烏雲罩日/島型反轉/假突破翻黑），其中連2陰K須收盤低於前根收盤價。</div>
<div style="color:#94a3b8;font-size:12px;">※ 所有指標皆須等 K 線收線完成才確認；轉折過濾閾值依 ATR 波動率於基準值（30分 0.6% / 日 3.0% / 週 4.0%）之 0.85x~1.35x 動態調整。</div>
<div style="margin-top:8px;padding-top:8px;border-top:1px solid #1e293b;">
  <div><b style="color:#f8fafc;">多週期邏輯（週線／日線濾網）：</b></div>
  <div><span style="color:#fb7185;font-weight:800;">● 雙陽（紅燈）：</span>大週期【在陽】且執行週期【在陽】並站上 20T 均線。</div>
  <div><span style="color:#fdba74;font-weight:800;">◐ 轉陽（橘燈）：</span>大週期【陰動】搭配執行週期【在陽】，或雙陽尚未站上 20T 均線。</div>
  <div><span style="color:#34d399;font-weight:800;">● 雙陰（綠燈）：</span>大週期【在陰】且執行週期【在陰】並位於 20T 均線下方。</div>
  <div><span style="color:#5eead4;font-weight:800;">◑ 轉陰（青燈）：</span>大週期【陽動】搭配執行週期【在陰】，或雙陰尚未跌破 20T 均線。</div>
  <div><span style="color:#f8fafc;font-weight:800;">● 觀望（白燈）：</span>大小週期方向分歧或處於盤整區間。</div>
</div>
<div style="margin-top:8px;padding-top:8px;border-top:1px solid #1e293b;">
  <div><b style="color:#f8fafc;">理論說明 (融合三大經典技術分析架構)：</b></div>
  <div>1. <b>酒田戰法（Steve Nison K線型態）：</b>以鎚子、吞噬、貫穿、烏雲罩日、島型反轉等量化識別轉折點。</div>
  <div>2. <b>三重濾網（Alexander Elder 多週期濾網）：</b>以「週與日」及「日與30分」比對大小週期同向性，標記分歧狀態。</div>
  <div>3. <b>結構突破追蹤（Trend Following）：</b>依據關鍵高低點突破或跌破，動態切換狀態機標記。</div>
</div>
{_pattern_legend_html()}
</div>""",
            unsafe_allow_html=True,
        )

    with st.expander("📊 近 3 個月回測數據（週一至五 06:50 / 13:50 更新）", expanded=False):
        bt = compute_3m_backtest_summary(_get_1400_anchor_key(), _v=7)
        if not bt.get("ok"):
            st.warning(f"回測資料載入失敗：{bt.get('error', '未知錯誤')}")
        else:
            def _fmt_pts(val: float) -> str:
                sign = "+" if val > 0 else ""
                return f"{sign}{val:,.1f} 點"

            def _pts_color(val: float) -> str:
                return "#fb7185" if val > 0 else ("#34d399" if val < 0 else "#e2e8f0")

            def _fmt_delta_int(val: int) -> str:
                if val > 0:
                    return f"(+{val})"
                if val < 0:
                    return f"({val})"
                return "(±0)"

            def _fmt_delta_pts(val: float) -> str:
                if val > 0:
                    return f"(+{val:,.1f})"
                if val < 0:
                    return f"({val:,.1f})"
                return "(±0.0)"

            def _row_html(label: str, sub: str, r: dict) -> str:
                pts = float(r["points"])
                dt = int(r.get("delta_trades", 0))
                dp = float(r.get("delta_points", 0.0))
                open_note = ""
                if r.get("open_dir"):
                    o_pts = float(r.get("open_pts", 0.0))
                    open_note = (
                        f'<div style="font-size:11.5px;color:#94a3b8;margin-top:2px;">'
                        f'進行中{r["open_dir"]}：<span style="color:{_pts_color(o_pts)};font-weight:700;">{_fmt_pts(o_pts)}</span></div>'
                    )
                return (
                    '<tr>'
                    f'<td style="padding:10px 12px;border-bottom:1px solid #1e293b;">'
                    f'<div style="font-weight:800;color:#f8fafc;">{label}</div>'
                    f'<div style="font-size:11.5px;color:#94a3b8;">{sub}</div>{open_note}</td>'
                    f'<td style="padding:10px 12px;border-bottom:1px solid #1e293b;text-align:center;font-weight:800;color:#f8fafc;" class="tabular">'
                    f'<div>{r["trades"]} 筆</div>'
                    f'<div style="font-size:11.5px;color:#facc15;font-weight:700;">{_fmt_delta_int(dt)}</div></td>'
                    f'<td style="padding:10px 12px;border-bottom:1px solid #1e293b;text-align:center;font-weight:800;color:#38bdf8;" class="tabular">{r["win_rate"]:.1f}%</td>'
                    f'<td style="padding:10px 12px;border-bottom:1px solid #1e293b;text-align:right;font-weight:800;color:{_pts_color(pts)};" class="tabular">'
                    f'<div>{_fmt_pts(pts)}</div>'
                    f'<div style="font-size:11.5px;color:#facc15;font-weight:700;">{_fmt_delta_pts(dp)}</div></td>'
                    '</tr>'
                )

            bt_html = (
                '<div style="padding:10px 14px;background:#0f172a;border:1px solid #1e293b;border-radius:10px;">'
                '<div style="padding:8px 10px;margin-bottom:10px;background:#020617;border:1px solid #334155;border-radius:8px;font-size:12.5px;line-height:1.65;color:#cbd5e1;">'
                '<div><b style="color:#f8fafc;">回測統計條件（歷史 K 線模型）：</b></div>'
                '<div>雙陽 / 雙陰（同向且符 20T 均線）：標準化權重 2 單位</div>'
                '<div>轉陽 / 轉陰（陰動／陽動或未符 20T 均線）：標準化權重 1 單位</div>'
                '<div>20T 濾網 + 30K（30K 在陽且 ≥ 20T／在陰且 ≤ 20T）：標準化權重 1 單位</div>'
                '<div style="margin-top:4px;color:#fbbf24;font-weight:800;">※ 工具僅呈現使用者設定之技術條件與歷史 K 線統計數據，不構成任何買賣指示或投資建議。</div>'
                '</div>'
                f'<div style="font-size:12px;color:#94a3b8;margin-bottom:8px;">回測標的：台指期 (TXFF) ｜ 統計區間：{bt["period_label"]} ｜ 更新基準：{bt["anchor_key"]}</div>'
                '<table style="width:100%;border-collapse:collapse;font-size:13.5px;">'
                '<thead><tr style="color:#94a3b8;font-size:12px;border-bottom:1px solid #334155;">'
                '<th style="padding:6px 12px;text-align:left;">策略</th>'
                '<th style="padding:6px 12px;text-align:center;">筆數</th>'
                '<th style="padding:6px 12px;text-align:center;">勝率</th>'
                '<th style="padding:6px 12px;text-align:right;">報酬點數</th>'
                '</tr></thead><tbody>'
                + _row_html("波段統計", "週線濾網 ＋ 日線條件", bt["swing"])
                + _row_html("短線統計", "日線濾網 ＋ 30分條件", bt["short"])
                + _row_html("20T 濾網 + 30K", "30分 20T 均線濾網 ＋ 30分條件", bt["ma20_30m"])
                + '</tbody></table>'
                '<div style="font-size:11.5px;color:#64748b;margin-top:8px;">※ 僅統計已結束區間之模型點數（未計交易摩擦成本）；進行中訊號另列參考。</div>'
                '</div>'
            )
            st.markdown(bt_html, unsafe_allow_html=True)


render_live_board(target_choice, stock_code_input, force_clicked)

@st.cache_resource
def _online_sessions():
    return {}


def _get_online_count(ttl_sec: int = 120) -> int:
    import time
    sessions = _online_sessions()
    now = time.time()
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        ctx = get_script_run_ctx()
        sid = ctx.session_id if ctx else None
    except Exception:
        sid = None
    if sid:
        sessions[sid] = now
    for k in [k for k, ts in list(sessions.items()) if now - ts > ttl_sec]:
        sessions.pop(k, None)
    return max(1, len(sessions))


online_total = 1027 + _get_online_count()
st.markdown(
    '<div style="text-align:center;margin-top:24px;padding-top:12px;border-top:1px solid #1e293b;font-size:12px;line-height:1.8;">'
    '<div>👋 <a href="https://herman917.github.io/herman-home/" target="_blank" rel="noopener noreferrer" style="color:#38bdf8;text-decoration:none;">https://herman917.github.io/herman-home/</a></div>'
    f'<div style="color:#94a3b8;">在線人數: {online_total}</div>'
    '<div style="color:#64748b;font-size:11.5px;margin-top:4px;">© 2026 Herman｜台股陰陽波段觀測系統 · 本系統演算法、介面設計與內容受著作權及智慧財產權法保護，未經授權禁止重製、轉載或商業使用</div>'
    '<div style="color:#94a3b8;font-size:11px;margin-top:2px;">訂閱及使用條款：本工具僅呈現使用者設定之技術條件與 K 線歷史統計數據，不構成買賣指示或任何投資建議；所有交易決策、風險與盈虧均由使用者自行評估與負擔。</div>'
    '</div>',
    unsafe_allow_html=True,
)
