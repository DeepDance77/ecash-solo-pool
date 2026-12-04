"""eCash-Einheiten.

1 XEC = 100 Satoshi (Bitcoin ABC, consensus/amount.h: COIN = 100). Das sind 2 Dezimalstellen,
NICHT 10**8 wie bei Bitcoin. Alle Betraege im Pool sind ganze Zahlen in Satoshi (kleinste Einheit).
"""
from __future__ import annotations

COIN = 100
DECIMALS = 2


def format_xec(units: int) -> str:
    """Satoshi -> XEC-Text ohne Rundungsfehler, z. B. 312_500_000 -> '3125000'."""
    if not isinstance(units, int) or isinstance(units, bool):
        raise TypeError("units must be int")
    sign = "-" if units < 0 else ""
    whole, frac = divmod(abs(units), COIN)
    if frac == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{frac:0{DECIMALS}d}".rstrip("0")


def parse_xec(text: str) -> int:
    """XEC-Text -> Satoshi. Mehr als 2 Nachkommastellen sind ein Fehler."""
    t = text.strip()
    neg = t.startswith("-")
    if neg:
        t = t[1:]
    if not t or t.count(".") > 1 or not t.replace(".", "").isdigit():
        raise ValueError(f"invalid XEC amount: {text!r}")
    whole, _, frac = t.partition(".")
    if len(frac) > DECIMALS:
        raise ValueError(f"too many decimal places (max {DECIMALS})")
    value = int(whole or "0") * COIN + int((frac + "0" * DECIMALS)[:DECIMALS])
    return -value if neg else value
