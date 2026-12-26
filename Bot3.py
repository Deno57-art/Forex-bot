import urllib.request, urllib.parse, json, os

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
STATE_FILE = "last_signal.json"

def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except:
        return {}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)

def send_telegram(text):
    try:
        params = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text})
        url = f"https://api.telegram.org/bot{TOKEN}/sendMessage?{params}"
        urllib.request.urlopen(url, timeout=15)
        return True
    except Exception as e:
        print("Telegram failed:", e)
        return False

def get_data(symbol):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=15m&range=1mo"
    req = urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0"})
    data = json.loads(urllib.request.urlopen(req, timeout=15).read())
    q = data["chart"]["result"][0]["indicators"]["quote"][0]
    return [(h,l,c) for h,l,c in zip(q["high"],q["low"],q["close"]) if None not in (h,l,c)]

def ema(prices, period):
    k=2/(period+1); e=prices[0]
    for p in prices[1:]: e=p*k+e*(1-k)
    return e

def rsi(prices, period=14):
    gains=[max(prices[i]-prices[i-1],0) for i in range(1,len(prices))]
    losses=[max(prices[i-1]-prices[i],0) for i in range(1,len(prices))]
    ag=sum(gains[-period:])/period; al=sum(losses[-period:])/period
    return 100 if al==0 else 100-(100/(1+ag/al))

def atr(rows, period=14):
    trs=[]
    for i in range(1,len(rows)):
        h,l,c=rows[i]; pc=rows[i-1][2]
        trs.append(max(h-l,abs(h-pc),abs(l-pc)))
    return sum(trs[-period:])/period

symbols = {"GBP/USD":"GBPUSD=X","USD/JPY":"USDJPY=X","AUD/USD":"AUDUSD=X","USD/CHF":"USDCHF=X","NZD/USD":"NZDUSD=X","GOLD":"GC=F"}
last_signal = load_state()
print("Loaded state:", last_signal)
print("Scanning...")

for name,sym in symbols.items():
    try:
        rows=get_data(sym); closes=[r[2] for r in rows]
        price=closes[-1]; e20=ema(closes,20); e50=ema(closes,50); e200=ema(closes,200)
        r=rsi(closes); a=atr(rows); near=abs(price-e20)<0.7*a
        signal="WAIT"
        if e20>e50>e200 and price>e20 and near and 55<r<65: signal="BUY"
        elif e20<e50<e200 and price<e20 and near and 35<r<45: signal="SELL"
        print(name,round(price,5),"RSI",round(r,1),signal)
        if signal == "WAIT" and last_signal.get(name) != "WAIT":
            last_signal[name] = "WAIT"
            save_state(last_signal)
        if signal in ("BUY","SELL") and last_signal.get(name) != signal:
            sl=price-1.5*a if signal=="BUY" else price+1.5*a
            tp=price+3*a if signal=="BUY" else price-3*a
            msg=f"{signal} {name}\nEntry: {round(price,5)}\nSL: {round(sl,5)}\nTP: {round(tp,5)}\nRSI: {round(r,1)}"
            if send_telegram(msg):
                last_signal[name] = signal
                save_state(last_signal)
                print("Sent to Telegram:",name)
    except Exception as e:
        print(name, "failed, skipping:", e)

print("Done")
