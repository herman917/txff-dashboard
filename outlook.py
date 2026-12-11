"""
台股陰陽觀測 - 每日 06:00 太極早報與盤勢推演共用模組 (outlook.py)
整合台指期夜盤、美股（費半/那指/TSM ADR）、外資現貨買賣超、外資期貨未平倉與台幣匯率。
"""

from datetime import datetime, timedelta, timezone
import math
from typing import Any, Dict, List, Optional, Tuple

import httpx
import yfinance as yf

TAIPEI_TZ = timezone(timedelta(hours=8))


def get_0600_anchor_key(now: Optional[datetime] = None) -> str:
    """每日週一至週五 06:00 鎖定一次太極早報基準，不隨登入時間重算"""
    cur = now.astimezone(TAIPEI_TZ) if now else datetime.now(TAIPEI_TZ)
    if cur.weekday() < 5 and cur.hour >= 6:
        dt = cur.replace(hour=6, minute=0, second=0, microsecond=0)
    else:
        dt = (cur - timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
        while dt.weekday() >= 5:
            dt = dt - timedelta(days=1)
    return dt.strftime("%Y-%m-%d %H:%M")


def fetch_external_outlook_factors(anchor_key: str) -> Dict[str, Any]:
    """依每日 06:00 基準抓取公開指標（美股、06:00 台幣匯率、外資現貨買賣超、外資期貨未平倉）"""
    try:
        anchor_dt = datetime.strptime(anchor_key, "%Y-%m-%d %H:%M").replace(tzinfo=TAIPEI_TZ)
    except Exception:
        anchor_dt = datetime.now(TAIPEI_TZ).replace(hour=6, minute=0, second=0, microsecond=0)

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
            twd_30m = twd_30m.dropna(subset=["Close"])
            bars_before = [
                (ts.timestamp(), float(row["Close"]))
                for ts, row in twd_30m.iterrows()
                if ts.timestamp() <= anchor_ts + 1800 and math.isfinite(float(row["Close"]))
            ]
            if bars_before:
                c1 = bars_before[-1][1]
        c0 = None
        if twd_1d is not None and not twd_1d.empty:
            twd_1d = twd_1d.dropna(subset=["Close"])
            prev_1d = twd_1d[twd_1d.index.date < anchor_dt.date()]
            if not prev_1d.empty:
                c0 = float(prev_1d["Close"].iloc[-1])
                if c1 is None:
                    c1 = float(twd_1d["Close"].iloc[-1])
        if c1 is not None and c0 is not None and math.isfinite(c1) and math.isfinite(c0) and c0 > 0:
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


def extract_txff_night_session(candles_30m: list, anchor_key: str = "") -> Tuple[Optional[float], Optional[float]]:
    """從 TXFF 30 分 K 擷取該日 06:00 基準前最近一次完整夜盤（15:00 ~ 次日 05:00）漲跌點數與幅度%"""
    if not candles_30m:
        return None, None

    max_s_key = anchor_key[:10] if anchor_key else ""
    sessions: Dict[str, list] = {}
    for c in candles_30m:
        dt = datetime.fromtimestamp(c["timestamp"], TAIPEI_TZ)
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


def build_outlook_svg(points: list, stroke: str, uid: str = "txf") -> str:
    """產生輕量 SVG 日內走勢示意縮圖（含昨收虛線、路徑與目前時間紅點）"""
    pts_str = " ".join(f"{x},{y}" for x, y in points)
    area_str = f"0,34 {pts_str} 96,34"
    sx, sy = points[0]
    ex, ey = points[-1]

    now_tw = datetime.now(TAIPEI_TZ)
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


def evaluate_market_outlook(
    candles_30m: list,
    ext: Optional[Dict[str, Any]] = None,
    anchor_key: Optional[str] = None,
) -> Dict[str, Any]:
    """綜合台指夜盤、美股、外資現貨/期貨與台幣匯率產出當日 06:00 太極早報結果"""
    ak = anchor_key or get_0600_anchor_key()
    data_ext = ext if ext is not None else fetch_external_outlook_factors(ak)
    night_chg, night_pct = extract_txff_night_session(candles_30m, anchor_key=ak)

    us_vals = [
        (data_ext.get("tsm_pct"), 0.50),
        (data_ext.get("sox_pct"), 0.35),
        (data_ext.get("ixic_pct"), 0.15),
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

    trend_score = 0.0
    spot_yi = data_ext.get("foreign_spot_yi")
    if spot_yi is not None:
        if spot_yi >= 80:
            trend_score += 1.5
        elif spot_yi >= 20:
            trend_score += 0.5
        elif spot_yi <= -80:
            trend_score -= 1.5
        elif spot_yi <= -20:
            trend_score -= 0.5

    oi = data_ext.get("foreign_oi")
    oi_chg = data_ext.get("foreign_oi_chg")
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

    twd_pct = data_ext.get("twd_pct")
    if twd_pct is not None:
        if twd_pct <= -0.08:
            trend_score += 1.0
        elif twd_pct >= 0.08:
            trend_score -= 1.0

    if open_score >= 1 and trend_score >= 1.0:
        title = "開高走高・偏多架構"
        desc = "夜盤美股強且外資台幣偏多，買盤易續推高點"
        path_text = "📈 開高 → 回測有守 → 震盪走高"
        header_bg = "#b91c1c"
        fg, bg, bd, stroke = "#fb7185", "rgba(225,29,72,0.16)", "rgba(244,63,94,0.48)", "#fb7185"
        pts = [(4, 24), (16, 15), (40, 17), (68, 10), (92, 5)]
    elif open_score >= 1 and trend_score <= -1.0:
        title = "開高遇壓・慎防回落"
        desc = "夜盤美股帶動開高，但外資偏空且台幣偏貶，防開高走低"
        path_text = "⚠️ 開高 → 測試高點 → 遇壓回落"
        header_bg = "#b45309"
        fg, bg, bd, stroke = "#fcd34d", "rgba(245,158,11,0.14)", "rgba(251,191,36,0.45)", "#fbbf24"
        pts = [(4, 24), (16, 8), (40, 7), (68, 18), (92, 26)]
    elif open_score >= 1:
        title = "開高震盪・高檔整理"
        desc = "夜盤偏多開高，籌碼匯率中性，易呈高檔橫盤拉鋸"
        path_text = "📊 開高 → 高檔橫盤 → 區間整理"
        header_bg = "#9f1239"
        fg, bg, bd, stroke = "#fda4af", "rgba(244,63,94,0.11)", "rgba(251,113,133,0.38)", "#fda4af"
        pts = [(4, 24), (16, 12), (42, 9), (68, 14), (92, 11)]
    elif open_score <= -1 and trend_score <= -1.0:
        title = "開低走低・測撐架構"
        desc = "美股夜盤走弱疊加外資台幣偏空，留意下殺測低風險"
        path_text = "📉 開低 → 反彈無力 → 震盪測低"
        header_bg = "#047857"
        fg, bg, bd, stroke = "#34d399", "rgba(5,150,105,0.16)", "rgba(16,185,129,0.48)", "#34d399"
        pts = [(4, 8), (16, 16), (42, 15), (68, 24), (92, 30)]
    elif open_score <= -1 and trend_score >= 1.0:
        title = "開低承接・震盪走高"
        desc = "雖受夜盤拖累開低，但外資與台幣偏多，低檔具買盤承接"
        path_text = "🔄 開低 → 低檔承接 → 震盪走高"
        header_bg = "#0369a1"
        fg, bg, bd, stroke = "#38bdf8", "rgba(56,189,248,0.14)", "rgba(56,189,248,0.45)", "#38bdf8"
        pts = [(4, 9), (16, 25), (42, 26), (68, 17), (92, 10)]
    elif open_score <= -1:
        title = "開低震盪・低檔築底"
        desc = "夜盤偏弱低開，籌碼匯率未明顯表態，盤中低檔拉鋸"
        path_text = "📊 開低 → 低檔築底 → 區間拉鋸"
        header_bg = "#065f46"
        fg, bg, bd, stroke = "#6ee7b7", "rgba(16,185,129,0.11)", "rgba(52,211,153,0.38)", "#6ee7b7"
        pts = [(4, 9), (16, 22), (42, 25), (68, 19), (92, 21)]
    elif trend_score >= 1.0:
        title = "平開偏多・緩步墊高"
        desc = "早盤平盤開出，外資與台幣匯率偏多支撐，易緩步墊高"
        path_text = "📈 平開 → 買盤支撐 → 緩步墊高"
        header_bg = "#9f1239"
        fg, bg, bd, stroke = "#fda4af", "rgba(244,63,94,0.11)", "rgba(251,113,133,0.38)", "#fda4af"
        pts = [(4, 18), (20, 17), (46, 13), (70, 11), (92, 7)]
    elif trend_score <= -1.0:
        title = "平開偏空・震盪壓回"
        desc = "早盤平盤附近，外資偏空且台幣偏貶，反彈易遇調節"
        path_text = "📉 平開 → 反彈遇壓 → 震盪壓回"
        header_bg = "#065f46"
        fg, bg, bd, stroke = "#6ee7b7", "rgba(16,185,129,0.11)", "rgba(52,211,153,0.38)", "#6ee7b7"
        pts = [(4, 16), (20, 17), (46, 21), (70, 23), (92, 27)]
    else:
        title = "平盤開出・區間震盪"
        desc = "夜盤美股與外資匯率力道抵銷，盤勢以區間來回為主"
        path_text = "📊 平開 → 多空拉鋸 → 區間震盪"
        header_bg = "#0f172a"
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

    chips: List[str] = []
    if night_chg is not None:
        ns = "+" if night_chg > 0 else ""
        chips.append(f'{_icon(night_chg)}夜盤 {ns}{night_chg:,.0f}')
    if data_ext.get("sox_pct") is not None:
        sp = data_ext["sox_pct"]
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
    if data_ext.get("twd_rate") is not None:
        tp = twd_pct or 0.0
        twd_dir = "貶" if tp >= 0.08 else ("升" if tp <= -0.08 else "平")
        twd_ico = '<span style="color:#34d399;">▲</span>' if tp >= 0.08 else ('<span style="color:#fb7185;">▼</span>' if tp <= -0.08 else '<span style="color:#94a3b8;">▬</span>')
        chips.append(f"台幣 {data_ext['twd_rate']:.2f}({twd_ico}{twd_dir})")

    return {
        "anchor_key": ak,
        "anchor_date": f"{ak[5:7]}/{ak[8:10]}",
        "title": title,
        "desc": desc,
        "path_text": path_text,
        "header_bg": header_bg,
        "factors": ' <span style="color:#475569;">|</span> '.join(chips) if chips else "載入盤前指標中",
        "fg": fg,
        "bg": bg,
        "bd": bd,
        "svg": build_outlook_svg(pts, stroke),
        "night_chg": night_chg,
        "ext": data_ext,
    }
