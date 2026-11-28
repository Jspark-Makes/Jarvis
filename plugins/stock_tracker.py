"""
JARVIS Plugin — Market Stocks & Crypto Tracker.
Fetches live market data for stocks and cryptocurrencies using lightweight financial endpoints.
"""

import requests
import json

PLUGIN = {
    "name": "stock_tracker",
    "description": (
        "Looks up live prices, trends, and market statistics for stocks (e.g. AAPL, TSLA, NVDA) "
        "and cryptocurrencies (e.g. BTC, ETH, SOL). "
        "Use this tool when the user asks: 'what is the stock price of Apple', 'check NVDA stock', "
        "'crypto price Bitcoin', 'how is Tesla doing'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "symbol": {
                "type": "STRING",
                "description": "Stock ticker or crypto symbol (e.g. AAPL, TSLA, BTC, ETH).",
            },
            "type": {
                "type": "STRING",
                "enum": ["stock", "crypto"],
                "description": "Whether the asset is a stock or cryptocurrency (default: stock).",
            },
        },
        "required": ["symbol"],
    },
}

def _get_crypto_price(coin_symbol: str) -> str:
    sym = coin_symbol.lower().strip()
    # Map common symbols to CoinGecko IDs
    mapping = {
        "btc": "bitcoin",
        "bitcoin": "bitcoin",
        "eth": "ethereum",
        "ethereum": "ethereum",
        "sol": "solana",
        "solana": "solana",
        "doge": "dogecoin",
        "xrp": "ripple",
    }
    coin_id = mapping.get(sym, sym)
    try:
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={coin_id}&vs_currencies=usd&include_24hr_change=true"
        r = requests.get(url, timeout=8)
        data = r.json()
        if coin_id in data:
            price = data[coin_id].get("usd", 0)
            change = data[coin_id].get("usd_24h_change", 0)
            sign = "+" if change >= 0 else ""
            return f"{coin_symbol.upper()} is currently trading at ${price:,.2f} USD ({sign}{change:.2f}% 24h change)."
    except Exception as e:
        pass
    return f"Could not retrieve crypto market data for '{coin_symbol}'."

def _get_stock_quote(symbol: str) -> str:
    sym = symbol.upper().strip()
    try:
        # Fallback to yahoo finance chart endpoint
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=1d"
        headers = {"User-Agent": "Mozilla/5.0"}
        r = requests.get(url, headers=headers, timeout=8)
        data = r.json()
        meta = data["chart"]["result"][0]["meta"]
        price = meta.get("regularMarketPrice", 0.0)
        prev_close = meta.get("chartPreviousClose", price)
        diff = price - prev_close
        pct = (diff / prev_close) * 100 if prev_close else 0.0
        currency = meta.get("currency", "USD")
        sign = "+" if diff >= 0 else ""
        return f"{sym} is trading at {price:.2f} {currency} ({sign}{diff:.2f}, {sign}{pct:.2f}% today)."
    except Exception as e:
        return f"Unable to fetch stock data for '{symbol}': {e}"

def run(parameters: dict, player=None, session_memory=None) -> str:
    symbol = (parameters.get("symbol") or "AAPL").strip()
    asset_type = (parameters.get("type") or "").lower().strip()

    if asset_type == "crypto" or symbol.upper() in ("BTC", "ETH", "SOL", "DOGE", "XRP"):
        res = _get_crypto_price(symbol)
    else:
        res = _get_stock_quote(symbol)

    if player:
        try: player.write_log(f"MARKET: {res}")
        except Exception: pass
    return res
