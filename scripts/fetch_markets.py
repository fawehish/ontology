#!/usr/bin/env python3
"""Daily market data feed for Fawehinmi Ontology, Markets.

Pulls closes from primary sources (tier 1) and a broad exchange-data fallback (tier 2),
and writes data/markets/latest.json, data/markets/brief.md and a dated history copy.
Standard library only. Every source records ok/error so gaps are visible, never silent.
"""
import csv, io, json, os, sys, datetime as dt, urllib.request, urllib.parse, xml.etree.ElementTree as ET

UA = {"User-Agent": "Mozilla/5.0 (fawehish-ontology data feed; github.com/fawehish/ontology)"}
TODAY = dt.datetime.utcnow().date()
START = (TODAY - dt.timedelta(days=21)).isoformat()
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "markets")
sources, series, positioning = {}, {}, []

def get(url, timeout=40):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")

def record(name, url, tier, fn):
    try:
        n = fn()
        sources[name] = {"ok": True, "tier": tier, "url": url, "items": n}
    except Exception as e:  # keep going; the paper reports the gap
        sources[name] = {"ok": False, "tier": tier, "url": url, "error": f"{type(e).__name__}: {e}"[:300]}

def put(key, label, unit, tier, src, obs):
    """obs: list of (date, value) ascending; keeps last two valid points."""
    obs = [(d, v) for d, v in obs if v is not None]
    if not obs:
        return 0
    d1, v1 = obs[-1]
    d0, v0 = obs[-2] if len(obs) > 1 else (None, None)
    chg = None if v0 is None else v1 - v0
    item = {"label": label, "value": round(v1, 6), "date": d1, "prev": None if v0 is None else round(v0, 6),
            "prev_date": d0, "unit": unit, "tier": tier, "source": src}
    if chg is not None:
        item["change"] = round(chg * 100, 1) if unit == "%" else round(chg, 6)
        item["change_unit"] = "bp" if unit == "%" else unit
        if unit != "%" and v0:
            item["change_pct"] = round((v1 / v0 - 1) * 100, 2)
    series[key] = item
    return 1

def num(x):
    try:
        x = str(x).strip()
        return None if x in ("", ".", "N/A", "NaN") else float(x)
    except ValueError:
        return None

# ---------- Tier 1: FRED (St Louis Fed) ----------
FRED = {
    "DGS2": ("UST 2-yr", "%"), "DGS10": ("UST 10-yr", "%"), "DGS30": ("UST 30-yr", "%"),
    "DFII10": ("10-yr TIPS real yield", "%"), "T10YIE": ("10-yr breakeven inflation", "%"),
    "T5YIE": ("5-yr breakeven inflation", "%"), "SOFR": ("SOFR", "%"),
    "BAMLH0A0HYM2": ("US high-yield OAS (ICE BofA)", "%"), "BAMLC0A0CM": ("US investment-grade OAS (ICE BofA)", "%"),
    "BAMLH0A3HYC": ("US CCC & lower OAS (ICE BofA)", "%"), "VIXCLS": ("VIX", "pts"),
    "DCOILBRENTEU": ("Brent spot (EIA)", "$"), "DCOILWTICO": ("WTI spot (EIA)", "$"),
    "DTWEXBGS": ("Fed broad dollar index", "idx"), "DEXJPUS": ("USD/JPY (Fed H.10 noon NY)", "JPY"),
    "DEXSIUS": ("USD/SGD (Fed H.10)", "SGD"), "DEXKOUS": ("USD/KRW (Fed H.10)", "KRW"),
    "DEXCHUS": ("USD/CNY (Fed H.10)", "CNY"), "DEXTAUS": ("USD/TWD (Fed H.10)", "TWD"),
}
for sid, (label, unit) in FRED.items():
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={START}"
    def f(sid=sid, label=label, unit=unit, url=url):
        rows = list(csv.reader(io.StringIO(get(url))))[1:]
        return put("fred_" + sid, label, unit, 1, "FRED " + sid, [(r[0], num(r[1])) for r in rows if len(r) > 1])
    record("FRED " + sid, url, 1, f)

# ---------- Tier 1: US Treasury daily par yield curve ----------
def treasury(kind, prefix, label):
    url = (f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
           f"{TODAY.year}/all?type={kind}&field_tdr_date_value={TODAY.year}&page&_format=csv")
    def f():
        rows = list(csv.DictReader(io.StringIO(get(url))))
        rows.sort(key=lambda r: dt.datetime.strptime(r["Date"], "%m/%d/%Y"))
        n = 0
        for col in rows[0]:
            if col == "Date":
                continue
            obs = [(dt.datetime.strptime(r["Date"], "%m/%d/%Y").date().isoformat(), num(r[col])) for r in rows[-10:]]
            n += put(f"{prefix}_{col.replace(' ', '')}", f"{label} {col}", "%", 1, "US Treasury", obs)
        return n
    record("US Treasury " + kind, url, 1, f)
treasury("daily_treasury_yield_curve", "ust", "Treasury par yield")
treasury("daily_treasury_real_yield_curve", "tips", "Treasury real yield")

# ---------- Tier 1: ECB euro reference rates ----------
url = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
def ecb_fx():
    root = ET.fromstring(get(url))
    days = [c for c in root.iter() if c.tag.endswith("Cube") and "time" in c.attrib][:5][::-1]
    n = 0
    for cur in ("USD", "JPY", "GBP", "CNY", "SGD", "KRW", "AUD", "CHF"):
        obs = []
        for d in days:
            for c in d:
                if c.attrib.get("currency") == cur:
                    obs.append((d.attrib["time"], float(c.attrib["rate"])))
        n += put("ecb_EUR" + cur, f"EUR/{cur} ECB reference rate", cur, 1, "ECB", obs)
    return n
record("ECB reference rates", url, 1, ecb_fx)

# ---------- Tier 1: ECB euro-area AAA government yield curve ----------
for tenor in ("2Y", "10Y"):
    url = (f"https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_{tenor}"
           f"?lastNObservations=5&format=csvdata")
    def f(url=url, tenor=tenor):
        rows = list(csv.DictReader(io.StringIO(get(url))))
        return put("ecb_aaa_" + tenor, f"Euro area AAA govt yield {tenor} (ECB)", "%", 1, "ECB YC",
                   [(r["TIME_PERIOD"], num(r["OBS_VALUE"])) for r in rows])
    record("ECB yield curve " + tenor, url, 1, f)

# ---------- Tier 1: Japan Ministry of Finance JGB yields ----------
url = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv"
def mof():
    lines = [l for l in get(url).splitlines() if l.strip()]
    hdr_i = next(i for i, l in enumerate(lines) if l.lower().startswith("date"))
    hdr = [h.strip() for h in lines[hdr_i].split(",")]
    rows = [l.split(",") for l in lines[hdr_i + 1:]]
    n = 0
    for tenor in ("2Y", "10Y", "30Y"):
        if tenor in hdr:
            j = hdr.index(tenor)
            n += put("jgb_" + tenor, f"JGB {tenor} (Japan MOF)", "%", 1, "Japan MOF",
                     [(r[0], num(r[j])) for r in rows[-5:] if len(r) > j])
    return n
record("Japan MOF JGB", url, 1, mof)

# ---------- Tier 1: CFTC Commitments of Traders (weekly, Tuesday data, Friday release) ----------
TFF = {  # Traders in Financial Futures: leveraged funds ~ hedge funds
    "097741": "Japanese yen", "099741": "Euro", "096742": "British pound", "232741": "Australian dollar",
    "090741": "Canadian dollar", "092741": "Swiss franc", "112741": "New Zealand dollar", "095741": "Mexican peso",
    "098662": "US dollar index", "042601": "UST 2-yr note", "043602": "UST 10-yr note", "020601": "UST bond",
    "13874A": "E-mini S&P 500", "209742": "E-mini Nasdaq-100",
}
def cftc(dataset, codes, who_long, who_short, who_label, report):
    since = (TODAY - dt.timedelta(days=30)).isoformat()
    q = urllib.parse.urlencode({"$where": f"report_date_as_yyyy_mm_dd >= '{since}'", "$limit": "5000",
                                "$order": "report_date_as_yyyy_mm_dd DESC"})
    url = f"https://publicreporting.cftc.gov/resource/{dataset}.json?{q}"
    def f():
        rows = json.loads(get(url))
        n = 0
        for code, name in codes.items():
            rs = [r for r in rows if r.get("cftc_contract_market_code") == code]
            rs.sort(key=lambda r: r["report_date_as_yyyy_mm_dd"], reverse=True)
            if not rs:
                continue
            net = lambda r: int(float(r[who_long])) - int(float(r[who_short]))
            item = {"market": name, "code": code, "report": report, "holder": who_label,
                    "date": rs[0]["report_date_as_yyyy_mm_dd"][:10], "net": net(rs[0]),
                    "open_interest": int(float(rs[0].get("open_interest_all", 0)))}
            if len(rs) > 1:
                item["week_change"] = net(rs[0]) - net(rs[1])
            positioning.append(item)
            n += 1
        return n
    record("CFTC " + report, url.split("?")[0], 1, f)
cftc("gpe5-46if", TFF, "lev_money_positions_long", "lev_money_positions_short", "leveraged funds", "TFF futures only")
cftc("72hh-3qpy", {"088691": "Gold", "067651": "WTI crude", "084691": "Silver", "085692": "Copper"},
     "m_money_positions_long_all", "m_money_positions_short_all", "managed money", "Disaggregated futures only")

# ---------- Tier 2: exchange closes via Yahoo Finance chart API ----------
YAHOO = {
    "^TNX": "UST 10-yr yield (Cboe, x1)", "^FVX": "UST 5-yr yield (Cboe)", "^TYX": "UST 30-yr yield (Cboe)", "^IRX": "13-week T-bill yield (Cboe)",
    "^GSPC": "S&P 500", "^IXIC": "Nasdaq Composite", "^DJI": "Dow Jones", "^RUT": "Russell 2000", "^VIX": "VIX",
    "SPY": "SPY (cap-weight S&P)", "RSP": "RSP (equal-weight S&P)", "IWM": "IWM (small caps)", "QQQ": "QQQ",
    "SMH": "SMH (semis)", "KRE": "KRE (regional banks)", "XLK": "Tech (XLK)", "XLF": "Financials (XLF)",
    "XLE": "Energy (XLE)", "XLU": "Utilities (XLU)", "XLV": "Health care (XLV)", "XLY": "Discretionary (XLY)",
    "XLP": "Staples (XLP)", "XLI": "Industrials (XLI)", "XLB": "Materials (XLB)", "XLRE": "Real estate (XLRE)",
    "XLC": "Comm services (XLC)", "IVE": "S&P 500 Value (IVE)", "IVW": "S&P 500 Growth (IVW)",
    "^N225": "Nikkei 225", "^KS11": "Kospi", "^TWII": "Taiex", "^HSI": "Hang Seng", "^STI": "STI",
    "000001.SS": "Shanghai Composite", "^STOXX50E": "Euro Stoxx 50", "^GDAXI": "DAX", "^FTSE": "FTSE 100",
    "DX-Y.NYB": "DXY", "EURUSD=X": "EUR/USD", "GBPUSD=X": "GBP/USD", "AUDUSD=X": "AUD/USD", "JPY=X": "USD/JPY",
    "SGD=X": "USD/SGD", "CNH=X": "USD/CNH", "KRW=X": "USD/KRW", "TWD=X": "USD/TWD", "INR=X": "USD/INR",
    "GC=F": "Gold futures", "SI=F": "Silver futures", "BZ=F": "Brent futures", "CL=F": "WTI futures",
    "HG=F": "Copper futures", "BTC-USD": "Bitcoin",
}
def yahoo_one(sym, label):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1mo&interval=1d"
    def f():
        res = json.loads(get(url))["chart"]["result"][0]
        ts, cl = res["timestamp"], res["indicators"]["quote"][0]["close"]
        obs = [(dt.datetime.utcfromtimestamp(t).date().isoformat(), c) for t, c in zip(ts, cl)]
        k = put("yf_" + sym, label, "px", 2, "Yahoo Finance " + sym, obs)
        # 5-day change for weekly views
        good = [c for c in cl if c is not None]
        if k and len(good) >= 6:
            series["yf_" + sym]["change_5d_pct"] = round((good[-1] / good[-6] - 1) * 100, 2)
        return k
    record("Yahoo " + sym, url.split("?")[0], 2, f)
for s, l in YAHOO.items():
    yahoo_one(s, l)

# ---------- write ----------
os.makedirs(os.path.join(OUT, "history"), exist_ok=True)
gen = dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
payload = {"generated_utc": gen, "note": "Tier 1 = official/primary; tier 2 = exchange data via Yahoo. Check each item's date.",
           "sources": sources, "series": series, "positioning": positioning}
with open(os.path.join(OUT, "latest.json"), "w") as fh:
    json.dump(payload, fh, indent=1, sort_keys=True)
with open(os.path.join(OUT, "history", TODAY.isoformat() + ".json"), "w") as fh:
    json.dump(payload, fh, sort_keys=True)

ok = sum(1 for s in sources.values() if s["ok"])
lines = [f"# Market data feed · generated {gen}", "",
         f"Sources OK: {ok}/{len(sources)}. Tier 1 = official/primary; tier 2 = exchange data via Yahoo.", "",
         "| Key | Label | Value | Date | Change | Tier | Source |", "|---|---|---|---|---|---|---|"]
for k in sorted(series):
    s = series[k]
    chg = "" if "change" not in s else f'{s["change"]:+} {s["change_unit"]}' + (f' ({s["change_pct"]:+}%)' if "change_pct" in s else "")
    lines.append(f'| {k} | {s["label"]} | {s["value"]} | {s["date"]} | {chg} | {s["tier"]} | {s["source"]} |')
lines += ["", "## Positioning (CFTC Commitments of Traders)", "",
          "| Market | Holder | Net contracts | Week change | Report date |", "|---|---|---|---|---|"]
for p in positioning:
    lines.append(f'| {p["market"]} | {p["holder"]} | {p["net"]:+,} | {p.get("week_change", 0):+,} | {p["date"]} |')
fails = [f'- {n}: {s["error"]}' for n, s in sources.items() if not s["ok"]]
lines += ["", "## Failed sources", ""] + (fails or ["- none"])
with open(os.path.join(OUT, "brief.md"), "w") as fh:
    fh.write("\n".join(lines) + "\n")
print(f"{ok}/{len(sources)} sources ok; {len(series)} series; {len(positioning)} positioning rows")
for n, s in sources.items():
    if not s["ok"]:
        print("FAIL", n, s["error"])
