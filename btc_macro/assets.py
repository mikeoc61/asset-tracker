"""Friendly picker labels keyed by the symbols used for market-data lookups."""

ASSET_NAMES = {
    "SPY": "S&P 500",
    "EFA": "EAFE Markets",
    "IWM": "Russell 2000",
    "QQQ": "Nasdaq 100",
    "FDGRX": "Fidelity Growth",
    "FBAKX": "Fidelity Bal.",
    "SOXX": "SOXX Semiconductors",
    "FSELX": "Fidelity Semis",
    "STRK": "STRK Preferred",
    "NVDA": "Nvidia",
    "AAPL": "Apple",
    "TSLA": "Tesla",
    "^DJI": "Dow Jones",
    "^TNX": "10Y T-Note Yld",
    "DX-Y.NYB": "Dollar Index",
    "GC=F": "Gold Futures",
    "SI=F": "Silver Futures",
    "HG=F": "Copper Futures",
    "BTC-USD": "Bitcoin",
    "ETH-USD": "Ethereum",
    "SOL-USD": "Solana",
}

RATIOS = {
    "BTC/GOLD": ("BTC-USD", "GC=F"),
    "BTC/QQQ": ("BTC-USD", "QQQ"),
    "ETH/BTC": ("ETH-USD", "BTC-USD"),
    "COPPER/GOLD": ("HG=F", "GC=F"),
    "BTC/SPY": ("BTC-USD", "SPY"),
    "IWM/SPY": ("IWM", "SPY"),
    "GOLD/SPY": ("GC=F", "SPY"),
    "QQQ/SPY": ("QQQ", "SPY"),
    "BTC/DXY": ("BTC-USD", "DX-Y.NYB"),
    "FDGRX/FBAKX": ("FDGRX", "FBAKX"),
    "EFA/SPY": ("EFA", "SPY"),
    "GOLD/SILVER": ("GC=F", "SI=F"),
    "IGV/SOXX": ("IGV", "SOXX"),
    "IGV/QQQ": ("IGV", "QQQ"),
    "SOXX/QQQ": ("SOXX", "QQQ"),
}

# Keep inverse names out of the picker but support them throughout chart calculations.
INVERSE_RATIOS = {name: "/".join(reversed(name.split("/"))) for name in RATIOS}
RATIO_SOURCES = {
    **RATIOS,
    **{INVERSE_RATIOS[name]: (bottom, top) for name, (top, bottom) in RATIOS.items()},
}

MAX_ASSET_LABEL_LENGTH = 20


def asset_label(ticker: str, custom_names: dict[str, str] | None = None) -> str:
    """Format a picker label, falling back to the symbol for custom assets."""
    name = ASSET_NAMES.get(ticker) or (custom_names or {}).get(ticker) or ticker
    if len(name) > MAX_ASSET_LABEL_LENGTH:
        return name[:MAX_ASSET_LABEL_LENGTH - 1] + "…"
    return name
