import os, json, time, datetime
import yfinance as yf
import pandas as pd
import requests

TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
MAX_TRADES_PER_DAY = 2
MAX_DAILY_LOSS = 2

PAIRS = {
    "EUR/USD": "EURUSD=X",
    "GBP/USD": "GBPUSD=X",
    "USD/CHF": "USDCHF=X",
    "AUD/USD": "AUDUSD=X",
    "USD/JPY": "USDJPY=X",
    "EUR/GBP": "EURGBP=X",
    "GBP/JPY": "GBPJPY=X",
    "USD/CAD": "USDCAD=X",
    "EUR/JPY": "EURJPY=X",
    "XAU/USD": "GC=F",
    "USOIL": "CL=F",
}
STATE_FILE = "last_signal.json"

def send(msg):
    if not TOKEN or not CHAT_ID:
        print(msg); return
    try:
        requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": msg}, timeout=15)
    except Exception as e: print(e)

def load_state():
    try:
        with open(STATE_FILE) as f: return json.load(f)
    except: return {"trades_today": 0, "day": "", "losses": 0, "last": {}, "open_trades": {}}

def save_state(s):
    with open(STATE_FILE, "w") as f: json.dump(s, f)

def get_rsi(closes, period=14):
    delta = closes.diff()
    gain = delta.where(delta > 0, 0).ewm(alpha=1/period, adjust=False).mean()
    loss = (-delta.where(delta < 0, 0)).ewm(alpha=1/period, adjust=False).mean()
    rs = gain / loss.replace(0, 1e-9)
    return 100 - (100 / (1 + rs))

def get_stoch(highs, lows, closes, period=14):
    lowest = lows.rolling(period).min()
    highest = highs.rolling(period).max()
    denom = (highest - lowest).replace(0, 1e-9)
    return 100 * (closes - lowest) / denom

def get_topdown(ticker):
    daily_dir, area_vote, sweep_vote = 0, 0, 0
    try:
        # FIXED v6.5: 60d so EMA50 works
        d = yf.download(ticker, period="60d", interval="1d", progress=False, auto_adjust=True)
        if d is not None and len(d) >= 25:
            if hasattr(d.columns, "nlevels") and d.columns.nlevels > 1: d.columns = d.columns.get_level_values(0)
            dc = d["Close"]
            e20 = float(dc.ewm(span=20, adjust=False).mean().iloc[-1])
            e50 = float(dc.ewm(span=50, adjust=False).mean().iloc[-1])
            price_d = float(dc.iloc[-1])
            if price_d > e20 and e20 > e50: daily_dir = 1
            elif price_d < e20 and e20 < e50: daily_dir = -1
    except: pass
    try:
        h = yf.download(ticker, period="5d", interval="1h", progress=False, auto_adjust=True)
        if h is not None and len(h) >= 48:
            if hasattr(h.columns, "nlevels") and h.columns.nlevels > 1: h.columns = h.columns.get_level_values(0)
            hc, hh, hl = h["Close"], h["High"], h["Low"]
            price_h = float(hc.iloc[-1])
            swing_high = float(hh.iloc[-48:-4].max())
            swing_low = float(hl.iloc[-48:-4].min())
            rng = swing_high - swing_low
            if rng > 0:
                if abs(price_h - swing_low) < 0.15 * rng: area_vote = 1
                elif abs(price_h - swing_high) < 0.15 * rng: area_vote = -1
            prev_low = float(hl.iloc[-5:-1].min())
            prev_high = float(hh.iloc[-5:-1].max())
            last = h.iloc[-1]
            last_close = float(last["Close"]); last_low = float(last["Low"]); last_high = float(last["High"])
            if last_low < prev_low and last_close > prev_low: sweep_vote = 1
            elif last_high > prev_high and last_close < prev_high: sweep_vote = -1
    except: pass
    return daily_dir, area_vote, sweep_vote

def check_open_trades(state):
    if not state.get("open_trades"): return state
    to_remove = []
    for pair, trade in list(state["open_trades"].items()):
        try:
            ticker = PAIRS.get(pair)
            if not ticker: to_remove.append(pair); continue
            df = yf.download(ticker, period="2d", interval="15m", progress=False, auto_adjust=True)
            if df is None or len(df) == 0: continue
            if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1: df.columns = df.columns.get_level_values(0)
            # FIXED v6.5: Real datetime comparison, not string
            entry_time = trade.get("time", "")
            if entry_time:
                try:
                    entry_dt = pd.to_datetime(entry_time, utc=True)
                    # Make df index timezone-aware for comparison
                    if df.index.tz is None:
                        df.index = df.index.tz_localize("UTC")
                    df = df[df.index >= entry_dt]
                except: pass
            if len(df) == 0: continue
            sl, tp = trade["sl"], trade["tp"]
            result = None
            for _, row in df.iterrows():
                lo, hi = float(row["Low"]), float(row["High"])
                if trade["signal"] == "BUY":
                    if lo <= sl: result = "LOSS"; break
                    if hi >= tp: result = "WIN"; break
                else:
                    if hi >= sl: result = "LOSS"; break
                    if lo <= tp: result = "WIN"; break
            if result:
                to_remove.append(pair)
                kampala = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)).strftime("%I:%M %p")
                if result == "LOSS":
                    state["losses"] = state.get("losses", 0) + 1
                    send(f"📉 AUTO RESULT | {kampala} Kampala\n{pair} {trade['signal']} hit SL - LOSS\nLosses today: {state['losses']}/2")
                else:
                    send(f"📈 AUTO RESULT | {kampala} Kampala\n{pair} {trade['signal']} hit TP - WIN ✅")
        except: continue
    for p in to_remove:
        state["open_trades"].pop(p, None)
    return state

def analyze(name, ticker, state, gold_price=None):
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if 12 <= now_utc.hour < 14 and now_utc.minute < 30: return None
    if state.get("trades_today", 0) >= MAX_TRADES_PER_DAY: return None
    if state.get("losses", 0) >= MAX_DAILY_LOSS: return None
    if name in state.get("open_trades", {}): return None
    try:
        df = yf.download(ticker, period="2d", interval="15m", progress=False, auto_adjust=True)
        if df is None or len(df) < 250: return None
        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        closes, opens, highs, lows, vols = df["Close"], df["Open"], df["High"], df["Low"], df["Volume"]
        price = float(closes.iloc[-1])
        if pd.isna(price): return None
        e20 = float(closes.ewm(span=20, adjust=False).mean().iloc[-1])
        e50 = float(closes.ewm(span=50, adjust=False).mean().iloc[-1])
        e200 = float(closes.ewm(span=200, adjust=False).mean().iloc[-1])
        rsi = float(get_rsi(closes).iloc[-1])
        ema12 = closes.ewm(span=12, adjust=False).mean()
        ema26 = closes.ewm(span=26, adjust=False).mean()
        macd = float((ema12 - ema26).iloc[-1])
        macd_sig = float((ema12 - ema26).ewm(span=9, adjust=False).mean().iloc[-1])
        tr = pd.concat([highs-lows, (highs-closes.shift()).abs(), (lows-closes.shift()).abs()], axis=1).max(axis=1)
        atr = float(tr.ewm(alpha=1/14, adjust=False).mean().iloc[-1])
        atr_avg = float(tr.ewm(alpha=1/14, adjust=False).mean().iloc[-20:].mean())
        if atr == 0 or pd.isna(atr) or pd.isna(atr_avg): return None
        mid = float(closes.rolling(20).mean().iloc[-1])
        roc = float((closes.iloc[-1] / closes.iloc[-11] - 1) * 100)
        daily = yf.download(ticker, period="5d", interval="1d", progress=False, auto_adjust=True)
        if daily is None or len(daily) < 2: return None
        if hasattr(daily.columns, "nlevels") and daily.columns.nlevels > 1:
            daily.columns = daily.columns.get_level_values(0)
        prev_high, prev_low = float(daily["High"].iloc[-2]), float(daily["Low"].iloc[-2])
        try:
            dxy = yf.download("DX-Y.NYB", period="2d", interval="15m", progress=False, auto_adjust=True)
            if hasattr(dxy.columns, "nlevels") and dxy.columns.nlevels > 1:
                dxy.columns = dxy.columns.get_level_values(0)
            dxy_down = float(dxy["Close"].iloc[-1]) < float(dxy["Close"].iloc[-5])
        except: dxy_down = None

        votes = []; reasons = []
        if e20 > e50 > e200: votes.append(1); reasons.append("Trend UP")
        elif e20 < e50 < e200: votes.append(-1); reasons.append("Trend DOWN")
        else: votes.append(0)
        if 45 < rsi < 55 and price > e200: votes.append(1); reasons.append("RSI Pullback UP")
        elif 45 < rsi < 55 and price < e200: votes.append(-1); reasons.append("RSI Pullback DOWN")
        else: votes.append(0)
        votes.append(1 if macd > macd_sig else -1 if macd < macd_sig else 0)
        if atr > 2 * atr_avg: votes.append(0)
        else: votes.append(1 if price > e20 else -1)
        if abs(price - prev_low) < 1.0*atr: votes.append(1); reasons.append("Near Overnight Low")
        elif abs(price - prev_high) < 1.0*atr: votes.append(-1); reasons.append("Near Overnight High")
        else: votes.append(0)
        if closes.iloc[-1] > opens.iloc[-1] and closes.iloc[-2] > opens.iloc[-2]: votes.append(1)
        elif closes.iloc[-1] < opens.iloc[-1] and closes.iloc[-2] < opens.iloc[-2]: votes.append(-1)
        else: votes.append(0)
        if abs(price - prev_low) < 0.5*atr: votes.append(1)
        elif abs(price - prev_high) < 0.5*atr: votes.append(-1)
        else: votes.append(0)
        if name in ["USOIL", "XAU/USD"]: votes.append(0)
        elif dxy_down is not None:
            is_usd_base = name in ["USD/CHF", "USD/JPY", "USD/CAD"]
            votes.append((-1 if dxy_down else 1) if is_usd_base else (1 if dxy_down else -1))
        else: votes.append(0)
        votes.append(1 if roc > 0 else -1 if roc < 0 else 0)
        try:
            vol_avg = float(vols.iloc[-20:].mean())
            last_vol = float(vols.iloc[-1])
            if pd.isna(vol_avg) or pd.isna(last_vol) or vol_avg == 0: votes.append(0)
            else: votes.append((1 if price > e20 else -1) if last_vol > vol_avg else 0)
        except: votes.append(0)
        bull = closes.iloc[-1] > opens.iloc[-1] and closes.iloc[-2] < opens.iloc[-2] and closes.iloc[-1] > opens.iloc[-2]
        bear = closes.iloc[-1] < opens.iloc[-1] and closes.iloc[-2] > opens.iloc[-2] and closes.iloc[-1] < opens.iloc[-2]
        votes.append(1 if bull else -1 if bear else 0)
        votes.append(1 if price > mid else -1 if price < mid else 0)
        try:
            stoch = float(get_stoch(highs, lows, closes).iloc[-1])
            if pd.isna(stoch): votes.append(0)
            elif stoch < 20: votes.append(1); reasons.append("Stoch Oversold")
            elif stoch > 80: votes.append(-1); reasons.append("Stoch Overbought")
            else: votes.append(0)
        except: votes.append(0)
        try:
            swing_high = float(highs.iloc[-50:].max())
            swing_low = float(lows.iloc[-50:].min())
            fib618 = swing_high - 0.618 * (swing_high - swing_low)
            if abs(price - fib618) < 0.5*atr:
                votes.append(1 if price > fib618 else -1); reasons.append("At Fib 61.8%")
            else: votes.append(0)
        except: votes.append(0)
        try:
            if gold_price is not None and name not in ["XAU/USD", "USOIL"]:
                gold_up = gold_price[0] > gold_price[1]
                is_usd_base2 = name in ["USD/CHF", "USD/JPY", "USD/CAD"]
                votes.append((-1 if gold_up else 1) if is_usd_base2 else (1 if gold_up else -1))
            else: votes.append(0)
        except: votes.append(0)
        try:
            last = df.iloc[-1]
            body = abs(float(last["Close"]) - float(last["Open"]))
            upper_wick = float(last["High"]) - max(float(last["Close"]), float(last["Open"]))
            lower_wick = min(float(last["Close"]), float(last["Open"])) - float(last["Low"])
            if lower_wick > 2*body and lower_wick > 0.5*atr: votes.append(1); reasons.append("Wick Rejection UP")
            elif upper_wick > 2*body and upper_wick > 0.5*atr: votes.append(-1); reasons.append("Wick Rejection DOWN")
            else: votes.append(0)
        except: votes.append(0)
        try:
            kampala_hour = (now_utc + datetime.timedelta(hours=3)).hour
            if 15 <= kampala_hour < 19:
                votes.append(1 if price > e20 else -1); reasons.append("London/NY Overlap")
            else: votes.append(0)
        except: votes.append(0)

        daily_dir, area_vote, sweep_vote = get_topdown(ticker)
        if daily_dir == 1: votes.extend([1, 1]); reasons.append("Daily UP")
        elif daily_dir == -1: votes.extend([-1, -1]); reasons.append("Daily DOWN")
        else: votes.extend([0, 0])
        votes.append(area_vote)
        if area_vote == 1: reasons.append("At 4H Support Area")
        elif area_vote == -1: reasons.append("At 4H Resistance Area")
        votes.append(sweep_vote)
        if sweep_vote == 1: reasons.append("1H Sweep UP")
        elif sweep_vote == -1: reasons.append("1H Sweep DOWN")

        buy_votes = votes.count(1); sell_votes = votes.count(-1)
        needed = 12 if name in ["USOIL", "XAU/USD"] else 10
        if buy_votes >= needed: signal = "BUY"
        elif sell_votes >= needed: signal = "SELL"
        else: return None
        if daily_dir == 1 and signal == "SELL": return None
        if daily_dir == -1 and signal == "BUY": return None
        sl_d, tp_d = 1.5*atr, 3.0*atr
        if signal == "BUY": sl, tp = price - sl_d, price + tp_d
        else: sl, tp = price + sl_d, price - tp_d
        if name in ["USOIL", "XAU/USD"]: dec = 2
        elif "JPY" in name: dec = 3
        else: dec = 5
        return {"pair": name, "signal": signal, "price": round(price, dec),
                "sl": round(sl, dec), "tp": round(tp, dec), "rsi": round(rsi,1),
                "buy": buy_votes, "sell": sell_votes, "reason": ", ".join(reasons[:4])}
    except Exception as e:
        print(f"Error {name}: {e}"); return None

def main():
    state = load_state()
    kampala_now_dt = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)
    today = kampala_now_dt.strftime("%Y-%m-%d")
    if state.get("day") != today:
        open_trades = state.get("open_trades", {})
        state = {"trades_today": 0, "day": today, "losses": 0, "last": {}, "open_trades": open_trades}
    state = check_open_trades(state)
    if state.get("losses", 0) >= MAX_DAILY_LOSS:
        save_state(state); print("Stopped - 2 losses today"); return
    if state.get("trades_today", 0) >= MAX_TRADES_PER_DAY:
        save_state(state); print("Stopped - 2 trades today"); return
    gold_price = None
    try:
        g = yf.download("GC=F", period="1d", interval="15m", progress=False, auto_adjust=True)
        if hasattr(g.columns, "nlevels") and g.columns.nlevels > 1: g.columns = g.columns.get_level_values(0)
        gold_price = (float(g["Close"].iloc[-1]), float(g["Close"].iloc[-5]))
    except: pass
    kampala_now = kampala_now_dt.strftime("%I:%M %p")
    for name, ticker in PAIRS.items():
        r = analyze(name, ticker, state, gold_price)
        if not r: continue
        key = f"{r['pair']}_{r['signal']}_{r['price']}"
        if state["last"].get(name) == key: continue
        state["last"][name] = key
        state["trades_today"] = state.get("trades_today", 0) + 1
        if "open_trades" not in state: state["open_trades"] = {}
        # FIXED v6.5: Clean time format, no microseconds
        entry_time_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00")
        state["open_trades"][name] = {"signal": r["signal"], "sl": r["sl"], "tp": r["tp"], "entry": r["price"], "time": entry_time_str}
        msg = (f"🤖 21-AI TEAM v6.5 TOP-DOWN | {kampala_now} Kampala Time\nPair: {r['pair']}\nSignal: {r['signal']} ✅\n"
               f"Votes: BUY {r['buy']} / SELL {r['sell']}\nEntry: {r['price']}\nSL: {r['sl']}\nTP: {r['tp']}\nRSI: {r['rsi']}\n"
               f"Lot: 0.01 CENT ONLY\nReason: {r['reason']}\nTrades today: {state['trades_today']}/2")
        send(msg); print(msg); time.sleep(1)
    save_state(state)

if __name__ == "__main__":
    main()
