r"""
短沖實戰系統（B 系統：完全獨立於太極陰陽）
核心邏輯（機構盤房短沖框架）：
1. 當日 VWAP（成交量加權均價）：多方須站上 00685L VWAP，空方須壓在 00685L VWAP 下且 00632R 站上 VWAP。
2. ORB 開盤區間突破（09:00 ~ 09:30 高低箱體）：09:30 前建箱不動手，箱內震盪 100% 空手。
3. 領先指標（2330 台積電 vs 2330 VWAP）：同步確認才出重倉，分歧僅輕倉。
4. 盈虧比 1:2 硬控（結構停損 + 目標停利價）＋ 週五 13:00 後降倉保護。
"""

import warnings
from datetime import datetime
from zoneinfo import ZoneInfo

warnings.filterwarnings('ignore')

import httpx
import yfinance as yf

TAIPEI_TZ = ZoneInfo('Asia/Taipei')
TWSE_URL = (
    'https://mis.twse.com.tw/stock/api/getStockInfo.jsp'
    '?ex_ch=tse_00685L.tw|tse_00632R.tw|tse_2330.tw|tse_t00.tw&json=1&delay=0'
)
FEE_BUY = 0.001425 * 0.3


def _fetch_live_quotes():
    out = {'00685L': None, '00632R': None, '2330': None, 'TWII': None, 'time': ''}
    try:
        r = httpx.get(TWSE_URL, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6.0)
        items = {x.get('c'): x for x in (r.json().get('msgArray') or [])}
        for code, key in (('00685L', '00685L'), ('00632R', '00632R'), ('2330', '2330'), ('t00', 'TWII')):
            x = items.get(code, {})
            if code == '00685L':
                out['time'] = x.get('t', '')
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


def _latest_session_bars(sym: str):
    """取得最近一個交易日的 15 分 K 列表（含開高低收量與台北時間）"""
    df = yf.Ticker(sym).history(period='5d', interval='15m', auto_adjust=False)
    if df is None or df.empty:
        return []
    df = df.dropna(subset=['Open', 'High', 'Low', 'Close'])
    if df.empty:
        return []
    dates = [ts.tz_convert(TAIPEI_TZ).date() if ts.tzinfo else ts.date() for ts in df.index]
    latest_date = max(dates)
    bars = []
    for ts, r in df.iterrows():
        dt = ts.tz_convert(TAIPEI_TZ) if ts.tzinfo else ts.replace(tzinfo=TAIPEI_TZ)
        if dt.date() != latest_date:
            continue
        bars.append({
            'dt': dt,
            'hm': dt.hour * 60 + dt.minute,
            'open': float(r['Open']),
            'high': float(r['High']),
            'low': float(r['Low']),
            'close': float(r['Close']),
            'vol': float(r.get('Volume', 0.0) or 0.0),
        })
    return bars


def _calc_vwap(bars):
    if not bars:
        return None
    total_pv = 0.0
    total_v = 0.0
    for b in bars:
        tp = (b['high'] + b['low'] + b['close']) / 3.0
        v = b['vol']
        if v > 0:
            total_pv += tp * v
            total_v += v
    if total_v > 0:
        return round(total_pv / total_v, 2)
    return round(sum((b['high'] + b['low'] + b['close']) / 3.0 for b in bars) / len(bars), 2)


def _calc_orb(bars):
    """計算開盤前 30 分鐘（09:00 ~ 09:30，即 09:00 與 09:15 兩根 15K）高低箱體"""
    orb_bars = [b for b in bars if (9 * 60) <= b['hm'] < (9 * 60 + 30)]
    if not orb_bars and len(bars) >= 2:
        orb_bars = bars[:2]
    if not orb_bars:
        return None, None
    return round(max(b['high'] for b in orb_bars), 2), round(min(b['low'] for b in orb_bars), 2)


def compute_strategy_b(capital: float = 300_000.0):
    now = datetime.now(TAIPEI_TZ)
    live = _fetch_live_quotes()

    bars_twii = _latest_session_bars('^TWII')
    bars_685 = _latest_session_bars('00685L.TW')
    bars_632 = _latest_session_bars('00632R.TW')
    bars_2330 = _latest_session_bars('2330.TW')

    twii = live['TWII'] or (bars_twii[-1]['close'] if bars_twii else 0.0)
    p685 = live['00685L'] or (bars_685[-1]['close'] if bars_685 else None)
    p632 = live['00632R'] or (bars_632[-1]['close'] if bars_632 else None)
    p2330 = live['2330'] or (bars_2330[-1]['close'] if bars_2330 else None)

    vwap_685 = _calc_vwap(bars_685)
    vwap_632 = _calc_vwap(bars_632)
    vwap_2330 = _calc_vwap(bars_2330)
    orb_hi, orb_lo = _calc_orb(bars_twii)

    hm = now.hour * 60 + now.minute
    is_market_open = (now.weekday() < 5) and ((9 * 60) <= hm <= (13 * 60 + 30))
    is_building_orb = is_market_open and (hm < 9 * 60 + 30)
    is_fri_close = is_market_open and (now.weekday() == 4) and (hm >= 13 * 60)

    # 2330 領先指標狀態
    if p2330 is not None and vwap_2330 is not None:
        tsm_bull = p2330 >= vwap_2330
        tsm_state = '強' if tsm_bull else '弱'
    else:
        tsm_bull = None
        tsm_state = '平'

    # B 系統判定：非盤中自動歸零空手；盤中依 ORB 突破 + VWAP + 2330 驗證
    tags = []
    tgt = 0
    orb_pos = '盤後歸零'

    if not is_market_open:
        tgt = 0
        orb_pos = '非盤中'
        tags.append('🌙 非盤中自動歸零')
    elif is_building_orb:
        tgt = 0
        orb_pos = '建箱中'
        tags.append('⏳ 09:00~09:30 建箱觀察')
    elif orb_hi is not None and orb_lo is not None and twii > 0:
        if twii > orb_hi:
            orb_pos = '突破箱頂'
            if p685 is not None and vwap_685 is not None and p685 >= vwap_685:
                tgt = 2 if tsm_bull is True else 1
                if tsm_bull is False:
                    tags.append('⚠️ 2330 偏弱降輕倉')
            else:
                tgt = 0
                tags.append('⚠️ 00685L 未站 VWAP')
        elif twii < orb_lo:
            orb_pos = '跌破箱底'
            if (
                p685 is not None
                and vwap_685 is not None
                and p685 < vwap_685
                and p632 is not None
                and vwap_632 is not None
                and p632 >= vwap_632
            ):
                tgt = -2 if tsm_bull is False else -1
                if tsm_bull is True:
                    tags.append('⚠️ 2330 偏強降輕倉')
            else:
                tgt = 0
                tags.append('⚠️ 00632R 未站 VWAP')
        else:
            orb_pos = '箱內震盪'
            tgt = 0

    if is_fri_close and abs(tgt) == 2:
        tgt = 1 if tgt > 0 else -1
        tags.append('📅 週五尾盤降倉')

    label_map = {
        2: '🔴 強多 (ORB+VWAP共振)',
        1: '🟠 輕多 (單邊試單)',
        0: '⚪ 觀望 (100%空手)',
        -1: '🔵 輕空 (單邊對沖)',
        -2: '🟢 強空 (ORB+VWAP共振)',
    }

    action_text = '非盤中空手等待開盤（下個交易日 09:30 後啟動）' if not is_market_open else '箱內整理／條件未齊，100% 空手'
    stop_price = None
    target_price = None
    lots_total = 0

    if tgt > 0 and p685 and p685 > 0:
        ratio = 0.8 if tgt == 2 else 0.35
        lots_total = int((capital * ratio) // (p685 * 1000 * (1.0 + FEE_BUY)))
        prev_lo = min(b['low'] for b in bars_685[-2:]) if len(bars_685) >= 2 else p685 * 0.99
        raw_stop = max(vwap_685 or prev_lo, prev_lo)
        stop_price = round(max(p685 * 0.988, min(p685 * 0.994, raw_stop)), 2)
        risk = max(p685 - stop_price, 0.04)
        target_price = round(p685 + risk * 2.0, 2)
        if tgt == 2:
            f1 = lots_total // 2
            f2 = lots_total - f1
            action_text = (
                f'00685L 現價 {p685:.2f} 先買 {f1} 張、回測 VWAP({vwap_685:.2f}) 補 {f2} 張'
                f'｜停損 {stop_price:.2f}｜目標 {target_price:.2f}'
            )
        else:
            action_text = (
                f'00685L {p685:.2f} 輕倉 {lots_total} 張（不加碼）'
                f'｜停損 {stop_price:.2f}｜目標 {target_price:.2f}'
            )
    elif tgt < 0 and p632 and p632 > 0:
        ratio = 0.7 if tgt == -2 else 0.35
        lots_total = int((capital * ratio) // (p632 * 1000 * (1.0 + FEE_BUY)))
        prev_lo = min(b['low'] for b in bars_632[-2:]) if len(bars_632) >= 2 else p632 * 0.994
        raw_stop = max(vwap_632 or prev_lo, prev_lo)
        stop_price = round(max(p632 * 0.990, min(p632 * 0.996, raw_stop)), 2)
        risk = max(p632 - stop_price, 0.05)
        target_price = round(p632 + risk * 2.0, 2)
        if tgt == -2:
            f1 = lots_total // 2
            f2 = lots_total - f1
            action_text = (
                f'00632R 現價 {p632:.2f} 先買 {f1} 張、回測 VWAP({vwap_632:.2f}) 補 {f2} 張'
                f'｜停損 {stop_price:.2f}｜目標 {target_price:.2f}'
            )
        else:
            action_text = (
                f'00632R {p632:.2f} 輕倉 {lots_total} 張（不加碼）'
                f'｜停損 {stop_price:.2f}｜目標 {target_price:.2f}'
            )

    return {
        'now': now.strftime('%m/%d %H:%M:%S'),
        'twii': twii,
        'p685': p685,
        'p632': p632,
        'p2330': p2330,
        'vwap_685': vwap_685,
        'vwap_632': vwap_632,
        'vwap_2330': vwap_2330,
        'orb_hi': orb_hi,
        'orb_lo': orb_lo,
        'orb_pos': orb_pos,
        'tsm_state': tsm_state,
        'tgt': tgt,
        'label': label_map[tgt],
        'action': action_text,
        'stop_price': stop_price,
        'target_price': target_price,
        'lots': lots_total,
        'tags': tags,
    }
