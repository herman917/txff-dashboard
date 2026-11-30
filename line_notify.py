"""
台股陰陽觀測 - LINE Messaging API 定時推播腳本 (line_notify.py)
規則：
1. 盤中 08:45 ~ 13:55（台北時間週一至週五）每 15 分鐘檢查一次。
2. 若 30分K / 日 / 週 狀態或操作訊號（作多 / 作空 / 觀望）剛切換 -> 立即推播。
3. 固定時間推播 LIVE：08:45, 09:10, 10:10, 11:10, 12:10, 13:10, 13:45（容許排程延遲 13 分鐘內補發，同一時段不重複）。
"""

import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

import httpx

from crawler import TaiexMarketService
from indicators import evaluate_all_timeframes, evaluate_taiji_resonance

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"
LINE_MULTICAST_URL = "https://api.line.me/v2/bot/message/multicast"


FIXED_SLOTS = [(8, 45), (9, 10), (10, 10), (11, 10), (12, 10), (13, 10), (13, 45)]


def _is_in_notify_window(now: datetime) -> bool:
    """台北時間週一至週五 08:45 ~ 13:55（預留排程延遲緩衝）"""
    if now.weekday() >= 5:
        return False
    hhmm = now.hour * 100 + now.minute
    return 845 <= hhmm <= 1355


def _match_fixed_slot(now: datetime) -> Optional[str]:
    """若目前時間落在任一固定通知時段 [slot, slot + 13m] 內，回傳該時段 ID"""
    today = now.strftime("%Y-%m-%d")
    cur_mins = now.hour * 60 + now.minute
    for sh, sm in FIXED_SLOTS:
        slot_mins = sh * 60 + sm
        if 0 <= (cur_mins - slot_mins) <= 13:
            return f"{today} {sh:02d}:{sm:02d}"
    return None


def _action_label(st1: str, st2: str, prefix: str = "") -> str:
    if st1 == "陽" and st2 == "陽":
        return f"🔴 {prefix}作多"
    if st1 == "陰" and st2 == "陰":
        return f"🟢 {prefix}作空"
    return f"⚪ {prefix}觀望"


def _tf_desc(tf_obj: Dict[str, Any]) -> str:
    st = (tf_obj.get("streak") or {}).get("status", "盤整")
    icon = "🔴陽" if st == "陽" else ("🟢陰" if st == "陰" else "⚪盤整")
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
    res = evaluate_taiji_resonance(tfs)
    return {"quote": quote, "timeframes": tfs, "resonance": res}


def _build_message(snapshot: Dict[str, Any], event_tag: str, now: datetime) -> Dict[str, Any]:
    quote = snapshot["quote"]
    tf_map = {t["timeframe"]: t for t in snapshot["timeframes"]}
    tf_wk = tf_map.get("1wk", {})
    tf_1d = tf_map.get("1d", {})
    tf_30 = tf_map.get("30m", {})

    wk_st = (tf_wk.get("streak") or {}).get("status", "盤整")
    d_st = (tf_1d.get("streak") or {}).get("status", "盤整")
    m30_st = (tf_30.get("streak") or {}).get("status", "盤整")

    swing_op = _action_label(wk_st, d_st)
    short_op = _action_label(d_st, m30_st, "短線")

    chg = quote.get("change") or 0.0
    chg_pct = quote.get("change_pct") or 0.0
    sign = "+" if chg > 0 else ""

    sig = f"{wk_st}|{d_st}|{m30_st}|{swing_op}|{short_op}"
    text = (
        f"{event_tag} 台股陰陽波段觀測\n"
        f"時間：{now.strftime('%m/%d %H:%M')}\n"
        f"TXFF：{quote['price']:,.0f} ({sign}{chg:,.0f} / {sign}{chg_pct:.2f}%)\n"
        f"━━━━━━━━━━\n"
        f"週K：{_tf_desc(tf_wk)}\n"
        f"日K：{_tf_desc(tf_1d)}\n"
        f"30分K：{_tf_desc(tf_30)}\n"
        f"━━━━━━━━━━\n"
        f"波段：{swing_op}（週{wk_st}+日{d_st}）\n"
        f"短線：{short_op}（日{d_st}+30分{m30_st}）\n"
        f"━━━━━━━━━━\n"
        f"太極陰陽網站：https://txff-dashboard.streamlit.app/\n"
        f"固定通知：08:45、09:10、10:10、11:10、12:10、13:10、13:45\n"
        f"排程觸發：09:00～13:45 每 15 分鐘檢查陰陽，若有改變即時通知"
    )
    return {"sig": sig, "text": text}


def _send_line_push(token: str, target_id: str, text: str) -> None:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    targets = [t.strip() for t in target_id.split(",") if t.strip()]
    if len(targets) > 1:
        url = LINE_MULTICAST_URL
        payload = {"to": targets, "messages": [{"type": "text", "text": text}]}
    else:
        url = LINE_PUSH_URL
        payload = {"to": targets[0], "messages": [{"type": "text", "text": text}]}
    resp = httpx.post(url, headers=headers, json=payload, timeout=15.0)
    resp.raise_for_status()


def main() -> None:
    parser = argparse.ArgumentParser(description="LINE 陰陽觀測推播")
    parser.add_argument("--dry-run", action="store_true", help="僅印出訊息，不實際發送 LINE")
    parser.add_argument("--force", action="store_true", help="忽略時段與防重複限制，強制發送")
    args = parser.parse_args()

    now = datetime.now(TAIPEI_TZ)
    force = args.force or os.getenv("FORCE_SEND", "") == "1"
    if not force and not args.dry_run and not _is_in_notify_window(now):
        print(f"[SKIP] 非盤中推播時段 ({now.strftime('%Y-%m-%d %H:%M')})")
        return

    state_path = Path(os.getenv("LINE_STATE_FILE", ".line_notify_state.json"))
    prev = _load_state(state_path)
    prev_sig: Optional[str] = prev.get("last_sig")
    today_prefix = now.strftime("%Y-%m-%d")
    sent_slots = [s for s in (prev.get("sent_slots") or []) if s.startswith(today_prefix)]
    matched_slot = _match_fixed_slot(now)

    snapshot = asyncio.run(_fetch_board_snapshot())
    # 先組出 sig 判斷是否為狀態切換
    probe = _build_message(snapshot, "🔔", now)
    sig = probe["sig"]

    if prev_sig is None or sig != prev_sig:
        event_tag = "🔔【狀態切換】"
        should_send = True
    elif matched_slot and matched_slot not in sent_slots:
        event_tag = "📡【LIVE】"
        should_send = True
    elif force:
        event_tag = "📡【LIVE】"
        should_send = True
    else:
        should_send = False

    if not should_send and not args.dry_run:
        print(f"[SKIP] 狀態未變且非待發固定時段 ({now.strftime('%H:%M')})")
        return

    msg = _build_message(snapshot, event_tag if should_send else "📡【LIVE】", now)
    if args.dry_run:
        print("--- DRY RUN ---")
        print(msg["text"])
        return

    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    target_id = os.getenv("LINE_TARGET_ID", "").strip()
    if not token or not target_id:
        raise RuntimeError("請設定環境變數 LINE_CHANNEL_ACCESS_TOKEN 與 LINE_TARGET_ID")

    _send_line_push(token, target_id, msg["text"])
    if matched_slot and matched_slot not in sent_slots:
        sent_slots.append(matched_slot)
    _save_state(state_path, {"last_sig": sig, "sent_slots": sent_slots, "updated_at": now.isoformat()})
    print(f"[SENT] {event_tag} -> {target_id}")


if __name__ == "__main__":
    main()
