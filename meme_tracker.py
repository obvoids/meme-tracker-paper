"""Solana meme coin tracker, PAPER TRADING ONLY. No wallet, no keys, no real orders.
Setup: pip install requests     Run: python meme_tracker.py     Stop: Ctrl+C
"""
import csv, json, os, sys, time
from datetime import datetime
import requests

DEX = "https://api.dexscreener.com"
RUG = "https://api.rugcheck.xyz/v1/tokens/{}/report"

MIN_LIQUIDITY = 20_000   # USD
MIN_VOLUME_1H = 10_000   # USD
MAX_TOP10_PCT = 35       # % of supply held by top 10 wallets
MIN_SCORE = 60           # out of 100
BET = 50                 # pretend dollars per trade
MAX_OPEN = 5
COST = 0.05              # slippage + fees on EACH side
TAKE_PROFIT, STOP_LOSS, MAX_HOURS = 0.50, -0.25, 6
STATE, LOG = "positions.json", "trades.csv"


def get(url):
    try:
        r = requests.get(url, timeout=15)
        r.raise_for_status()
        return r.json()
    except (requests.RequestException, ValueError) as e:
        print("  request failed:", e)
        return None


def best_pair(mint):
    pairs = get(f"{DEX}/tokens/v1/solana/{mint}") or []
    pairs = [p for p in pairs
             if p.get("priceUsd") and p["baseToken"]["address"] == mint]
    return max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd", 0), default=None)


def safety_problem(mint):
    """Return a reason to reject, or None. Missing data counts as a rejection."""
    r = get(RUG.format(mint))
    if not r or not r.get("token") or not r.get("topHolders"):
        return "no safety data"
    if r.get("rugged"):
        return "flagged as rugged"
    if r["token"].get("mintAuthority"):
        return "more supply can be minted"
    if r["token"].get("freezeAuthority"):
        return "wallets can be frozen"
    if any(x.get("level") == "danger" for x in r.get("risks") or []):
        return "RugCheck danger warning"
    known = r.get("knownAccounts") or {}
    wallets = [h for h in r["topHolders"]   # leave out liquidity pools
               if (known.get(h.get("owner")) or {}).get("type") != "AMM"]
    top10 = sum(h.get("pct", 0) for h in wallets[:10])
    if top10 > MAX_TOP10_PCT:
        return f"top 10 hold {top10:.0f}%"
    return None


def score(p):
    liq = (p.get("liquidity") or {}).get("usd", 0)
    vol = (p.get("volume") or {}).get("h1", 0)
    tx = (p.get("txns") or {}).get("h1", {})
    buys, sells = tx.get("buys", 0), tx.get("sells", 0)
    change = (p.get("priceChange") or {}).get("h1", 0)
    if liq < MIN_LIQUIDITY or vol < MIN_VOLUME_1H or sells == 0:
        return 0
    s = min(liq / 100_000, 1) * 30 + min(vol / liq, 2) * 15
    s += 25 if buys > sells * 1.2 else 0
    s += 15 if 0 < change < 100 else 0   # rising, but not already vertical
    return round(s)


def record(row):
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["closed", "symbol", "mint", "entry", "exit", "pnl_usd", "reason"])
        w.writerow(row)


def publish(state):
    coins = [c for c in state.get("found", {}).values()
             if time.time() - c["checked"] < 6 * 3600]
    trades = []
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8") as f:
            trades = list(csv.DictReader(f))
    with open("data.json", "w") as f:
        json.dump({"updated": time.time(), "coins": coins, "closed": len(trades),
                   "pnl": sum(float(t["pnl_usd"]) for t in trades)}, f)


def main():
    state = {"open": {}, "seen": []}
    if os.path.exists(STATE):
        with open(STATE) as f:
            state = json.load(f)
    while True:
        # 1. Manage open paper positions
        for mint, pos in list(state["open"].items()):
            p = best_pair(mint)
            if not p:
                print(f"  no price for {pos['symbol']}, check it by hand")
                continue
            price = float(p["priceUsd"]) * (1 - COST)
            change = price / pos["entry"] - 1
            hours = (time.time() - pos["time"]) / 3600
            reason = ("take profit" if change >= TAKE_PROFIT else
                      "stop loss" if change <= STOP_LOSS else
                      "time limit" if hours >= MAX_HOURS else None)
            if reason:
                pnl = BET * change
                record([datetime.now().isoformat(timespec="seconds"), pos["symbol"],
                        mint, pos["entry"], price, round(pnl, 2), reason])
                print(f"SELL {pos['symbol']} {pnl:+.2f} ({reason})")
                del state["open"][mint]

        # 2. Look for new candidates
        for t in get(f"{DEX}/token-profiles/latest/v1") or []:
            mint = t.get("tokenAddress")
            if t.get("chainId") != "solana":
                continue
            p = best_pair(mint)
            time.sleep(1)
            if not p or score(p) < MIN_SCORE:
                continue
            problem = safety_problem(mint)
            symbol = p["baseToken"]["symbol"]
            if problem:
                print(f"skip {symbol}: {problem}")
                state.setdefault("found", {}).pop(mint, None)
                continue
            state.setdefault("found", {})[mint] = {
                "symbol": symbol, "score": score(p), "url": p.get("url"),
                "liquidity": p["liquidity"]["usd"], "checked": time.time()}
            if mint not in state["seen"] and len(state["open"]) < MAX_OPEN:
                state["seen"].append(mint)
                state["open"][mint] = {"symbol": symbol, "time": time.time(),
                                       "entry": float(p["priceUsd"]) * (1 + COST)}
                print(f"BUY  {symbol} score {score(p)}")

        with open(STATE, "w") as f:
            json.dump(state, f)
        publish(state)
        if "--once" in sys.argv:
            break
        time.sleep(60)


if __name__ == "__main__":
    main()
