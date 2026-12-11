r"""
策略 E：15K + 日線濾網 雙向操盤訊號引擎 (00685L / 00632R)
- 引用 indicators.py 的太極陰陽狀態機
- 整合：
  1. 15K MA20 乖離濾網（乖離過大勿市價追，改掛回測限價並降半倉）
  2. 精準掛單價、分批拆單張數與 15K 結構停損價
  3. 時間濾網（09:00~09:30 開盤觀察期不盲追、週五 13:00 後尾盤不留重倉）
- 供 streamlit_app.py 的「15K 太極操盤」卡片直接呼叫（已移除桌面彈窗功能）
"""

import sys
import warnings
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

warnings.filterwarnings('ignore')

YINYANG_DIR = str(Path(__file__).resolve().parent)
if YINYANG_DIR not in sys.path:
    sys.path.insert(0, YINYANG_DIR)

import httpx
import yfinance as yf
from indicators import (
    DEFAULT_THRESHOLDS,
    _run_wave_state_machine,
    calculate_dynamic_threshold,
)

TAIPEI_TZ = ZoneInfo('Asia/Taipei')
TWSE_URL = (
    'https://mis.twse.com.tw/stock/api/getStockInfo.jsp'
    '?ex_ch=tse_00685L.tw|tse_00632R.tw|tse_t00.tw&json=1&delay=0'
)
FEE_BUY = 0.001425 * 0.3   # 3折手續費
BASE_TH_15M = 0.004        # 15K 轉折基準閾值 0.4%
BASE_TH_1D = DEFAULT_THRESHOLDS.get('1d', 0.030)
BIAS_LIMIT_PCT = 0.8       # 大盤與 15K MA20 乖離警戒閾值 (%)


def df_to_candles(df):
    out = []
    if df is None or df.empty:
        return out
    for ts, r in df.dropna(subset=['Open', 'High', 'Low', 'Close']).iterrows():
        out.append({
            'timestamp': int(ts.timestamp()),
            'open': float(r['Open']),
            'high': float(r['High']),
            'low': float(r['Low']),
            'close': float(r['Close']),
        })
    return out


def fetch_twse_live():
    """抓取 TWSE 零延遲即時報價"""
    out = {'00685L': None, '00632R': None, 'TWII': None, 'time': ''}
    try:
        r = httpx.get(TWSE_URL, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6.0)
        items = {x.get('c'): x for x in (r.json().get('msgArray') or [])}
        for code, key in (('00685L', '00685L'), ('00632R', '00632R'), ('t00', 'TWII')):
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


def eval_phase(candles, base_th, drop_uncompleted_fn=None):
    """計算已收線 K 棒的陰陽態 (在陽/陽動/在陰/陰動/盤整) 與 MA20"""
    if not candles:
        return '盤整', None, None
    confirmed = candles
    if drop_uncompleted_fn and drop_uncompleted_fn(candles[-1]):
        confirmed = candles[:-1]
    if len(confirmed) < 5:
        return '盤整', None, None

    th = calculate_dynamic_threshold(confirmed, base_th)
    _, wave, _ = _run_wave_state_machine(confirmed, threshold=th)
    last_c = confirmed[-1]

    if wave == 1:
        phase = '陽動' if last_c['close'] < last_c['open'] else '在陽'
    elif wave == -1:
        phase = '陰動' if last_c['close'] > last_c['open'] else '在陰'
    else:
        phase = '盤整'

    ma20 = round(sum(x['close'] for x in confirmed[-20:]) / 20.0, 2) if len(confirmed) >= 20 else None
    return phase, ma20, last_c['close']


def _calc_etf_stop_price(sym: str, cur_price: float, is_15m_forming_fn, is_2x: bool) -> float:
    """依最近 4 根已收線 15K 低點計算結構停損價，並夾限於合理短沖風控區間"""
    fallback_pct = 0.010 if is_2x else 0.006
    min_pct = 0.006 if is_2x else 0.004
    max_pct = 0.015 if is_2x else 0.010
    default_stop = round(cur_price * (1.0 - fallback_pct), 2)

    try:
        df = yf.Ticker(sym).history(period='5d', interval='15m', auto_adjust=False)
        candles = df_to_candles(df)
        if candles and is_15m_forming_fn(candles[-1]):
            candles = candles[:-1]
        if len(candles) >= 2:
            recent_low = min(c['low'] for c in candles[-4:])
            lo_bound = cur_price * (1.0 - max_pct)
            hi_bound = cur_price * (1.0 - min_pct)
            clamped = max(lo_bound, min(hi_bound, recent_low))
            return round(clamped, 2)
    except Exception:
        pass
    return default_stop


def compute_signal(capital: float = 300_000.0):
    now = datetime.now(TAIPEI_TZ)
    live = fetch_twse_live()

    tw_15m = df_to_candles(yf.Ticker('^TWII').history(period='1mo', interval='15m', auto_adjust=False))
    tw_1d = df_to_candles(yf.Ticker('^TWII').history(period='1y', interval='1d', auto_adjust=False))

    def is_15m_forming(c):
        return int(now.timestamp()) < (c['timestamp'] + 15 * 60)

    def is_1d_forming(c):
        cdt = datetime.fromtimestamp(c['timestamp'], TAIPEI_TZ)
        if cdt.date() < now.date():
            return False
        return (now.hour * 60 + now.minute) < (13 * 60 + 35)

    p15, ma20_15, c15 = eval_phase(tw_15m, BASE_TH_15M, is_15m_forming)
    p1d, _, _ = eval_phase(tw_1d, BASE_TH_1D, is_1d_forming)

    twii_price = live['TWII'] or c15 or 0.0
    p685 = live['00685L']
    p632 = live['00632R']

    if p685 is None:
        h = yf.Ticker('00685L.TW').history(period='5d', interval='15m', auto_adjust=False)
        if h is not None and not h.empty:
            p685 = round(float(h['Close'].iloc[-1]), 2)
    if p632 is None:
        h = yf.Ticker('00632R.TW').history(period='5d', interval='15m', auto_adjust=False)
        if h is not None and not h.empty:
            p632 = round(float(h['Close'].iloc[-1]), 2)

    # 策略 E：15K + 日線濾網 基礎目標部位 (-2, -1, 0, +1, +2)
    if p1d == '在陽' and p15 == '在陽':
        raw_tgt = 2 if (ma20_15 is None or twii_price >= ma20_15) else 1
    elif p1d == '陰動' and p15 == '在陽':
        raw_tgt = 1
    elif p1d == '在陰' and p15 == '在陰':
        raw_tgt = -2 if (ma20_15 is None or twii_price <= ma20_15) else -1
    elif p1d == '陽動' and p15 == '在陰':
        raw_tgt = -1
    else:
        raw_tgt = 0

    # 1. 15K MA20 乖離率濾網
    bias_pct = None
    if ma20_15 and ma20_15 > 0 and twii_price > 0:
        bias_pct = round((twii_price - ma20_15) / ma20_15 * 100.0, 2)
    overextended = (
        bias_pct is not None
        and ((raw_tgt > 0 and bias_pct > BIAS_LIMIT_PCT) or (raw_tgt < 0 and bias_pct < -BIAS_LIMIT_PCT))
    )

    # 2. 時間濾網：開盤前 30 分鐘不盲追、週五 13:00 後尾盤不留重倉
    hm = now.hour * 60 + now.minute
    is_open_30m = (now.weekday() < 5) and (9 * 60 <= hm < 9 * 60 + 30)
    is_fri_close = (now.weekday() == 4) and (hm >= 13 * 60)

    filter_tags = []
    eff_tgt = raw_tgt
    if raw_tgt != 0:
        if is_open_30m:
            filter_tags.append('⏳ 開盤30分觀察（不盲追）')
            if abs(eff_tgt) == 2:
                eff_tgt = 1 if eff_tgt > 0 else -1
        if is_fri_close:
            filter_tags.append('📅 週五尾盤（不留重倉）')
            if abs(eff_tgt) == 2:
                eff_tgt = 1 if eff_tgt > 0 else -1
        if overextended:
            filter_tags.append(f'⚠️ 乖離過大({bias_pct:+.2f}%)勿市價追')
            if abs(eff_tgt) == 2:
                eff_tgt = 1 if eff_tgt > 0 else -1

    label_map = {
        2: '🔴 雙陽 (滿倉分批)',
        1: '🟠 轉陽 (輕倉試單)',
        0: '⚪ 觀望 (100%空手)',
        -1: '🔵 轉陰 (輕倉對沖)',
        -2: '🟢 雙陰 (滿倉分批)',
    }

    # 3. 精準掛單價、張數拆單與結構停損價
    action_text = '空手現金不動'
    stop_price = None
    limit_price = None
    lots_total = 0

    if eff_tgt != 0:
        is_long = eff_tgt > 0
        etf_code = '00685L' if is_long else '00632R'
        etf_sym = '00685L.TW' if is_long else '00632R.TW'
        cur_px = p685 if is_long else p632

        if cur_px and cur_px > 0:
            ratio = 1.0 if abs(eff_tgt) == 2 else 0.5
            lots_total = int((capital * ratio) // (cur_px * 1000 * (1.0 + FEE_BUY)))
            stop_price = _calc_etf_stop_price(etf_sym, cur_px, is_15m_forming, is_2x=is_long)

            if overextended and bias_pct is not None:
                # 乖離過大時換算回測一半乖離的限價單
                pull_factor = min(abs(bias_pct), 2.5) * (0.005 if is_long else 0.003)
                limit_price = round(cur_px * (1.0 - pull_factor), 2)
                action_text = (
                    f'{etf_code} 改掛限價 {limit_price:.2f} 接 {lots_total} 張（勿追現價 {cur_px:.2f}）'
                    f'｜停損守 {stop_price:.2f}'
                )
            elif abs(eff_tgt) == 2:
                first_lots = lots_total // 2
                add_lots = lots_total - first_lots
                action_text = (
                    f'{etf_code} 現價 {cur_px:.2f} 先建 {first_lots} 張、回測補 {add_lots} 張（共 {lots_total} 張）'
                    f'｜停損守 {stop_price:.2f}'
                )
            else:
                suffix = '（尾盤降倉／不加碼）' if is_fri_close else '（輕倉試單／不加碼）'
                action_text = (
                    f'{etf_code} {cur_px:.2f} 買進/持有 {lots_total} 張 {suffix}'
                    f'｜停損守 {stop_price:.2f}'
                )

    return {
        'now': now.strftime('%m/%d %H:%M:%S'),
        'twii': twii_price,
        'p685': p685,
        'p632': p632,
        'p1d': p1d,
        'p15': p15,
        'ma20_15': ma20_15,
        'bias_pct': bias_pct,
        'tgt': eff_tgt,
        'raw_tgt': raw_tgt,
        'label': label_map[eff_tgt],
        'action': action_text,
        'stop_price': stop_price,
        'limit_price': limit_price,
        'lots': lots_total,
        'filter_tags': filter_tags,
    }
