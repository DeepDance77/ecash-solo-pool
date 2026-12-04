"""Variable Difficulty je Miner (Phase 9).

Drei Werte bleiben getrennt (Auftragsabschnitt 8):
  A. eCash-Netzwerk-Difficulty  (aus bits der Vorlage, wird hier NIE veraendert)
  B. Pool-Share-Difficulty         (Einstellungen: Start, Minimum, Maximum, Modus)
  C. Share-Difficulty je Miner     (hier berechnet, pro Verbindung individuell)
Die Share-Difficulty beeinflusst nie, ob ein Block gefunden wird (siehe shares.py).

Verfahren (stabil, ohne Schwingen):
- Hashrate je Miner aus den GUTGESCHRIEBENEN Shares: H = Summe(Difficulty) * 2^32 / Zeit.
- Zielwert: D = H * Zielzeit / 2^32, so dass im Mittel ein Share pro Zielzeit eintrifft.
- Gleitender Mittelwert der Hashrate (ema_alpha), Hysterese (variance), Schrittbegrenzung
  (max_step), Rundung auf Zweierpotenz, Grenzen min/max sowie technische Grenzen.
- Ausreisser: Bei einer Share-Flut wird frueher angepasst (Burst), bei zu wenigen Shares darf
  die Difficulty nur sinken.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

log = logging.getLogger("xecpool.vardiff")

HASHES_PER_DIFF1 = 2 ** 32
TECH_MIN_DIFFICULTY = 1e-10          # kleinster zulaessiger Wert (praktisch sinnvoll ab ca. 0,001)
TECH_MAX_DIFFICULTY = float(2 ** 53)  # groesste exakt als JSON-Zahl/double darstellbare ganze Zahl
BURST_MIN_SHARES = 8
BURST_MIN_SECONDS = 1.0
BURST_SIGNIFICANCE = 0.001            # Poisson-Wahrscheinlichkeit, unter der eine Share-Flut als belegt gilt
MODERATE_STEP = 2.0                   # Abweichungen bis zu diesem Faktor brauchen zwei Messfenster in gleicher Richtung
MAX_LOOKS = 2                         # Messzeitpunkte je Fenster: 1x, 2x, 4x retarget_interval (4x = laengstes Fenster)
LOW_SHARES_SIGNIFICANCE = 0.001       # Poisson-Wahrscheinlichkeit, ab der "zu wenige Shares" als belegt gilt
JUMP_SIGNIFICANCE = 0.001             # Poisson-Wahrscheinlichkeit, unter der eine Abweichung vom Mittelwert als Hashrate-Sprung gilt
REMEMBER_SECONDS = 3600.0
REMEMBER_MAX = 512

_KEYS = ("mode", "start_difficulty", "min_difficulty", "max_difficulty", "target_share_time",
         "retarget_interval", "max_step", "variance", "min_shares", "ema_alpha", "round_power_of_two",
         "honor_suggested")


def _num(name: str, v: Any, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{name} must be a finite number")
    if not lo <= v <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return float(v)


@dataclass(frozen=True)
class VarDiffConfig:
    mode: str = "auto"                       # "fixed" | "auto"
    start_difficulty: float = 256.0
    min_difficulty: float = 1.0
    max_difficulty: float | None = 1_000_000.0   # None = vom Betreiber unbegrenzt (technische Grenze bleibt)
    target_share_time: float = 15.0          # Sekunden je Share
    retarget_interval: float = 60.0          # Sekunden zwischen Anpassungen
    max_step: float = 4.0                    # maximaler Faktor je Schritt (rauf wie runter)
    variance: float = 0.40                   # Hysterese: Abweichungen darunter werden ignoriert (gemessen: 0,4 schwingt deutlich weniger als 0,3)
    min_shares: int = 8                      # so viele Shares braucht eine normale Anpassung (Rauschen ~ 1/Wurzel n)
    ema_alpha: float = 0.3                   # Gewicht der neuen Messung im Hashrate-Mittelwert
    round_power_of_two: bool = True
    honor_suggested: bool = True             # mining.suggest_difficulty als Startwert (nur im Auto-Modus)

    @property
    def effective_max(self) -> float:
        return TECH_MAX_DIFFICULTY if self.max_difficulty is None else min(self.max_difficulty, TECH_MAX_DIFFICULTY)

    def validate(self) -> "VarDiffConfig":
        if self.mode not in ("fixed", "auto"):
            raise ValueError("mode must be 'fixed' or 'auto'")
        _num("start_difficulty", self.start_difficulty, TECH_MIN_DIFFICULTY, TECH_MAX_DIFFICULTY)
        _num("min_difficulty", self.min_difficulty, TECH_MIN_DIFFICULTY, TECH_MAX_DIFFICULTY)
        if self.max_difficulty is not None:
            _num("max_difficulty", self.max_difficulty, TECH_MIN_DIFFICULTY, TECH_MAX_DIFFICULTY)
            if self.max_difficulty < self.min_difficulty:
                raise ValueError("max_difficulty must not be below min_difficulty")
        if not self.min_difficulty <= self.start_difficulty <= self.effective_max:
            raise ValueError("start_difficulty must lie between min_difficulty and max_difficulty")
        _num("target_share_time", self.target_share_time, 1, 300)
        _num("retarget_interval", self.retarget_interval, 5, 3600)
        _num("max_step", self.max_step, 1.1, 1024)
        _num("variance", self.variance, 0, 0.9)
        _num("ema_alpha", self.ema_alpha, 0.05, 1)
        if isinstance(self.min_shares, bool) or not isinstance(self.min_shares, int) or not 1 <= self.min_shares <= 100:
            raise ValueError("min_shares must be an integer between 1 and 100")
        for flag in ("round_power_of_two", "honor_suggested"):
            if not isinstance(getattr(self, flag), bool):
                raise ValueError(f"{flag} must be true or false")
        return self

    def clamp(self, difficulty: float) -> float:
        return min(max(difficulty, self.min_difficulty, TECH_MIN_DIFFICULTY), self.effective_max)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "VarDiffConfig":
        if not isinstance(data, dict):
            raise ValueError("config must be an object")
        unknown = set(data) - set(_KEYS)
        if unknown:
            raise ValueError(f"unknown settings: {sorted(unknown)}")
        return cls(**data).validate()


@dataclass
class VarDiffState:
    session_id: str
    worker: str
    ip: str
    difficulty: float
    window_start: float
    last_change: float
    window_sum: float = 0.0
    window_count: int = 0
    looks: int = 0                  # wie oft in diesem Fenster ohne Entscheidung geprueft wurde
    pending: int = 0                # +1/-1: letztes Fenster wollte hoeher/tiefer (Bestaetigung noetig), 0 = nichts offen
    hashrate_ema: float | None = None
    changes: int = 0
    total_shares: int = 0


@dataclass(frozen=True)
class Change:
    session_id: str
    old: float
    new: float
    reason: str             # retarget | burst | idle | config
    hashrate: float | None


def poisson_sf(k: int, lam: float) -> float:
    """P(K >= k) fuer eine Poisson-Verteilung (Ueberlebensfunktion)."""
    return 1.0 if k <= 0 else max(0.0, 1.0 - poisson_cdf(k - 1, lam))


def poisson_cdf(k: int, lam: float) -> float:
    """P(K <= k) fuer eine Poisson-Verteilung mit Erwartungswert lam."""
    if lam <= 0:
        return 1.0
    term = total = math.exp(-lam)
    for i in range(1, k + 1):
        term *= lam / i
        total += term
    return min(total, 1.0)


class VarDiffController:
    """Reine Logik, ohne Netzwerk. Zeit wird immer von aussen uebergeben."""

    def __init__(self, config: VarDiffConfig | None = None):
        self.config = (config or VarDiffConfig()).validate()
        self.states: dict[str, VarDiffState] = {}
        self._remembered: OrderedDict[tuple[str, str], tuple[float, float]] = OrderedDict()

    # -- Lebenszyklus ------------------------------------------------------
    def attach(self, session_id: str, worker: str, ip: str, now: float, suggested: float | None = None) -> float:
        cfg = self.config
        if cfg.mode == "fixed":
            diff, why = cfg.clamp(cfg.start_difficulty), "fixed"
        else:
            diff, why = cfg.clamp(cfg.start_difficulty), "start"
            mem = self._remembered.get((ip, worker))
            if mem and now - mem[1] <= REMEMBER_SECONDS:
                diff, why = cfg.clamp(mem[0]), "remembered"
            elif suggested and cfg.honor_suggested and math.isfinite(suggested) and suggested > 0:
                diff, why = cfg.clamp(suggested), "suggested"
        self.states[session_id] = VarDiffState(session_id, worker, ip, diff, window_start=now, last_change=now)
        log.debug("vardiff attach %s %s -> %s (%s)", session_id, worker, diff, why)
        return diff

    def detach(self, session_id: str, now: float) -> None:
        st = self.states.pop(session_id, None)
        if st and self.config.mode == "auto" and st.total_shares >= self.config.min_shares:
            self._remembered[(st.ip, st.worker)] = (st.difficulty, now)
            self._remembered.move_to_end((st.ip, st.worker))
            while len(self._remembered) > REMEMBER_MAX:
                self._remembered.popitem(last=False)

    # -- Messung und Entscheidung --------------------------------------------
    def record_share(self, session_id: str, credited_difficulty: float, now: float) -> Change | None:
        st = self.states.get(session_id)
        if st is None or not credited_difficulty or credited_difficulty <= 0:
            return None
        st.window_sum += credited_difficulty
        st.window_count += 1
        st.total_shares += 1
        if self.config.mode != "auto":
            return None
        elapsed = now - st.window_start
        if st.window_count >= BURST_MIN_SHARES and elapsed >= BURST_MIN_SECONDS:
            # Share-Flut nur bei statistischem Beleg: so viele Shares waeren bei idealer Difficulty
            # (erwartet = Zeit / Zielzeit) hoechstens mit Wahrscheinlichkeit 0,1 % zu sehen.
            if poisson_sf(st.window_count, elapsed / self.config.target_share_time) < BURST_SIGNIFICANCE:
                return self._evaluate(st, now, burst=True)
        return None

    def tick(self, now: float) -> list[Change]:
        if self.config.mode != "auto":
            return []
        out = []
        for st in list(self.states.values()):
            if now - st.window_start >= self.config.retarget_interval:
                ch = self._evaluate(st, now, burst=False)
                if ch:
                    out.append(ch)
        return out

    def hashrate(self, session_id: str) -> float | None:
        st = self.states.get(session_id)
        return None if st is None else st.hashrate_ema

    def _reset_window(self, st: VarDiffState, now: float) -> None:
        st.window_start, st.window_sum, st.window_count, st.looks = now, 0.0, 0, 0

    def _evaluate(self, st: VarDiffState, now: float, *, burst: bool) -> Change | None:
        """Entscheidet ueber eine Anpassung. Statistik: n Shares haben ca. 1/Wurzel(n) Rauschen.

        - Normalfall: erst entscheiden, wenn min_shares Shares vorliegen (und das Intervall um ist).
        - Zu wenige Shares: nur entscheiden, wenn das statistisch belegt ist (Poisson-Wahrscheinlichkeit
          fuer so wenige Shares unter 0,5 %) oder das laengste Fenster erreicht ist. Dann darf die
          Difficulty nur SINKEN. Sonst wird das Fenster verlaengert statt auf Rauschen zu reagieren.
        - Der Hashrate-Mittelwert wird nur bei einem STATISTISCH BELEGTEN Sprung (Poisson-Wahrscheinlichkeit
          der beobachteten Share-Zahl unter 0,1 % bei dem vom Mittelwert erwarteten Wert) durch die neue
          Messung ersetzt. Eine einzelne Gluecksstraehne waere sonst ein Fehlalarm und der Mittelwert
          bliebe lange ueberhoeht.
        """
        cfg = self.config
        elapsed = now - st.window_start
        if elapsed <= 0:
            return None
        k = st.window_count
        enough = k >= cfg.min_shares
        if not burst:
            # Feste Messzeitpunkte (1x, 2x, 4x Intervall): wiederholtes Pruefen waehrend das Fenster waechst
            # wuerde die Fehlalarmrate vervielfachen.
            if elapsed < cfg.retarget_interval * (2 ** st.looks):
                return None
            expected = elapsed / cfg.target_share_time   # so viele Shares waeren bei idealer Difficulty zu erwarten
            strong_low = poisson_cdf(k, expected) < LOW_SHARES_SIGNIFICANCE
            if not enough and not strong_low and st.looks < MAX_LOOKS:
                st.looks += 1
                return None   # Fenster verlaengern
        inst = st.window_sum * HASHES_PER_DIFF1 / elapsed

        if enough or burst:
            ema = st.hashrate_ema
            jump = False
            if ema is not None and ema > 0 and not burst:
                lam = ema * elapsed / (st.difficulty * HASHES_PER_DIFF1)   # bei diesem Mittelwert erwartete Shares
                jump = (poisson_sf(k, lam) if k > lam else poisson_cdf(k, lam)) < JUMP_SIGNIFICANCE
            hr = inst if (ema is None or burst or jump) else cfg.ema_alpha * inst + (1 - cfg.ema_alpha) * ema
            st.hashrate_ema = hr
            ratio = hr * cfg.target_share_time / HASHES_PER_DIFF1 / st.difficulty
            if abs(ratio - 1.0) <= cfg.variance:
                st.pending = 0
                self._reset_window(st, now)
                return None
            direction = 1 if ratio > 1 else -1
            if not burst and 1.0 / MODERATE_STEP < ratio < MODERATE_STEP and st.pending != direction:
                st.pending = direction     # moderate Abweichung: erst bestaetigen lassen (Rauschen)
                self._reset_window(st, now)
                return None
            reason = "burst" if burst else "retarget"
        else:
            # zu wenige Shares: nur Senken, mit vorsichtiger Schaetzung (ein zusaetzlicher Share zur Stichprobe,
            # sonst schliesst man aus 0-2 Shares zu hart). Die Messung ersetzt den veralteten Mittelwert.
            inst = (st.window_sum + st.difficulty) * HASHES_PER_DIFF1 / elapsed
            ema = st.hashrate_ema
            # belegte Knappheit: Messung ersetzt den Mittelwert; schwache Evidenz (nur laengstes Fenster): mischen
            hr = inst if (ema is None or strong_low) else cfg.ema_alpha * inst + (1 - cfg.ema_alpha) * ema
            st.hashrate_ema = hr
            ratio = hr * cfg.target_share_time / HASHES_PER_DIFF1 / st.difficulty
            if ratio >= 1.0 - cfg.variance:
                self._reset_window(st, now)
                return None
            reason = "idle"

        ratio = min(max(ratio, 1.0 / cfg.max_step), cfg.max_step)
        new = st.difficulty * ratio
        if cfg.round_power_of_two:
            new = 2.0 ** round(math.log2(new))
        new = cfg.clamp(new)
        if abs(new / st.difficulty - 1.0) < 0.001:
            self._reset_window(st, now)
            return None
        old, st.difficulty = st.difficulty, new
        st.changes += 1
        st.last_change = now
        st.pending = 0
        self._reset_window(st, now)
        return Change(st.session_id, old, new, reason, st.hashrate_ema)

    # -- Einstellungen zur Laufzeit ------------------------------------------
    def update_config(self, config: VarDiffConfig, now: float) -> list[Change]:
        self.config = config.validate()
        out = []
        for st in self.states.values():
            target = (self.config.clamp(self.config.start_difficulty) if self.config.mode == "fixed"
                      else self.config.clamp(st.difficulty))
            if target != st.difficulty:
                old, st.difficulty = st.difficulty, target
                st.last_change = now
                st.changes += 1
                self._reset_window(st, now)
                out.append(Change(st.session_id, old, target, "config", st.hashrate_ema))
        return out


class VarDiffManager:
    """Verbindet Regler und Stratum-Server: setzt die Difficulty je Miner, nur fuer diesen Miner."""

    def __init__(self, server: Any, controller: VarDiffController, *, tick_interval: float = 5.0,
                 clock: Callable[[], float] = time.time):
        self.server, self.controller = server, controller
        self.tick_interval, self._clock = tick_interval, clock
        self._task: asyncio.Task | None = None
        self._pending: set[asyncio.Task] = set()
        server.difficulty_policy = self

    # -- vom Server aufgerufen ---------------------------------------------
    def initial_difficulty(self, session: Any) -> float:
        worker = next(iter(session.workers), "default")
        return self.controller.attach(session.session_id, worker, session.peer_ip, self._clock(),
                                      session.suggested_difficulty)

    def session_closed(self, session: Any) -> None:
        self.controller.detach(session.session_id, self._clock())

    # -- als ShareValidator.on_share verwenden ---------------------------------
    def on_share(self, record: Any) -> None:
        if record.status not in ("accepted", "block_candidate") or not record.credited_difficulty:
            return
        ch = self.controller.record_share(record.session, record.credited_difficulty, self._clock())
        if ch:
            self._schedule(ch)

    def _schedule(self, change: Change) -> None:
        task = asyncio.ensure_future(self.apply(change))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def apply(self, change: Change) -> None:
        s = self.server.sessions.get(change.session_id)
        if s is None or s.closed:
            return
        await self.server.set_session_difficulty(s, change.new, change.reason, old=change.old,
                                                 hashrate=change.hashrate)

    async def tick(self) -> None:
        for ch in self.controller.tick(self._clock()):
            await self.apply(ch)

    async def wait_idle(self) -> None:
        while self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=True)

    async def update_config(self, config: VarDiffConfig) -> None:
        for ch in self.controller.update_config(config, self._clock()):
            await self.apply(ch)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.tick_interval)
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - der Regler darf den Server nie beenden
                log.exception("vardiff tick failed")
