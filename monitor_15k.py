r"""
策略 E：15K + 日線濾網 雙向自動盯盤腳本 (00685L / 00632R)
- 引用 C:\程式\AAA\陰陽觀測\indicators.py 的太極陰陽狀態機
- 每根 15K 收線後 1 分鐘自動掃盤（09:16 ~ 13:31）
- 訊號切換時自動播放 Alarm01.wav + 最上層彈窗提示買賣標的與張數
"""

import argparse
import math
import subprocess
import sys
import time
import warnings
from datetime import datetime, timedelta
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
FEE_BUY = 0.001425 * 0.3  # 3折手續費
BASE_TH_15M = 0.004       # 15K 轉折基準閾值 0.4%
BASE_TH_1D = DEFAULT_THRESHOLDS.get('1d', 0.030)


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
    except Exception as e:
        print(f'[WARN] TWSE 即時報價失敗，改用 yfinance 收盤價: {e}')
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


def compute_signal(capital: float):
    now = datetime.now(TAIPEI_TZ)
    live = fetch_twse_live()

    tw_15m = df_to_candles(yf.Ticker('^TWII').history(period='1mo', interval='15m', auto_adjust=False))
    tw_1d = df_to_candles(yf.Ticker('^TWII').history(period='1y', interval='1d', auto_adjust=False))

    # 15K：排除尚未滿 15 分鐘收線的最後一根
    def is_15m_forming(c):
        return int(now.timestamp()) < (c['timestamp'] + 15 * 60)

    # 日K：盤中排除當日未收線的日K（13:35 後才算收線完成）
    def is_1d_forming(c):
        cdt = datetime.fromtimestamp(c['timestamp'], TAIPEI_TZ)
        if cdt.date() < now.date():
            return False
        return (now.hour * 60 + now.minute) < (13 * 60 + 35)

    p15, ma20_15, c15 = eval_phase(tw_15m, BASE_TH_15M, is_15m_forming)
    p1d, ma20_1d, _ = eval_phase(tw_1d, BASE_TH_1D, is_1d_forming)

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

    # 策略 E：15K + 日線濾網 雙向目標部位 (-2, -1, 0, +1, +2)
    if p1d == '在陽' and p15 == '在陽':
        tgt = 2 if (ma20_15 is None or twii_price >= ma20_15) else 1
    elif p1d == '陰動' and p15 == '在陽':
        tgt = 1
    elif p1d == '在陰' and p15 == '在陰':
        tgt = -2 if (ma20_15 is None or twii_price <= ma20_15) else -1
    elif p1d == '陽動' and p15 == '在陰':
        tgt = -1
    else:
        tgt = 0

    label_map = {
        2: '🔴 雙陽 (滿倉做多)',
        1: '🟠 轉陽 (半倉做多)',
        0: '⚪ 觀望 (100%空手)',
        -1: '🔵 轉陰 (半倉做空)',
        -2: '🟢 雙陰 (滿倉做空)',
    }

    action_text = '空手現金不動'
    if tgt > 0 and p685 and p685 > 0:
        ratio = 1.0 if tgt == 2 else 0.5
        lots = int((capital * ratio) // (p685 * 1000 * (1.0 + FEE_BUY)))
        action_text = f'持有/買進 00685L {lots} 張 (現價 {p685:.2f})'
    elif tgt < 0 and p632 and p632 > 0:
        ratio = 1.0 if tgt == -2 else 0.5
        lots = int((capital * ratio) // (p632 * 1000 * (1.0 + FEE_BUY)))
        action_text = f'持有/買進 00632R {lots} 張 (現價 {p632:.2f})'

    return {
        'now': now.strftime('%m/%d %H:%M:%S'),
        'twii': twii_price,
        'p685': p685,
        'p632': p632,
        'p1d': p1d,
        'p15': p15,
        'ma20_15': ma20_15,
        'tgt': tgt,
        'label': label_map[tgt],
        'action': action_text,
    }


def notify_windows(title: str, body: str) -> None:
    safe_title = title.replace("'", "''")
    safe_body = body.replace("'", "''")
    ps = f"""
Add-Type -AssemblyName System.Media
$wav = 'C:\\Windows\\Media\\Alarm01.wav'
if (Test-Path $wav) {{
    $sp = New-Object System.Media.SoundPlayer $wav
    $sp.PlaySync()
    $sp.Play()
}} else {{
    [System.Media.SystemSounds]::Exclamation.Play()
}}
$ws = New-Object -ComObject WScript.Shell
$null = $ws.Popup('{safe_body}', 15, '{safe_title}', 4096 + 48)
"""
    subprocess.Popen(
        ['powershell', '-NoProfile', '-WindowStyle', 'Hidden', '-Command', ps],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def print_snapshot(s: dict, switched: bool = False) -> None:
    tag = '🔔 [訊號切換]' if switched else '📡 [15K 掃盤]'
    print('=' * 68)
    print(f"{tag} {s['now']} | 大盤: {s['twii']:,.2f} (15K MA20: {s['ma20_15']})")
    print(f"  狀態: 日[{s['p1d']}] + 15K[{s['p15']}]  ==>  {s['label']}")
    print(f"  報價: 00685L={s['p685']}  |  00632R={s['p632']}")
    print(f"  指令: {s['action']}")
    print('=' * 68, flush=True)


def next_15k_check_time(now: datetime) -> datetime:
    """計算下一個交易時段 15K 收線後 1 分鐘（09:16 ~ 13:31，週一至週五）"""
    cand = now.replace(second=5, microsecond=0)
    # 往前推進到下一個 :01, :16, :31, :46
    for _ in range(60 * 24 * 7):
        cand += timedelta(minutes=1)
        if cand.weekday() >= 5:
            continue
        hm = cand.hour * 60 + cand.minute
        if (9 * 60 + 16) <= hm <= (13 * 60 + 31) and cand.minute in (1, 16, 31, 46):
            return cand
    return now + timedelta(minutes=15)


def main():
    parser = argparse.ArgumentParser(description='策略 E：15K + 日線 雙向自動監控')
    parser.add_argument('--capital', type=float, default=300_000.0, help='操作總資金（預設 300000）')
    parser.add_argument('--once', action='store_true', help='僅執行一次後結束')
    parser.add_argument('--test-alert', action='store_true', help='啟動時強制測試響鈴與彈窗')
    args = parser.parse_args()

    print(f'啟動 策略E (15K + 日線雙向) 監控｜總資金: {args.capital:,.0f} 元')
    snap = compute_signal(args.capital)
    print_snapshot(snap, switched=args.test_alert)

    if args.test_alert:
        notify_windows('策略E 15K監控已啟動', f"{snap['label']}\n{snap['action']}")

    if args.once:
        return

    last_tgt = snap['tgt']
    while True:
        now = datetime.now(TAIPEI_TZ)
        nxt = next_15k_check_time(now)
        wait_sec = max(1.0, (nxt - now).total_seconds())
        print(f"⏳ 等待下次 15K 收線掃盤：{nxt.strftime('%m/%d %H:%M:%S')} (約 {math.ceil(wait_sec / 60)} 分鐘後)...", flush=True)
        time.sleep(wait_sec)

        try:
            snap = compute_signal(args.capital)
            switched = (snap['tgt'] != last_tgt)
            print_snapshot(snap, switched=switched)
            if switched:
                notify_windows(
                    '策略E 15K 訊號切換！',
                    f"{snap['label']}\n{snap['action']}\n大盤: {snap['twii']:,.0f} (日:{snap['p1d']} / 15K:{snap['p15']})",
                )
                last_tgt = snap['tgt']
        except Exception as e:
            print(f'[ERROR] 掃盤失敗: {e}', flush=True)


if __name__ == '__main__':
    main()
