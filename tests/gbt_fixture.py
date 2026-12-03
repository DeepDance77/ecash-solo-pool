"""eCash-aehnliche getblocktemplate-Antwort fuer Tests.

Das ist eine NACHBILDUNG nach der oeffentlichen Dokumentation von Bitcoin ABC, KEINE aufgezeichnete Antwort einer echten
Node (siehe docs/LIVE-CHECKS.md: `scripts/gbt_dump.py` zeigt die echte Form). Die Target-Werte stehen hier ABSICHTLICH fest
(nicht aus xecpool berechnet), damit der Test nicht zirkulaer ist: 0x1d00ffff ist Diff-1.
"""
KNOWN_TARGETS = {
    "1d00ffff": "00000000ffff" + "0" * 52,
    "20123456": "123456" + "0" * 58,
    "1f00ffff": "0000ffff" + "0" * 56,   # 2^240: im Test mit Python-SHA256d in ca. 65.000 Versuchen zu treffen
    "207fffff": "7fffff" + "0" * 58,   # Regtest-Minimum: knapp die Haelfte aller Hashes erreicht das Target
}
PREV_A = "11" * 32
PREV_B = "22" * 32

# Pflichtausgaben (feste Werte; die Adresse stammt aus dem CashAddr-Encoder, das Script ist von Hand aufgeschrieben)
MINERFUND_HASH = "42" * 20
MINERFUND_ADDRESS = "ecash:pppyysjzgfpyysjzgfpyysjzgfpyysjzggcgeuuv9w"
MINERFUND_SCRIPT = "a914" + MINERFUND_HASH + "87"
MINERFUND_MIN = 25_000_000
STAKING_HASH = "77" * 20
STAKING_SCRIPT = "76a914" + STAKING_HASH + "88ac"
STAKING_ADDRESS = "ecash:qpmhwamhwamhwamhwamhwamhwamhwamhwuaayeljev"
STAKING_MIN = 31_250_000


def tx(n: int, fee: int = 100) -> dict:
    return {"data": "0100" * n + "00", "txid": f"{n:02x}" * 32, "hash": f"{n:02x}" * 32,
            "depends": [], "fee": fee, "sigops": 4}


def gbt(height=1000, prev=PREV_A, bits="1d00ffff", coinbasevalue=312_500_000, txs=(), curtime=1_700_000_000,
        mintime=1_699_999_000, longpollid=None, required="coinbasetxn", **over) -> dict:
    """required: 'coinbasetxn' (Standard der Node), 'simple' (-simplegbt), 'minerfund' (ohne Staking) oder None."""
    d = {
        "capabilities": ["proposal"], "version": 536870912, "rules": [], "vbavailable": {}, "vbrequired": 0,
        "previousblockhash": prev, "transactions": [tx(n) for n in txs], "coinbaseaux": {},
        "coinbasevalue": coinbasevalue, "longpollid": longpollid or (prev + "0"),
        "target": KNOWN_TARGETS[bits], "mintime": mintime, "mutable": ["time", "transactions", "prevblock"],
        "noncerange": "00000000ffffffff", "sigoplimit": 226950, "sizelimit": 32000000,
        "curtime": curtime, "bits": bits, "height": height,
    }
    if required == "coinbasetxn":
        d["coinbasetxn"] = {
            "minerfund": {"addresses": [MINERFUND_ADDRESS], "minimumvalue": MINERFUND_MIN},
            "stakingrewards": {"payoutscript": {"asm": "x", "hex": STAKING_SCRIPT, "type": "pubkeyhash", "reqSigs": 1,
                                                 "addresses": [STAKING_ADDRESS]}, "minimumvalue": STAKING_MIN},
        }
    elif required == "minerfund":
        d["coinbasetxn"] = {"minerfund": {"addresses": [MINERFUND_ADDRESS], "minimumvalue": MINERFUND_MIN}}
    elif required == "simple":
        d["minerfund"] = {"script": MINERFUND_SCRIPT, "amount": MINERFUND_MIN}
        d["stakingrewards"] = {"script": STAKING_SCRIPT, "amount": STAKING_MIN}
    d.update(over)
    return d
