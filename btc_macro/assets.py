"""Friendly picker labels keyed by the symbols used for market-data lookups."""

import re

# Allow common Yahoo formats: BRK.B, BTC-USD, GC=F, ^GSPC, DX-Y.NYB, etc.
TICKER_RE = re.compile(r"^[A-Z0-9.&\-=\^]+$")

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


def inverse_ratio(name: str) -> str:
    top, bottom = name.split("/")
    return f"{bottom}/{top}"


# Keep inverse names out of the picker but support them throughout chart calculations.
RATIO_SOURCES = {
    **RATIOS,
    **{inverse_ratio(name): (bottom, top) for name, (top, bottom) in RATIOS.items()},
}


def asset_sources(name: str) -> tuple[str, ...]:
    """Resolve built-in aliases first. Custom ratios already contain Yahoo symbols."""
    return RATIO_SOURCES.get(name) or tuple(name.split("/"))


def match_ratio(name: str, existing: list[str]) -> tuple[str, bool]:
    """Find the picker entry for a ratio and whether it must be inverted.

    The reverse direction or the underlying symbols of a built-in (e.g. GC=F/SI=F)
    reuse the original entry. An unknown ratio is returned unchanged.
    """
    sources = asset_sources(name)
    for candidate in existing:
        if "/" in candidate:
            pair = asset_sources(candidate)
            if sources == pair or sources == pair[::-1]:
                return candidate, sources != pair
    return name, False


MAX_ASSET_LABEL_LENGTH = 20


def asset_label(ticker: str, custom_names: dict[str, str] | None = None) -> str:
    """Format a picker label, falling back to the symbol for custom assets."""
    name = ASSET_NAMES.get(ticker) or (custom_names or {}).get(ticker) or ticker
    if len(name) > MAX_ASSET_LABEL_LENGTH:
        return name[:MAX_ASSET_LABEL_LENGTH - 1] + "…"
    return name
