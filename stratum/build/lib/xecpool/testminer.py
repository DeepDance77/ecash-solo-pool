"""Eigenstaendiger Stratum-V1-Testminer (Phase 14).

Er rechnet BEWUSST mit eigenem Code (hashlib/struct) und importiert nichts aus dem Pool (kein header.py, merkle.py, target.py):
Nur so ist ein Treffer eine echte Gegenprobe der Pool-Logik und nicht ein Selbsttest derselben Funktionen.

Er spricht das Stratum-Protokoll wie ein Geraet: subscribe, authorize, mining.notify auswerten, Coinbase aus coinbase1 +
extranonce1 + extranonce2 + coinbase2 bauen, Merkle-Zweig falten, 80-Byte-Header zusammensetzen, SHA256d, Nonce suchen, submit.

Szenarien (Abschnitt 14 des Auftrags):
  block            Share, der das NETZWERK-Target erreicht              -> Pool muss akzeptieren (und den Block bauen)
  share            gueltiger Share, der das Netzwerk-Target NICHT trifft -> akzeptiert, aber kein Block
  low-difficulty   Hash ueber dem Share-Target                           -> abgelehnt (Fehler 23)
  bad-nonce        Nonce ist kein 8-stelliger Hex-Wert                   -> abgelehnt
  tampered-merkle  Miner rechnet mit veraendertem Merkle-Zweig           -> darf NIE akzeptiert werden
  tampered-coinbase Miner rechnet mit veraenderter Coinbase              -> darf NIE akzeptiert werden
  stale            Share fuer einen Job, der durch einen neuen (clean) ersetzt wurde -> abgelehnt
  duplicate        derselbe Share zweimal                                -> zweiter abgelehnt (Fehler 22)
  unknown-job      erfundene Job-ID                                      -> abgelehnt (Fehler 21)
  bad-extranonce2  falsche Laenge von extranonce2                        -> abgelehnt
  unauthorized     Share eines nie autorisierten Workers                 -> abgelehnt (Fehler 24)
  mine             laufend minen und jeden Block-Treffer einreichen (fuer den Test gegen einen echten Core-Regtest)

Aufruf:  python -m xecpool.testminer --host 127.0.0.1 --port 9877 --user ADRESSE.worker1 --scenario block [--json]
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import struct
import sys
from dataclasses import dataclass, field

DIFF1 = 0xFFFF << 208                         # Difficulty-1-Target (powLimit des Mainnets: 00000000ffff0000...)
UINT256 = 1 << 256


def sha256d(b: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def compact_to_target(bits: int) -> int:
    """nBits -> Target (eigene Umsetzung von SetCompact; negative/ueberlaufende Werte werden hier nicht gebraucht)."""
    exp, mant = bits >> 24, bits & 0x007FFFFF
    return mant >> (8 * (3 - exp)) if exp <= 3 else mant << (8 * (exp - 3))


def share_target_for(difficulty: float) -> int:
    t = int(DIFF1 / difficulty) if difficulty > 0 else UINT256 - 1
    return min(t, UINT256 - 1)


@dataclass
class Job:
    job_id: str
    prevhash: str
    coinbase1: str
    coinbase2: str
    branch: list
    version: int
    nbits: int
    ntime: int
    clean: bool

    @property
    def network_target(self) -> int:
        return compact_to_target(self.nbits)


@dataclass
class Outcome:
    scenario: str
    expected: str
    passed: bool
    observed: str
    detail: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"scenario": self.scenario, "expected": self.expected, "passed": self.passed, "observed": self.observed, "detail": self.detail}


class MinerError(Exception):
    pass


class TestMiner:
    __test__ = False       # kein pytest/unittest-Testfall

    def __init__(self, host: str, port: int, user: str, password: str = "x", timeout: float = 10.0):
        self.host, self.port, self.user, self.password, self.timeout = host, port, user, password, timeout
        self.r: asyncio.StreamReader | None = None
        self.w: asyncio.StreamWriter | None = None
        self.en1 = b""
        self.en2size = 0
        self.difficulty = 1.0
        self.job: Job | None = None
        self.jobs: dict[str, Job] = {}
        self._id = 0
        self._inbox: asyncio.Queue = asyncio.Queue()
        self._reader: asyncio.Task | None = None
        self.new_jobs: asyncio.Queue = asyncio.Queue()

    # ------------------------------------------------------------------ Verbindung
    async def connect(self, authorize: bool = True) -> None:
        self.r, self.w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), self.timeout)
        self._reader = asyncio.create_task(self._read_loop())
        sub = await self.call("mining.subscribe", ["xec-testminer/1"])
        if sub.get("error"):
            raise MinerError(f"subscribe abgelehnt: {sub['error']}")
        self.en1 = bytes.fromhex(sub["result"][1])
        self.en2size = int(sub["result"][2])
        if authorize:
            auth = await self.call("mining.authorize", [self.user, self.password])
            if auth.get("error") or auth.get("result") is not True:
                raise MinerError(f"authorize abgelehnt: {auth}")
            await self.wait_job()

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self.w:
            self.w.close()
            try:
                await self.w.wait_closed()
            except (ConnectionError, OSError):
                pass

    async def _read_loop(self) -> None:
        assert self.r
        try:
            while True:
                line = await self.r.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                m = msg.get("method")
                if m == "mining.set_difficulty":
                    self.difficulty = float(msg["params"][0])
                elif m == "mining.notify":
                    p = msg["params"]
                    job = Job(p[0], p[1], p[2], p[3], list(p[4]), int(p[5], 16), int(p[6], 16), int(p[7], 16), bool(p[8]))
                    if job.clean:
                        self.jobs.clear()
                    self.jobs[job.job_id] = job
                    self.job = job
                    self.new_jobs.put_nowait(job)
                elif m is None:
                    self._inbox.put_nowait(msg)
        except (asyncio.CancelledError, ConnectionError, OSError):
            pass
        finally:
            self._inbox.put_nowait({"closed": True})

    async def call(self, method: str, params: list) -> dict:
        assert self.w
        self._id += 1
        mid = self._id
        self.w.write((json.dumps({"id": mid, "method": method, "params": params}) + "\n").encode())
        await self.w.drain()
        while True:
            msg = await asyncio.wait_for(self._inbox.get(), self.timeout)
            if msg.get("closed"):
                return {"id": mid, "result": None, "error": [0, "connection closed", None]}
            if msg.get("id") == mid:
                return msg

    async def wait_job(self, newer_than: Job | None = None) -> Job:
        end = asyncio.get_running_loop().time() + self.timeout
        while self.job is None or self.job is newer_than:
            if asyncio.get_running_loop().time() > end:
                raise MinerError("kein mining.notify erhalten")
            await asyncio.sleep(0.02)
        # set_difficulty kommt vor notify; kurz warten, damit der Wert sicher gesetzt ist
        await asyncio.sleep(0.05)
        return self.job

    # ------------------------------------------------------------------ Rechnen wie ein Geraet
    def merkle_root(self, job: Job, en2: bytes, *, coinbase_patch=None, branch=None) -> bytes:
        cb = bytes.fromhex(job.coinbase1) + self.en1 + en2 + bytes.fromhex(job.coinbase2)
        if coinbase_patch:
            cb = coinbase_patch(cb)
        h = sha256d(cb)
        for step in (branch if branch is not None else job.branch):
            h = sha256d(h + bytes.fromhex(step))
        return h

    @staticmethod
    def header(job: Job, merkle: bytes, nonce: int, ntime: int | None = None, version: int | None = None) -> bytes:
        prev = b"".join(bytes.fromhex(job.prevhash)[i:i + 4][::-1] for i in range(0, 32, 4))   # Stratum-Woerter zurueckdrehen
        return (struct.pack("<I", job.version if version is None else version) + prev + merkle
                + struct.pack("<III", job.ntime if ntime is None else ntime, job.nbits, nonce))

    @staticmethod
    def hash_value(header: bytes) -> int:
        return int.from_bytes(sha256d(header), "little")

    def search(self, job: Job, en2: bytes, predicate, *, limit: int = 2_000_000, start: int = 0, **patch) -> tuple[int, bytes, int]:
        """Sucht eine Nonce, deren Hashwert `predicate` erfuellt. -> (nonce, header, hashwert)"""
        merkle = self.merkle_root(job, en2, **patch)
        prefix = self.header(job, merkle, 0)[:76]
        for nonce in range(start, start + limit):
            hdr = prefix + struct.pack("<I", nonce)
            v = int.from_bytes(sha256d(hdr), "little")
            if predicate(v):
                return nonce, hdr, v
        raise MinerError(f"keine passende Nonce in {limit} Versuchen (Target zu hart fuer dieses Szenario?)")

    def en2_bytes(self, n: int = 1) -> bytes:
        return n.to_bytes(self.en2size, "big")

    async def submit(self, job_id: str, en2: bytes | str, ntime: int | str, nonce: int | str, user: str | None = None) -> dict:
        en2h = en2 if isinstance(en2, str) else en2.hex()
        nth = ntime if isinstance(ntime, str) else f"{ntime:08x}"
        nch = nonce if isinstance(nonce, str) else f"{nonce:08x}"
        return await self.call("mining.submit", [user or self.user, job_id, en2h, nth, nch])

    @staticmethod
    def accepted(resp: dict) -> bool:
        return resp.get("result") is True and not resp.get("error")

    @staticmethod
    def err_code(resp: dict) -> int | None:
        e = resp.get("error")
        return e[0] if isinstance(e, list) and e else None


# ====================================================================== Szenarien
def _desc(resp: dict) -> str:
    return "angenommen" if TestMiner.accepted(resp) else f"abgelehnt (Fehler {TestMiner.err_code(resp)}: {(resp.get('error') or [0, '?'])[1]})"


async def sc_block(m: TestMiner) -> Outcome:
    job = m.job
    net = job.network_target
    nonce, hdr, v = m.search(job, m.en2_bytes(1), lambda x: x <= net)
    resp = await m.submit(job.job_id, m.en2_bytes(1), job.ntime, nonce)
    return Outcome("block", "angenommen (Hash <= Netzwerk-Target)", m.accepted(resp), _desc(resp),
                   {"job_id": job.job_id, "nonce": f"{nonce:08x}", "header": hdr.hex(), "hash": sha256d(hdr)[::-1].hex(),
                    "network_target": f"{net:064x}", "hash_value_le_target": v <= net})


async def sc_share(m: TestMiner) -> Outcome:
    job = m.job
    net, shr = job.network_target, share_target_for(m.difficulty)
    if shr <= net:
        return Outcome("share", "angenommen, ohne Block", False, "uebersprungen: Share-Target ist nicht weicher als das Netzwerk-Target "
                       "(Pool-Difficulty so setzen, dass das Share-Target ueber dem Netzwerk-Target liegt)", {"share_target": f"{shr:064x}", "network_target": f"{net:064x}"})
    nonce, hdr, v = m.search(job, m.en2_bytes(2), lambda x: net < x <= shr // 10 * 9)
    resp = await m.submit(job.job_id, m.en2_bytes(2), job.ntime, nonce)
    return Outcome("share", "angenommen, ohne Block (Netzwerk-Target < Hash <= Share-Target)", m.accepted(resp), _desc(resp),
                   {"nonce": f"{nonce:08x}", "hash": sha256d(hdr)[::-1].hex(), "share_target": f"{shr:064x}", "network_target": f"{net:064x}"})


async def sc_low_difficulty(m: TestMiner) -> Outcome:
    job = m.job
    shr = share_target_for(m.difficulty)
    # Hash muss ueber dem Share-Target UND ueber dem Netzwerk-Target liegen: erreicht er das Netzwerk-Target, ist er ein Block,
    # auch wenn er die Pool-Difficulty verfehlt (genau das soll der Pool tun).
    floor = max(shr * 2, job.network_target)
    if floor >= UINT256 // 4 * 3:
        return Outcome("low-difficulty", "abgelehnt (Fehler 23)", False, "uebersprungen: Share- oder Netzwerk-Target zu weich, fast jeder Hash waere gueltig", {})
    nonce, hdr, v = m.search(job, m.en2_bytes(3), lambda x: x > floor)
    resp = await m.submit(job.job_id, m.en2_bytes(3), job.ntime, nonce)
    ok = not m.accepted(resp) and m.err_code(resp) == 23
    return Outcome("low-difficulty", "abgelehnt (Fehler 23)", ok, _desc(resp), {"nonce": f"{nonce:08x}", "hash": sha256d(hdr)[::-1].hex()})


async def sc_bad_nonce(m: TestMiner) -> Outcome:
    job = m.job
    results = []
    for bad in ("zzzzzzzz", "1234", "123456789", ""):
        resp = await m.submit(job.job_id, m.en2_bytes(4), job.ntime, bad)
        results.append((bad, not m.accepted(resp)))
    ok = all(r for _, r in results)
    return Outcome("bad-nonce", "alle ungueltigen Nonces abgelehnt", ok, "alle abgelehnt" if ok else "mindestens eine ungueltige Nonce wurde angenommen",
                   {"versuche": [{"nonce": b, "abgelehnt": r} for b, r in results]})


async def _sc_tampered(m: TestMiner, name: str, patch: dict) -> Outcome:
    """Der Miner findet mit den VERAENDERTEN Daten einen Hash, der sein eigenes Netzwerk-Target erreicht. Der Pool baut Coinbase und
    Merkle-Wurzel selbst und muss den Share daher ablehnen. Zusaetzlich wird geprueft, dass der Hash mit den ECHTEN Daten nicht reicht."""
    job = m.job
    net = job.network_target
    en2 = m.en2_bytes(5)
    for attempt in range(50):
        nonce, hdr, v = m.search(job, en2, lambda x: x <= net, start=attempt * 1000, **patch)
        genuine = TestMiner.hash_value(TestMiner.header(job, m.merkle_root(job, en2), nonce))
        if genuine > max(share_target_for(m.difficulty), net):
            break
    else:
        return Outcome(name, "abgelehnt", False, "uebersprungen: kein eindeutiger Fall gefunden (Netzwerk-Target zu weich)", {})
    resp = await m.submit(job.job_id, en2, job.ntime, nonce)
    ok = not m.accepted(resp)
    return Outcome(name, "abgelehnt (Daten stimmen nicht mit dem Job des Pools ueberein)", ok, _desc(resp),
                   {"nonce": f"{nonce:08x}", "hash_mit_veraenderten_daten": sha256d(hdr)[::-1].hex()})


async def sc_tampered_merkle(m: TestMiner) -> Outcome:
    bad_branch = [("00" * 32)] if not m.job.branch else [m.job.branch[0][:-2] + ("00" if m.job.branch[0][-2:] != "00" else "01")] + m.job.branch[1:]
    return await _sc_tampered(m, "tampered-merkle", {"branch": bad_branch})


async def sc_tampered_coinbase(m: TestMiner) -> Outcome:
    def patch(cb: bytes) -> bytes:                # ein Byte im Auszahlungsteil (letzte 20 Byte vor locktime) veraendern
        b = bytearray(cb)
        b[-10] ^= 0x01
        return bytes(b)
    return await _sc_tampered(m, "tampered-coinbase", {"coinbase_patch": patch})


async def sc_duplicate(m: TestMiner) -> Outcome:
    job = m.job
    net = job.network_target
    shr = share_target_for(m.difficulty)
    nonce, _, _ = m.search(job, m.en2_bytes(6), lambda x: net < x <= shr // 10 * 9) if shr > net else m.search(job, m.en2_bytes(6), lambda x: x <= net)
    a = await m.submit(job.job_id, m.en2_bytes(6), job.ntime, nonce)
    b = await m.submit(job.job_id, m.en2_bytes(6), job.ntime, nonce)
    ok = m.accepted(a) and not m.accepted(b) and m.err_code(b) == 22
    return Outcome("duplicate", "erster angenommen, zweiter abgelehnt (Fehler 22)", ok, f"erster {_desc(a)}, zweiter {_desc(b)}", {})


async def sc_unknown_job(m: TestMiner) -> Outcome:
    resp = await m.submit("deadbeef", m.en2_bytes(7), m.job.ntime, 1)
    ok = not m.accepted(resp) and m.err_code(resp) == 21
    return Outcome("unknown-job", "abgelehnt (Fehler 21)", ok, _desc(resp), {})


async def sc_bad_extranonce2(m: TestMiner) -> Outcome:
    job = m.job
    short = ("00" * max(1, m.en2size - 1))
    long_ = ("00" * (m.en2size + 1))
    rs = [await m.submit(job.job_id, x, job.ntime, 1) for x in (short, long_)]
    ok = all(not m.accepted(r) for r in rs)
    return Outcome("bad-extranonce2", "beide abgelehnt", ok, "; ".join(_desc(r) for r in rs), {})


async def sc_unauthorized(m: TestMiner) -> Outcome:
    resp = await m.submit(m.job.job_id, m.en2_bytes(8), m.job.ntime, 1, user="nie-autorisiert.worker9")
    ok = not m.accepted(resp)
    return Outcome("unauthorized", "abgelehnt (Fehler 24)", ok, _desc(resp), {})


async def sc_stale(m: TestMiner, wait: float = 30.0) -> Outcome:
    """Wartet auf einen neuen Job mit clean_jobs=true und reicht dann einen Share fuer den ALTEN Job ein. Braucht von aussen einen
    neuen Block bzw. eine neue Vorlage (im Regtest z. B. `generatetoaddress`)."""
    old = m.job
    net = old.network_target
    nonce, _, _ = m.search(old, m.en2_bytes(9), lambda x: x <= net)
    while not m.new_jobs.empty():                      # bereits eingetroffene Jobs (auch der erste) zaehlen nicht als "neu"
        m.new_jobs.get_nowait()
    try:
        new = await asyncio.wait_for(_next_clean(m, old), wait)
    except asyncio.TimeoutError:
        return Outcome("stale", "abgelehnt", False, f"uebersprungen: kein neuer Job mit clean_jobs in {wait:.0f} s (neuen Block ausloesen)", {})
    resp = await m.submit(old.job_id, m.en2_bytes(9), old.ntime, nonce)
    ok = not m.accepted(resp)
    return Outcome("stale", "abgelehnt (Job veraltet)", ok, _desc(resp), {"alter_job": old.job_id, "neuer_job": new.job_id})


async def _next_clean(m: TestMiner, old: Job) -> Job:
    while True:
        j = await m.new_jobs.get()
        if j.clean and j.job_id != old.job_id:
            return j


SCENARIOS = {
    "block": sc_block, "share": sc_share, "low-difficulty": sc_low_difficulty, "bad-nonce": sc_bad_nonce,
    "tampered-merkle": sc_tampered_merkle, "tampered-coinbase": sc_tampered_coinbase, "duplicate": sc_duplicate,
    "unknown-job": sc_unknown_job, "bad-extranonce2": sc_bad_extranonce2, "unauthorized": sc_unauthorized, "stale": sc_stale,
}


async def run_scenario(host: str, port: int, user: str, name: str, *, timeout: float = 10.0) -> Outcome:
    """Je Szenario eine frische Verbindung, damit sich Szenarien nicht beeinflussen."""
    m = TestMiner(host, port, user, timeout=timeout)
    try:
        await m.connect()
        return await SCENARIOS[name](m)
    except (MinerError, asyncio.TimeoutError, ConnectionError, OSError) as exc:
        return Outcome(name, "-", False, f"Fehler: {exc}")
    finally:
        await m.close()


async def mine_forever(host: str, port: int, user: str, *, blocks: int | None = None, timeout: float = 10.0, log=print) -> list[dict]:
    """Minen und jeden Treffer auf das Netzwerk-Target einreichen. Fuer den Test gegen einen echten Core im Regtest."""
    m = TestMiner(host, port, user, timeout=timeout)
    found: list[dict] = []
    await m.connect()
    try:
        counter = 0
        while blocks is None or len(found) < blocks:
            job = m.job
            counter += 1
            net = job.network_target
            en2 = m.en2_bytes(counter)
            try:
                nonce, hdr, _ = m.search(job, en2, lambda x: x <= net, limit=200_000)
            except MinerError:
                await asyncio.sleep(0.05)
                continue
            resp = await m.submit(job.job_id, en2, job.ntime, nonce)
            rec = {"job_id": job.job_id, "nonce": f"{nonce:08x}", "header": hdr.hex(), "hash": sha256d(hdr)[::-1].hex(),
                   "accepted": TestMiner.accepted(resp), "response": resp}
            found.append(rec)
            log(f"Treffer {len(found)}: {rec['hash']} -> {_desc(resp)}")
            await m.wait_job(newer_than=job) if TestMiner.accepted(resp) else None
    finally:
        await m.close()
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Stratum-V1-Testminer fuer eCash Solo Pool")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9877)
    ap.add_argument("--user", required=True, help="ADRESSE.workername")
    ap.add_argument("--scenario", default="all", help="Name, 'all' oder 'mine' (siehe Modul-Doku)")
    ap.add_argument("--blocks", type=int, default=1, help="bei 'mine': Anzahl Treffer (0 = unbegrenzt)")
    ap.add_argument("--json", action="store_true", help="Ergebnis als JSON")
    a = ap.parse_args(argv)
    if a.scenario == "mine":
        res = asyncio.run(mine_forever(a.host, a.port, a.user, blocks=a.blocks or None))
        if a.json:
            print(json.dumps(res, indent=1))
        return 0 if res and all(r["accepted"] for r in res) else 1
    names = list(SCENARIOS) if a.scenario == "all" else [a.scenario]
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        print("unbekanntes Szenario:", ", ".join(unknown), "| verfuegbar:", ", ".join(SCENARIOS), file=sys.stderr)
        return 2
    outcomes = [asyncio.run(run_scenario(a.host, a.port, a.user, n)) for n in names]
    if a.json:
        print(json.dumps([o.as_dict() for o in outcomes], indent=1))
    else:
        for o in outcomes:
            print(f"{'OK     ' if o.passed else 'FEHLER '}{o.scenario:18} erwartet: {o.expected} | erhalten: {o.observed}")
    return 0 if all(o.passed for o in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
