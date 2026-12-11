r"""
00685L MA20 順勢波段 SOP 引擎 (ma20_sop.py)
- 優先採用證交所 (TWSE) 官方每日收盤歷史 + 零延遲即時報價，確保日 MA20 與券商看盤 App 完全一致（yfinance 作為備援）
- 實作 4 句話冠軍 SOP（10 年回測 30 萬 -> 281 萬、最大回撤 26.3%）：
  1. 空手時：大盤收盤站上 MA20 × 1.015（突破買），或大盤 >= MA20 且 00685L 回測自身 MA20 附近沒破 -> 尾盤買一半（50%）
  2. 買完 1~2 天內：00685L 出現比第 1 筆更低價且大盤仍 >= MA20 × 0.985 -> 尾盤補滿另一半；未回測直接上漲則抱第 1 筆不追高
  3. 續抱不動：不預設停利點、不因黑K提前出場
  4. 唯一清倉：大盤收盤跌破 MA20 × 0.985 -> 尾盤全數賣出轉 100% 現金（不做 00632R）
"""

import json
import warnings
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

warnings.filterwarnings('ignore')

import httpx
import yfinance as yf

TAIPEI_TZ = ZoneInfo('Asia/Taipei')
POSITION_FILE = Path(__file__).resolve().parent / '.ma20_sop_position.json'
TWSE_MIS_URL = (
    'https://mis.twse.com.tw/stock/api/getStockInfo.jsp'
    '?ex_ch=tse_00685L.tw|tse_t00.tw&json=1&delay=0'
)
FEE_BUY = 0.001425 * 0.3
BUY_BUFFER = 1.015    # 突破買進緩衝 +1.5%
SELL_BUFFER = 0.985   # 跌破清倉緩衝 -1.5%
PULLBACK_TOL = 1.015  # 00685L 回測自身 MA20 容許帶 +1.5%


def default_sop_position() -> dict:
    return {
        'lots': 0,
        'avg_price': 0.0,
        'tranches': 0,
        'first_buy_price': 0.0,
        'first_buy_date': '',
        'updated_at': '',
    }


def load_sop_position() -> dict:
    if not POSITION_FILE.exists():
        return default_sop_position()
    try:
        data = json.loads(POSITION_FILE.read_text(encoding='utf-8'))
        base = default_sop_position()
        base.update({k: data[k] for k in base if k in data})
        base['lots'] = int(base.get('lots') or 0)
        base['avg_price'] = float(base.get('avg_price') or 0.0)
        base['tranches'] = int(base.get('tranches') or 0)
        base['first_buy_price'] = float(base.get('first_buy_price') or 0.0)
        if base['lots'] <= 0:
            return default_sop_position()
        if base['tranches'] <= 0:
            base['tranches'] = 1
        return base
    except Exception:
        return default_sop_position()


def save_sop_position(
    lots: int,
    avg_price: float,
    tranches: int = 1,
    first_buy_price: float = 0.0,
    first_buy_date: str = '',
) -> dict:
    if lots <= 0 or avg_price <= 0:
        pos = default_sop_position()
    else:
        now = datetime.now(TAIPEI_TZ)
        pos = {
            'lots': int(lots),
            'avg_price': round(float(avg_price), 2),
            'tranches': max(1, min(2, int(tranches or 1))),
            'first_buy_price': round(float(first_buy_price or avg_price), 2),
            'first_buy_date': first_buy_date or now.strftime('%Y-%m-%d'),
            'updated_at': now.strftime('%m/%d %H:%M'),
        }
    try:
        POSITION_FILE.write_text(json.dumps(pos, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception:
        pass
    return pos


def _roc_to_iso(roc_str: str) -> str:
    """民國年 115/12/11 -> 2026-12-11"""
    parts = str(roc_str).strip().split('/')
    if len(parts) != 3:
        return ''
    return f'{int(parts[0]) + 1911:04d}-{int(parts[1]):02d}-{int(parts[2]):02d}'


def _recent_month_keys(now: datetime) -> list:
    y, m = now.year, now.month
    keys = []
    for _ in range(3):
        keys.append(f'{y:04d}{m:02d}01')
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return list(reversed(keys))


def _fetch_twse_daily_closes(now: datetime):
    """抓證交所官方近 3 個月日收盤，回傳 (twii_list, etf685_list)，每筆為 (iso_date, close, low)"""
    headers = {'User-Agent': 'Mozilla/5.0'}
    twii_rows = {}
    e685_rows = {}
    for mkey in _recent_month_keys(now):
        try:
            r1 = httpx.get(
                f'https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={mkey}&response=json',
                headers=headers,
                timeout=6.0,
            )
            if r1.status_code == 200:
                for row in (r1.json().get('data') or []):
                    iso = _roc_to_iso(row[0])
                    if iso:
                        cl = float(str(row[4]).replace(',', ''))
                        lo = float(str(row[3]).replace(',', ''))
                        twii_rows[iso] = (cl, lo)
        except Exception:
            pass
        try:
            r2 = httpx.get(
                f'https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date={mkey}&stockNo=00685L&response=json',
                headers=headers,
                timeout=6.0,
            )
            if r2.status_code == 200:
                for row in (r2.json().get('data') or []):
                    iso = _roc_to_iso(row[0])
                    if iso:
                        cl = float(str(row[6]).replace(',', ''))
                        lo = float(str(row[5]).replace(',', ''))
                        e685_rows[iso] = (cl, lo)
        except Exception:
            pass

    twii_list = [(d, v[0], v[1]) for d, v in sorted(twii_rows.items())]
    e685_list = [(d, v[0], v[1]) for d, v in sorted(e685_rows.items())]
    return twii_list, e685_list


def _fetch_live_mis():
    out = {'TWII': None, '00685L': None, '00685L_low': None, 'time': ''}
    try:
        r = httpx.get(TWSE_MIS_URL, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6.0)
        items = {x.get('c'): x for x in (r.json().get('msgArray') or [])}
        for code, key in (('t00', 'TWII'), ('00685L', '00685L')):
            x = items.get(code, {})
            if code == '00685L':
                out['time'] = x.get('t', '')
                lv = (x.get('l') or '').strip()
                if lv and lv != '-':
                    try:
                        out['00685L_low'] = float(lv)
                    except ValueError:
                        pass
            for field in ('z', 'b', 'a', 'y'):
                val = (x.get(field) or '').split('_')[0].strip()
                if val and val != '-':
                    try:
                        out[key] = float(val)
                        break
                    except ValueError:
                        pass
    except Exception:
        pass
    return out


def _yf_fallback_closes(sym: str):
    df = yf.Ticker(sym).history(period='3mo', interval='1d', auto_adjust=False)
    if df is None or df.empty:
        return []
    df = df.dropna(subset=['Close', 'Low'])
    return [(ts.strftime('%Y-%m-%d'), float(r['Close']), float(r['Low'])) for ts, r in df.iterrows()]


def compute_ma20_sop(capital: float = 300_000.0) -> dict:
    now = datetime.now(TAIPEI_TZ)
    today_iso = now.strftime('%Y-%m-%d')
    live = _fetch_live_mis()

    twii_list, e685_list = _fetch_twse_daily_closes(now)
    data_source = 'TWSE 官方'
    if len(twii_list) < 20:
        twii_list = _yf_fallback_closes('^TWII')
        data_source = 'Yahoo 備援'
    if len(e685_list) < 20:
        e685_list = _yf_fallback_closes('00685L.TW')
        data_source = 'Yahoo 備援'

    # 盤中若今日尚未入官方日表，將即時價併入當日最新一根計算即時 MA20
    if now.weekday() < 5 and (now.hour * 60 + now.minute) >= 9 * 60:
        if live['TWII'] and (not twii_list or twii_list[-1][0] < today_iso):
            twii_list.append((today_iso, live['TWII'], live['TWII']))
        elif live['TWII'] and twii_list and twii_list[-1][0] == today_iso:
            twii_list[-1] = (today_iso, live['TWII'], min(twii_list[-1][2], live['TWII']))

        if live['00685L'] and (not e685_list or e685_list[-1][0] < today_iso):
            e685_list.append((today_iso, live['00685L'], live['00685L_low'] or live['00685L']))
        elif live['00685L'] and e685_list and e685_list[-1][0] == today_iso:
            e685_list[-1] = (today_iso, live['00685L'], live['00685L_low'] or min(e685_list[-1][2], live['00685L']))

    twii_px = live['TWII'] or (twii_list[-1][1] if twii_list else 0.0)
    p685 = live['00685L'] or (e685_list[-1][1] if e685_list else 0.0)
    low_685 = live['00685L_low'] or (e685_list[-1][2] if e685_list else p685)

    twii_ma20 = round(sum(x[1] for x in twii_list[-20:]) / 20.0, 2) if len(twii_list) >= 20 else 0.0
    ma20_685 = round(sum(x[1] for x in e685_list[-20:]) / 20.0, 2) if len(e685_list) >= 20 else 0.0

    buy_line = round(twii_ma20 * BUY_BUFFER, 2) if twii_ma20 > 0 else 0.0
    sell_line = round(twii_ma20 * SELL_BUFFER, 2) if twii_ma20 > 0 else 0.0

    dist_buy_pts = round(twii_px - buy_line, 0) if (twii_px and buy_line) else 0.0
    dist_buy_pct = round((twii_px / buy_line - 1.0) * 100.0, 2) if (twii_px and buy_line) else 0.0
    dist_sell_pts = round(twii_px - sell_line, 0) if (twii_px and sell_line) else 0.0
    dist_sell_pct = round((twii_px / sell_line - 1.0) * 100.0, 2) if (twii_px and sell_line) else 0.0

    half_lots = int((capital * 0.5) // (p685 * 1000 * (1.0 + FEE_BUY))) if p685 > 0 else 0
    full_lots = int(capital // (p685 * 1000 * (1.0 + FEE_BUY))) if p685 > 0 else 0

    hm = now.hour * 60 + now.minute
    is_tail_window = (now.weekday() < 5) and ((13 * 60) <= hm <= (13 * 60 + 30))

    breakout_buy = bool(twii_px and buy_line and twii_px >= buy_line)
    pullback_buy = bool(
        twii_px and twii_ma20 and p685 and ma20_685
        and twii_px >= twii_ma20
        and low_685 <= ma20_685 * PULLBACK_TOL
        and p685 >= ma20_685
    )
    breakdown_sell = bool(twii_px and sell_line and twii_px < sell_line)

    return {
        'now': now.strftime('%m/%d %H:%M:%S'),
        'today_iso': today_iso,
        'source': data_source,
        'capital': capital,
        'twii': round(twii_px, 2),
        'twii_ma20': twii_ma20,
        'buy_line': buy_line,
        'sell_line': sell_line,
        'dist_buy_pts': dist_buy_pts,
        'dist_buy_pct': dist_buy_pct,
        'dist_sell_pts': dist_sell_pts,
        'dist_sell_pct': dist_sell_pct,
        'p685': round(p685, 2),
        'low_685': round(low_685, 2),
        'ma20_685': ma20_685,
        'half_lots': half_lots,
        'full_lots': full_lots,
        'is_tail_window': is_tail_window,
        'breakout_buy': breakout_buy,
        'pullback_buy': pullback_buy,
        'breakdown_sell': breakdown_sell,
    }


def evaluate_ma20_sop_action(snap: dict, pos: dict) -> dict:
    """結合市場狀態與個人實際庫存，產出唯一明確的 4 句話 SOP 操作指令"""
    lots = int((pos or {}).get('lots') or 0)
    avg = float((pos or {}).get('avg_price') or 0.0)
    tranches = int((pos or {}).get('tranches') or 0)
    first_px = float((pos or {}).get('first_buy_price') or avg)
    first_date = str((pos or {}).get('first_buy_date') or '')

    p685 = float(snap.get('p685') or 0.0)
    buy_line = float(snap.get('buy_line') or 0.0)
    sell_line = float(snap.get('sell_line') or 0.0)
    half_lots = int(snap.get('half_lots') or 0)
    capital = float(snap.get('capital') or 300_000.0)

    pnl = round((p685 - avg) * lots * 1000) if (lots > 0 and avg > 0 and p685 > 0) else 0
    pnl_pct = round((p685 / avg - 1.0) * 100.0, 2) if (lots > 0 and avg > 0 and p685 > 0) else 0.0

    # 計算距第一筆買進過了幾天（僅用於 1~2 日內補第 2 筆條件）
    days_since = 99
    if first_date:
        try:
            d0 = datetime.strptime(first_date, '%Y-%m-%d').date()
            d1 = datetime.strptime(snap['today_iso'], '%Y-%m-%d').date()
            days_since = max(0, (d1 - d0).days)
        except Exception:
            pass

    if lots <= 0:
        if snap.get('breakout_buy'):
            return {
                'code': 'buy_1',
                'badge': '🔴 突破買進 (建第1筆 50%)',
                'tone': 'bull',
                'action': f'大盤已站上突破線 {buy_line:,.0f} → 尾盤買進 00685L 第 1 筆 {half_lots} 張（現價 {p685:.2f}）',
                'pnl': 0,
                'pnl_pct': 0.0,
                'suggest_add_lots': half_lots,
            }
        if snap.get('pullback_buy'):
            return {
                'code': 'buy_1',
                'badge': '🟠 回測買進 (建第1筆 50%)',
                'tone': 'warn',
                'action': f'00685L 回測日 MA20 ({snap["ma20_685"]:.2f}) 有守 → 尾盤買進第 1 筆 {half_lots} 張（現價 {p685:.2f}）',
                'pnl': 0,
                'pnl_pct': 0.0,
                'suggest_add_lots': half_lots,
            }
        return {
            'code': 'cash',
            'badge': '⚪ 防禦空手 (100%現金)',
            'tone': 'neutral',
            'action': (
                f'抱緊現金不動｜大盤距突破買進線 {buy_line:,.0f} 還差 '
                f'{snap["dist_buy_pts"]:+,.0f} 點 ({snap["dist_buy_pct"]:+.2f}%)'
            ),
            'pnl': 0,
            'pnl_pct': 0.0,
            'suggest_add_lots': 0,
        }

    # 已持倉狀態
    if snap.get('breakdown_sell'):
        return {
            'code': 'sell_all',
            'badge': '🟢 跌破清倉 (全出轉現金)',
            'tone': 'danger',
            'action': f'🚨 大盤跌破清倉線 {sell_line:,.0f} → 尾盤全部賣出 00685L {lots} 張轉 100% 現金！',
            'pnl': pnl,
            'pnl_pct': pnl_pct,
            'suggest_add_lots': 0,
        }

    if tranches == 1 and 1 <= days_since <= 4 and p685 > 0 and p685 < first_px:
        rem_cash = max(0.0, capital - lots * avg * 1000 * (1.0 + FEE_BUY))
        add_lots = int(rem_cash // (p685 * 1000 * (1.0 + FEE_BUY))) if p685 > 0 else half_lots
        add_lots = max(1, add_lots) if rem_cash >= p685 * 1000 else 0
        if add_lots > 0:
            return {
                'code': 'buy_2',
                'badge': '🟠 補滿第2筆 (低點加碼)',
                'tone': 'warn',
                'action': f'00685L 現價 {p685:.2f} 低於第 1 筆 {first_px:.2f} 且大盤守線 → 尾盤補滿 {add_lots} 張',
                'pnl': pnl,
                'pnl_pct': pnl_pct,
                'suggest_add_lots': add_lots,
            }

    return {
        'code': 'hold',
        'badge': '🔵 多頭續抱 (不動)',
        'tone': 'hold',
        'action': (
            f'續抱 00685L {lots} 張（不設停利）｜守大盤清倉線 {sell_line:,.0f}'
            f'（緩衝 {snap["dist_sell_pts"]:+,.0f} 點 / {snap["dist_sell_pct"]:+.2f}%）'
        ),
        'pnl': pnl,
        'pnl_pct': pnl_pct,
        'suggest_add_lots': 0,
    }
