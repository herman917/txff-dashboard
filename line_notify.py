"""
台股陰陽觀測 - LINE Messaging API 定時推播腳本 (line_notify.py)
規則：
1. 盤中 09:00 ~ 14:15（台北時間週一至週五）整點檢查：09:00、14:00 定時通知；10:00～13:00 發生陰陽轉換通知。
2. 若 30分 / 日 / 週 狀態或綜合狀態（雙陽 / 雙陰 / 觀望等）剛切換 -> 立即推播。
3. 定時推播 LIVE：09:00、14:00（容許排程延遲 29 分鐘內補發，同一時段不重複）。
"""

import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx

from crawler import TaiexMarketService
from indicators import (
    evaluate_all_timeframes,
    evaluate_taiji_resonance,
)
from outlook import (
    evaluate_market_outlook,
    fetch_external_outlook_factors,
    get_0600_anchor_key,
)

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"
LINE_MULTICAST_URL = "https://api.line.me/v2/bot/message/multicast"


FIXED_SLOTS = [(9, 0), (14, 0)]


def _is_in_notify_window(now: datetime) -> bool:
    """台北時間週一至週五 08:45 ~ 14:15"""
    if now.weekday() >= 5:
        return False
    hhmm = now.hour * 100 + now.minute
    return 845 <= hhmm <= 1415


def _match_fixed_slot(now: datetime) -> Optional[str]:
    """若目前時間落在任一固定通知時段 [slot, slot + 29m] 內，回傳該時段 ID"""
    today = now.strftime("%Y-%m-%d")
    cur_mins = now.hour * 60 + now.minute
    for sh, sm in FIXED_SLOTS:
        slot_mins = sh * 60 + sm
        if 0 <= (cur_mins - slot_mins) <= 29:
            return f"{today} {sh:02d}:{sm:02d}"
    return None


def _action_label(st1: str, st2: str, prefix: str = "", ma20_above: Optional[bool] = None) -> str:
    if st1 in ("陽", "在陽") and st2 in ("陽", "在陽") and ma20_above is not False:
        return f"🔴 {prefix}雙陽"
    if (st1 in ("陽", "在陽") and st2 in ("陽", "在陽") and ma20_above is False) or (st1 == "陰動" and st2 in ("陽", "在陽")):
        return f"🟠 {prefix}轉陽"
    if st1 in ("陰", "在陰") and st2 in ("陰", "在陰") and ma20_above is not True:
        return f"🟢 {prefix}雙陰"
    if (st1 in ("陰", "在陰") and st2 in ("陰", "在陰") and ma20_above is True) or (st1 == "陽動" and st2 in ("陰", "在陰")):
        return f"🔵 {prefix}轉陰"
    return f"⚪ {prefix}觀望"


def _resolve_phase_state(tf: Dict[str, Any]) -> Dict[str, Any]:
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


def _compute_yinyang_index(timeframes: list) -> Dict[str, Any]:
    """計算加權陰陽指數（30分×1 + 日×5 + 週×25，範圍 -62 ~ +62）與消長箭頭"""
    tf_map = {t["timeframe"]: t for t in timeframes}
    p30 = _resolve_phase_state(tf_map.get("30m", {}))
    p1d = _resolve_phase_state(tf_map.get("1d", {}))
    pwk = _resolve_phase_state(tf_map.get("1wk", {}))

    score = p30["score"] * 1 + p1d["score"] * 5 + pwk["score"] * 25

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
        arrow_char, arrow_label, arrow_color = "▲", "陽盛延續", "#dc2626"
    elif score <= -62:
        arrow_char, arrow_label, arrow_color = "▼", "陰盛延續", "#059669"
    elif momentum > 0:
        arrow_label = "向陽增長" if score >= 0 else "向陰消減"
        arrow_char, arrow_color = "↗", "#dc2626"
    elif momentum < 0:
        arrow_label = "向陽消減" if score >= 0 else "向陰增長"
        arrow_char, arrow_color = "↘", "#059669"
    else:
        arrow_char, arrow_label, arrow_color = "▶", "多空拉鋸", "#475569"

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
        "arrow_char": arrow_char,
        "arrow_label": arrow_label,
        "arrow_color": arrow_color,
        "zone_label": zone_label,
        "phases": {"30m": p30, "1d": p1d, "1wk": pwk},
    }


def _tf_desc(tf_obj: Dict[str, Any], phase_label: Optional[str] = None, with_emoji: bool = True) -> str:
    st = phase_label or (tf_obj.get("streak") or {}).get("status", "盤整")
    if with_emoji:
        if st == "陽動":
            icon = "🔴🟢陽動"
        elif st == "陰動":
            icon = "🟢🔴陰動"
        elif st in ("陽", "在陽"):
            icon = f"🔴{st}"
        elif st in ("陰", "在陰"):
            icon = f"🟢{st}"
        else:
            icon = "⚪盤整"
    else:
        icon = st if st in ("陽", "在陽", "陽動", "陰", "在陰", "陰動") else "盤整"
    markers = tf_obj.get("chart_markers") or []
    act = next((m for m in reversed(markers) if not m.get("invalidated")), None)
    pat = (act or {}).get("pattern") or (tf_obj.get("reversal") or {}).get("pattern") or ""
    return f"{icon} ({pat})" if pat else icon


def _load_state(path: Path) -> Dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_state(path: Path, state: Dict[str, Any]) -> None:
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


async def _fetch_board_snapshot() -> Dict[str, Any]:
    svc = TaiexMarketService()
    await svc.initialize_history()
    await svc.poll_realtime_quote("TXFF", force=True)
    snap = await svc.get_snapshot()
    quote = snap["quote"]
    tfs = evaluate_all_timeframes(snap["candles_by_tf"], quote["price"])

    # 額外計算 15分K 陰陽狀態供 LINE 推播使用
    res = evaluate_taiji_resonance(tfs)
    return {
        "quote": quote,
        "timeframes": tfs,
        "resonance": res,
        "candles_30m": snap["candles_by_tf"].get("30m") or [],
    }


def _build_morning_report_message(snapshot: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """組裝每日 07:30 發送的太極早報 LINE Flex 訊息與純文字備援"""
    ak = get_0600_anchor_key(now)
    ext = fetch_external_outlook_factors(ak)
    ol = evaluate_market_outlook(snapshot.get("candles_30m") or [], ext=ext, anchor_key=ak)

    tf_map = {t["timeframe"]: t for t in snapshot["timeframes"]}
    tf_1d = tf_map.get("1d", {})
    yy = _compute_yinyang_index(snapshot["timeframes"])
    wk_ph = yy["phases"]["1wk"]["phase"]
    d_ph = yy["phases"]["1d"]["phase"]
    ma20_1d_above = (tf_1d.get("ma20") or {}).get("above")
    swing_op = _action_label(wk_ph, d_ph, ma20_above=ma20_1d_above)

    night_chg = ol.get("night_chg")
    sox_pct = ext.get("sox_pct")
    spot_yi = ext.get("foreign_spot_yi")
    oi = ext.get("foreign_oi")
    oi_chg = ext.get("foreign_oi_chg")
    twd_rate = ext.get("twd_rate")
    twd_pct = ext.get("twd_pct")

    def _fmt_arrow(val: Optional[float], text_val: str, invert: bool = False) -> Tuple[str, str]:
        if val is None or val == 0:
            return f"▬ {text_val}", "#475569"
        is_up = val > 0
        bullish = (not is_up) if invert else is_up
        col = "#dc2626" if bullish else "#059669"
        sym = "▲" if is_up else "▼"
        return f"{sym} {text_val}", col

    night_txt, night_col = _fmt_arrow(night_chg, f"{'+' if (night_chg or 0) > 0 else ''}{night_chg:,.0f} 點" if night_chg is not None else "--")
    sox_txt, sox_col = _fmt_arrow(sox_pct, f"{'+' if (sox_pct or 0) > 0 else ''}{sox_pct:.2f}%" if sox_pct is not None else "--")
    spot_txt, spot_col = _fmt_arrow(spot_yi, f"{'+' if (spot_yi or 0) > 0 else ''}{spot_yi:,.1f} 億" if spot_yi is not None else "--")

    if oi is not None:
        oi_base = f"淨多 {oi/1e4:.1f} 萬" if oi >= 0 else f"淨空 {abs(oi)/1e4:.1f} 萬"
        if oi_chg is not None and oi_chg != 0:
            sym = "▲" if ((oi < 0 and oi_chg < 0) or (oi >= 0 and oi_chg > 0)) else "▼"
            oi_txt = f"{oi_base} ({sym}{abs(oi_chg):,})"
            oi_col = "#059669" if oi_chg < 0 else "#dc2626"
        else:
            oi_txt, oi_col = oi_base, "#1e293b"
    else:
        oi_txt, oi_col = "--", "#475569"

    if twd_rate is not None:
        tp = twd_pct or 0.0
        if tp >= 0.08:
            twd_txt, twd_col = f"{twd_rate:.2f} (▲貶)", "#059669"
        elif tp <= -0.08:
            twd_txt, twd_col = f"{twd_rate:.2f} (▼升)", "#dc2626"
        else:
            twd_txt, twd_col = f"{twd_rate:.2f} (▬平)", "#475569"
    else:
        twd_txt, twd_col = "--", "#475569"

    def _kv_row(k: str, v: str, v_col: str) -> Dict[str, Any]:
        return {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": k, "size": "xs", "color": "#64748b", "flex": 2},
                {"type": "text", "text": v, "size": "xs", "color": v_col, "weight": "bold", "align": "end", "flex": 3},
            ],
        }

    text = (
        f"📰 太極早報 06:00（{ol['anchor_date']}）\n"
        f"推演：{ol['title']}\n"
        f"{ol['desc']}\n"
        f"{ol['path_text']}\n"
        f"━━━━━━━━━━\n"
        f"波段：{swing_op}（週{wk_ph} · 日{d_ph}）\n"
        f"台指夜盤：{night_txt}\n"
        f"費半指數：{sox_txt}\n"
        f"外資現貨：{spot_txt}\n"
        f"外資期貨：{oi_txt}\n"
        f"台幣匯率：{twd_txt}\n"
        f"━━━━━━━━━━\n"
        f"https://txff-dashboard.streamlit.app/"
    )

    flex_msg = {
        "type": "flex",
        "altText": f"📰 太極早報（{ol['anchor_date']}）{ol['title']}｜夜盤 {night_txt}",
        "contents": {
            "type": "bubble",
            "size": "kilo",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": ol["header_bg"],
                "paddingAll": "12px",
                "contents": [
                    {"type": "text", "text": f"📰 太極早報 06:00（{ol['anchor_date']}）", "color": "#ffffff", "weight": "bold", "size": "sm"},
                    {"type": "text", "text": f"發送時間：{now.strftime('%m/%d %H:%M')}", "color": "#e2e8f0", "size": "xs", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "paddingAll": "12px",
                "contents": [
                    {"type": "text", "text": ol["title"], "weight": "bold", "size": "lg", "color": "#0f172a"},
                    {"type": "text", "text": ol["desc"], "size": "xs", "color": "#334155", "wrap": True},
                    {
                        "type": "box",
                        "layout": "vertical",
                        "backgroundColor": "#f8fafc",
                        "cornerRadius": "8px",
                        "paddingAll": "8px",
                        "contents": [
                            {"type": "text", "text": ol["path_text"], "size": "xs", "weight": "bold", "color": "#1e293b", "wrap": True}
                        ],
                    },
                    {"type": "separator"},
                    {"type": "text", "text": f"☯️ 波段：{swing_op}（週{wk_ph} · 日{d_ph}）", "size": "xs", "weight": "bold", "color": "#0f172a", "wrap": True},
                    {"type": "separator"},
                    _kv_row("台指夜盤", night_txt, night_col),
                    _kv_row("費半指數", sox_txt, sox_col),
                    _kv_row("外資現貨", spot_txt, spot_col),
                    _kv_row("外資期貨", oi_txt, oi_col),
                    _kv_row("台幣匯率", twd_txt, twd_col),
                    {"type": "separator"},
                    {
                        "type": "text",
                        "text": "開啟太極陰陽即時看板 →",
                        "size": "xs",
                        "color": "#2563eb",
                        "weight": "bold",
                        "align": "center",
                        "action": {"type": "uri", "label": "開啟看板", "uri": "https://txff-dashboard.streamlit.app/"},
                    },
                ],
            },
        },
    }
    return {"text": text, "message": flex_msg}


def _build_message(
    snapshot: Dict[str, Any],
    event_tag: str,
    now: datetime,
    prev_states: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    quote = snapshot["quote"]
    tf_map = {t["timeframe"]: t for t in snapshot["timeframes"]}
    tf_wk = tf_map.get("1wk", {})
    tf_1d = tf_map.get("1d", {})
    tf_30 = tf_map.get("30m", {})

    wk_st = (tf_wk.get("streak") or {}).get("status", "盤整")
    d_st = (tf_1d.get("streak") or {}).get("status", "盤整")
    m30_st = (tf_30.get("streak") or {}).get("status", "盤整")

    yy = _compute_yinyang_index(snapshot["timeframes"])
    phases = yy["phases"]
    wk_ph = phases["1wk"]["phase"]
    d_ph = phases["1d"]["phase"]
    m30_ph = phases["30m"]["phase"]

    ma20_1d_above = (tf_1d.get("ma20") or {}).get("above")
    ma20_30m_above = (tf_30.get("ma20") or {}).get("above")
    swing_op = _action_label(wk_ph, d_ph, ma20_above=ma20_1d_above)
    short_op = _action_label(d_ph, m30_ph, ma20_above=ma20_30m_above)

    chg = quote.get("change") or 0.0
    chg_pct = quote.get("change_pct") or 0.0
    sign = "+" if chg > 0 else ""

    prev_map = prev_states or {}
    is_switch = "陰陽轉換" in event_tag

    def _tf_line(label: str, tf_key: str, tf_obj: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        cur_st = (tf_obj.get("streak") or {}).get("status", "盤整")
        cur_ph = (phases.get(tf_key) or {}).get("phase", cur_st)
        prev_st = prev_map.get(tf_key)
        changed = is_switch and bool(prev_st) and prev_st != cur_st
        desc_txt = _tf_desc(tf_obj, phase_label=cur_ph, with_emoji=True)
        prev_note = f"（原：{prev_st}）" if changed else ""
        line_txt = f"{label}：{desc_txt}{prev_note}"

        color = "#1e293b"
        weight = "regular"
        if changed:
            weight = "bold"
            if cur_st == "陽":
                color = "#dc2626"
            elif cur_st == "陰":
                color = "#059669"

        if cur_ph in ("陰動", "陽動"):
            left_col = "#10b981" if cur_ph == "陰動" else "#f43f5e"
            right_col = "#f43f5e" if cur_ph == "陰動" else "#10b981"
            flex_desc = _tf_desc(tf_obj, phase_label=cur_ph, with_emoji=False)
            dot_box = {
                "type": "box",
                "layout": "horizontal",
                "width": "13px",
                "height": "13px",
                "cornerRadius": "7px",
                "flex": 0,
                "contents": [
                    {"type": "box", "layout": "vertical", "flex": 1, "height": "13px", "backgroundColor": left_col, "contents": []},
                    {"type": "box", "layout": "vertical", "flex": 1, "height": "13px", "backgroundColor": right_col, "contents": []},
                ],
            }
            val_node: Dict[str, Any] = {
                "type": "box",
                "layout": "horizontal",
                "alignItems": "center",
                "spacing": "xs",
                "flex": 1,
                "contents": [
                    dot_box,
                    {"type": "text", "text": f"{flex_desc}{prev_note}", "size": "sm", "color": color, "weight": weight, "wrap": True, "flex": 1},
                ],
            }
        else:
            val_node = {"type": "text", "text": f"{desc_txt}{prev_note}", "size": "sm", "color": color, "weight": weight, "wrap": True, "flex": 1}

        row_box = {
            "type": "box",
            "layout": "horizontal",
            "alignItems": "center",
            "contents": [
                {
                    "type": "box",
                    "layout": "vertical",
                    "width": "58px",
                    "flex": 0,
                    "contents": [{"type": "text", "text": f"{label}：", "size": "sm", "color": "#475569"}],
                },
                val_node,
            ],
        }
        return line_txt, row_box

    def _op_row(label: str, cur_op: str, combo: str, prev_key: str) -> Tuple[str, Dict[str, Any]]:
        def _clean_op(val: str) -> str:
            return (
                val.replace("⚪ ", "")
                .replace("⚪", "")
                .replace("🔴 ", "")
                .replace("🟢 ", "")
                .replace("🟠 ", "")
                .replace("🔵 ", "")
                .replace("短線", "")
                .strip()
            )

        prev_op = prev_map.get(prev_key)
        clean_prev = _clean_op(prev_op) if prev_op else ""
        clean_cur = _clean_op(cur_op)
        changed = is_switch and bool(clean_prev) and clean_prev != clean_cur
        prev_note = f"（原：{clean_prev}）" if changed else ""
        full_txt = f"{cur_op}（{combo}）{prev_note}"
        col = "#0f172a"
        if changed:
            if "雙陽" in cur_op:
                col = "#dc2626"
            elif "雙陰" in cur_op:
                col = "#059669"
        box = {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {
                    "type": "box",
                    "layout": "vertical",
                    "width": "58px",
                    "flex": 0,
                    "contents": [{"type": "text", "text": f"{label}：", "size": "sm", "weight": "bold", "color": "#0f172a"}],
                },
                {"type": "text", "text": full_txt, "size": "sm", "weight": "bold", "color": col, "wrap": True, "flex": 1},
            ],
        }
        return f"{label}：{full_txt}", box

    wk_txt, wk_box = _tf_line("週", "1wk", tf_wk)
    d_txt, d_box = _tf_line("日", "1d", tf_1d)
    m30_txt, m30_box = _tf_line("30分", "30m", tf_30)
    sw_txt, sw_box = _op_row("波段", swing_op, f"週{wk_ph}+日{d_ph}", "swing")
    sh_txt, sh_box = _op_row("短線", short_op, f"日{d_ph}+30{m30_ph}", "short")

    sc = yy["score"]
    sc_sign = "+" if sc > 0 else ""
    sc_color = "#dc2626" if sc > 0 else ("#059669" if sc < 0 else "#1e293b")
    yy_detail_txt = (
        f'30分:{m30_ph}({phases["30m"]["score"]:+d}×1) · '
        f'日:{d_ph}({phases["1d"]["score"]:+d}×5) · '
        f'週:{wk_ph}({phases["1wk"]["score"]:+d}×25)'
    )
    pct = max(2, min(50, round(abs(sc) / 62.0 * 50.0))) if sc != 0 else 0
    if sc > 0:
        bar_segments = [
            {"type": "box", "layout": "vertical", "flex": 50, "height": "8px", "backgroundColor": "#e2e8f0", "cornerRadius": "4px", "contents": []},
            {"type": "box", "layout": "vertical", "flex": 0, "width": "2px", "height": "10px", "backgroundColor": "#475569", "contents": []},
            {"type": "box", "layout": "vertical", "flex": pct, "height": "8px", "backgroundColor": "#e11d48", "cornerRadius": "4px", "contents": []},
        ]
        if 50 - pct > 0:
            bar_segments.append({"type": "box", "layout": "vertical", "flex": 50 - pct, "height": "8px", "backgroundColor": "#e2e8f0", "cornerRadius": "4px", "contents": []})
    elif sc < 0:
        bar_segments = []
        if 50 - pct > 0:
            bar_segments.append({"type": "box", "layout": "vertical", "flex": 50 - pct, "height": "8px", "backgroundColor": "#e2e8f0", "cornerRadius": "4px", "contents": []})
        bar_segments.extend([
            {"type": "box", "layout": "vertical", "flex": pct, "height": "8px", "backgroundColor": "#059669", "cornerRadius": "4px", "contents": []},
            {"type": "box", "layout": "vertical", "flex": 0, "width": "2px", "height": "10px", "backgroundColor": "#475569", "contents": []},
            {"type": "box", "layout": "vertical", "flex": 50, "height": "8px", "backgroundColor": "#e2e8f0", "cornerRadius": "4px", "contents": []},
        ])
    else:
        bar_segments = [
            {"type": "box", "layout": "vertical", "flex": 50, "height": "8px", "backgroundColor": "#e2e8f0", "cornerRadius": "4px", "contents": []},
            {"type": "box", "layout": "vertical", "flex": 0, "width": "3px", "height": "10px", "backgroundColor": "#475569", "contents": []},
            {"type": "box", "layout": "vertical", "flex": 50, "height": "8px", "backgroundColor": "#e2e8f0", "cornerRadius": "4px", "contents": []},
        ]

    yy_flex_box = {
        "type": "box",
        "layout": "vertical",
        "backgroundColor": "#f8fafc",
        "borderColor": "#cbd5e1",
        "borderWidth": "1px",
        "cornerRadius": "8px",
        "paddingAll": "10px",
        "spacing": "xs",
        "contents": [
            {
                "type": "box",
                "layout": "horizontal",
                "alignItems": "center",
                "contents": [
                    {"type": "text", "text": f"☯️ 陰陽指數 {sc_sign}{sc}", "size": "sm", "weight": "bold", "color": sc_color, "flex": 0},
                    {"type": "text", "text": f"{yy['zone_label']} · {yy['arrow_char']} {yy['arrow_label']}", "size": "xs", "weight": "bold", "color": yy["arrow_color"], "align": "end", "flex": 1},
                ],
            },
            {"type": "box", "layout": "horizontal", "alignItems": "center", "spacing": "xs", "contents": [
                {"type": "text", "text": "-62", "size": "xxs", "color": "#059669", "weight": "bold", "flex": 0},
                {"type": "box", "layout": "horizontal", "alignItems": "center", "flex": 1, "contents": bar_segments},
                {"type": "text", "text": "+62", "size": "xxs", "color": "#dc2626", "weight": "bold", "flex": 0},
            ]},
        ],
    }

    sig = f"{wk_st}|{d_st}|{m30_st}|{swing_op}|{short_op}"
    text = (
        f"{event_tag} 台股陰陽波段觀測\n"
        f"時間：{now.strftime('%m/%d %H:%M')}\n"
        f"☯️ 陰陽指數：{sc_sign}{sc}（{yy['zone_label']} · {yy['arrow_char']} {yy['arrow_label']}）\n"
        f"━━━━━━━━━━\n"
        f"TXFF：{quote['price']:,.0f} ({sign}{chg:,.0f} / {sign}{chg_pct:.2f}%)\n"
        f"━━━━━━━━━━\n"
        f"{wk_txt}\n"
        f"{d_txt}\n"
        f"{m30_txt}\n"
        f"━━━━━━━━━━\n"
        f"{sw_txt}\n"
        f"{sh_txt}\n"
        f"━━━━━━━━━━\n"
        f"定時通知：09:00、14:00\n"
        f"陰陽轉換：10:00～13:00 整點發生轉換通知\n"
        f"https://txff-dashboard.streamlit.app/"
    )

    price_col = "#dc2626" if chg > 0 else ("#059669" if chg < 0 else "#1e293b")
    header_col = "#b91c1c" if is_switch else "#0f172a"
    flex_msg = {
        "type": "flex",
        "altText": f"{event_tag} 陰陽指數{sc_sign}{sc}({yy['arrow_char']}{yy['arrow_label']}) | TXFF {quote['price']:,.0f}",
        "contents": {
            "type": "bubble",
            "size": "kilo",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": header_col,
                "paddingAll": "12px",
                "contents": [
                    {"type": "text", "text": f"{event_tag} 台股陰陽波段觀測", "color": "#ffffff", "weight": "bold", "size": "sm"},
                    {"type": "text", "text": f"時間：{now.strftime('%m/%d %H:%M')}", "color": "#cbd5e1", "size": "xs", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "paddingAll": "12px",
                "contents": [
                    yy_flex_box,
                    {
                        "type": "text",
                        "text": f"TXFF：{quote['price']:,.0f} ({sign}{chg:,.0f} / {sign}{chg_pct:.2f}%)",
                        "weight": "bold",
                        "size": "md",
                        "color": price_col,
                    },
                    {"type": "separator"},
                    wk_box,
                    d_box,
                    m30_box,
                    {"type": "separator"},
                    sw_box,
                    sh_box,
                    {"type": "separator"},
                    {"type": "text", "text": "定時通知：09:00、14:00", "size": "xxs", "color": "#64748b", "wrap": True},
                    {"type": "text", "text": "陰陽轉換：10:00～13:00 整點發生轉換通知", "size": "xxs", "color": "#64748b", "wrap": True},
                    {
                        "type": "text",
                        "text": "https://txff-dashboard.streamlit.app/",
                        "size": "xs",
                        "color": "#2563eb",
                        "weight": "bold",
                        "wrap": True,
                        "action": {"type": "uri", "label": "開啟看板", "uri": "https://txff-dashboard.streamlit.app/"},
                    },
                ],
            },
        },
    }
    return {"sig": sig, "text": text, "message": flex_msg}


def _send_line_push(token: str, target_id: str, message_obj: Dict[str, Any]) -> None:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    targets = [t.strip() for t in target_id.split(",") if t.strip()]
    if len(targets) > 1:
        url = LINE_MULTICAST_URL
        payload = {"to": targets, "messages": [message_obj]}
    else:
        url = LINE_PUSH_URL
        payload = {"to": targets[0], "messages": [message_obj]}
    resp = httpx.post(url, headers=headers, json=payload, timeout=15.0)
    if resp.status_code >= 400:
        raise RuntimeError(f"LINE API {resp.status_code}: {resp.text}")


def main() -> None:
    parser = argparse.ArgumentParser(description="LINE 陰陽觀測推播")
    parser.add_argument("--dry-run", action="store_true", help="僅印出訊息，不實際發送 LINE")
    parser.add_argument("--force", action="store_true", help="忽略時段與防重複限制，強制發送")
    parser.add_argument("--mode", choices=["auto", "morning", "intraday"], default=os.getenv("NOTIFY_MODE", "auto"), help="推播模式")
    args = parser.parse_args()

    now = datetime.now(TAIPEI_TZ)
    force = args.force or os.getenv("FORCE_SEND", "") == "1"
    hhmm = now.hour * 100 + now.minute

    mode = args.mode
    if mode == "auto":
        if now.weekday() < 5 and (720 <= hhmm <= 759):
            mode = "morning"
        elif _is_in_notify_window(now):
            mode = "intraday"
        elif not force and not args.dry_run:
            print(f"[SKIP] 非推播時段 ({now.strftime('%Y-%m-%d %H:%M')})")
            return
        else:
            mode = "intraday"

    state_path = Path(os.getenv("LINE_STATE_FILE", ".line_notify_state.json"))
    prev = _load_state(state_path)
    today_prefix = now.strftime("%Y-%m-%d")

    if mode == "morning":
        if not force and not args.dry_run:
            if now.weekday() >= 5 or not (720 <= hhmm <= 759):
                print(f"[SKIP] 非太極早報時段 ({now.strftime('%Y-%m-%d %H:%M')})")
                return
            if prev.get("morning_date") == today_prefix:
                print(f"[SKIP] 今日太極早報已發送 ({today_prefix})")
                return

        snapshot = asyncio.run(_fetch_board_snapshot())
        msg = _build_morning_report_message(snapshot, now)
        if args.dry_run:
            print("--- MORNING DRY RUN ---")
            print(msg["text"])
            return

        token = (os.getenv("LINE_MORNING_CHANNEL_ACCESS_TOKEN", "").strip() or os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip())
        target_id = (os.getenv("LINE_MORNING_TARGET_ID", "").strip() or os.getenv("LINE_TARGET_ID", "").strip())
        if not token or not target_id:
            raise RuntimeError("請設定環境變數 LINE_MORNING_CHANNEL_ACCESS_TOKEN / LINE_CHANNEL_ACCESS_TOKEN 與 TARGET_ID")

        _send_line_push(token, target_id, msg["message"])
        new_state = dict(prev)
        new_state["morning_date"] = today_prefix
        new_state["updated_at"] = now.isoformat()
        _save_state(state_path, new_state)
        print(f"[SENT] 📰 太極早報 -> {target_id}")
        return

    if not force and not args.dry_run and not _is_in_notify_window(now):
        print(f"[SKIP] 非盤中推播時段 ({now.strftime('%Y-%m-%d %H:%M')})")
        return

    prev_sig: Optional[str] = prev.get("last_sig")
    sent_slots = [s for s in (prev.get("sent_slots") or []) if s.startswith(today_prefix)]
    matched_slot = _match_fixed_slot(now)

    prev_states: Dict[str, str] = {}
    if prev_sig:
        parts = prev_sig.split("|")
        if len(parts) >= 3:
            prev_states = {"1wk": parts[0], "1d": parts[1], "30m": parts[2]}
        if len(parts) == 5:
            prev_states["swing"] = parts[3]
            prev_states["short"] = parts[4]
        elif len(parts) >= 6:
            prev_states["swing"] = parts[4]
            prev_states["short"] = parts[5]

    snapshot = asyncio.run(_fetch_board_snapshot())
    # 先組出 sig 判斷是否為狀態切換
    probe = _build_message(snapshot, "🔔【陰陽轉換】", now, prev_states=prev_states)
    sig = probe["sig"]

    if prev_sig is None or sig != prev_sig:
        event_tag = "🔔【陰陽轉換】"
        should_send = True
    elif matched_slot and matched_slot not in sent_slots:
        event_tag = "📡【定時通知】"
        should_send = True
    elif force:
        event_tag = "📡【定時通知】"
        should_send = True
    else:
        should_send = False

    if not should_send and not args.dry_run:
        print(f"[SKIP] 狀態未變且非待發固定時段 ({now.strftime('%H:%M')})")
        return

    msg = _build_message(snapshot, event_tag if should_send else "📡【定時通知】", now, prev_states=prev_states)
    if args.dry_run:
        print("--- DRY RUN ---")
        print(msg["text"])
        return

    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    target_id = os.getenv("LINE_TARGET_ID", "").strip()
    if not token or not target_id:
        raise RuntimeError("請設定環境變數 LINE_CHANNEL_ACCESS_TOKEN 與 LINE_TARGET_ID")

    _send_line_push(token, target_id, msg["message"])
    if matched_slot and matched_slot not in sent_slots:
        sent_slots.append(matched_slot)
    _save_state(
        state_path,
        {
            "last_sig": sig,
            "sent_slots": sent_slots,
            "morning_date": prev.get("morning_date", ""),
            "updated_at": now.isoformat(),
        },
    )
    print(f"[SENT] {event_tag} -> {target_id}")


if __name__ == "__main__":
    main()
