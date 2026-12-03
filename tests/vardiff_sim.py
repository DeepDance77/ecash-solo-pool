"""Test-Hilfe: simuliert einen Miner mit vorgegebener Hashrate gegen den VarDiffController
mit virtueller Uhr. Share-Ankuenfte: deterministisch (Erwartungswert) oder Poisson (gesetzter Seed)."""
import math
import random

from xecpool.vardiff import HASHES_PER_DIFF1, VarDiffController


def poisson(rng, lam):
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def simulate(config, hashrate_fn, duration, *, dt=0.5, seed=None, session_id="s1", worker="rig1", ip="10.0.0.5",
             controller=None, suggested=None, start_time=0.0):
    """-> (controller, changes[(t, old, new, reason)], difficulty_timeline[(t, diff)])"""
    ctl = controller or VarDiffController(config)
    rng = random.Random(seed) if seed is not None else None
    ctl.attach(session_id, worker, ip, start_time, suggested)
    changes, acc, t = [], 0.0, start_time
    end = start_time + duration
    while t < end:
        t += dt
        st = ctl.states[session_id]
        expected = hashrate_fn(t - start_time) * dt / (st.difficulty * HASHES_PER_DIFF1)
        if rng is None:
            acc += expected
            n, acc = int(acc), acc - int(acc)
        else:
            n = poisson(rng, expected)
        for i in range(n):
            ch = ctl.record_share(session_id, st.difficulty, t - dt + dt * (i + 1) / (n + 1))
            if ch:
                changes.append((t, ch.old, ch.new, ch.reason))
                st = ctl.states[session_id]
        for ch in ctl.tick(t):
            changes.append((t, ch.old, ch.new, ch.reason))
    return ctl, changes, ctl.states[session_id].difficulty


def ideal(config, hashrate):
    return hashrate * config.target_share_time / HASHES_PER_DIFF1


def quality(config, hashrate_fn, duration, *, seed=None, steady_from=1200.0, dt=0.5):
    """Kennzahlen im eingeschwungenen Zustand: Zeitanteil mit Share-Intervall in [Ziel/2, Ziel*2],
    Anzahl Anpassungen, Flip-Flops (Aenderung macht die vorherige rueckgaengig)."""
    ctl, changes, final = simulate(config, hashrate_fn, duration, seed=seed, dt=dt)
    timeline = [(0.0, config.clamp(config.start_difficulty))] + [(c[0], c[2]) for c in changes]
    good = total = 0.0
    t, idx, diff = steady_from, 0, timeline[0][1]
    while idx + 1 < len(timeline) and timeline[idx + 1][0] <= t:
        idx += 1
    while t < duration:
        while idx + 1 < len(timeline) and timeline[idx + 1][0] <= t:
            idx += 1
        diff = timeline[idx][1]
        interval = diff * 2 ** 32 / hashrate_fn(t)
        good += dt if config.target_share_time / 2 <= interval <= config.target_share_time * 2 else 0
        total += dt
        t += dt
    late = [c for c in changes if c[0] > steady_from]
    flips = sum(1 for a, b in zip(changes, changes[1:]) if abs(a[1] - b[2]) < 1e-9 and abs(a[2] - b[1]) < 1e-9)
    return {"in_band": good / total if total else 0.0, "changes_late": len(late), "flips": flips, "final": final}
