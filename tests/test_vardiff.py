import math
import statistics
import unittest

from xecpool.vardiff import (HASHES_PER_DIFF1, TECH_MAX_DIFFICULTY, TECH_MIN_DIFFICULTY, VarDiffConfig,
                             VarDiffController, poisson_cdf, poisson_sf)
from vardiff_sim import ideal, quality, simulate

UNLIMITED = dict(max_difficulty=None)


class PoissonTest(unittest.TestCase):
    def test_known_values(self):
        self.assertAlmostEqual(poisson_cdf(0, 4), math.exp(-4), places=12)
        self.assertAlmostEqual(poisson_cdf(2, 3), math.exp(-3) * (1 + 3 + 4.5), places=12)
        self.assertAlmostEqual(poisson_cdf(100, 3), 1.0, places=12)
        self.assertEqual(poisson_cdf(5, 0), 1.0)

    def test_sf_is_complement(self):
        for k, lam in ((1, 4), (8, 3.24), (27, 2.7), (3, 10)):
            self.assertAlmostEqual(poisson_sf(k, lam) + poisson_cdf(k - 1, lam), 1.0, places=12)
        self.assertEqual(poisson_sf(0, 5), 1.0)

    def test_statistics_behind_the_defaults(self):
        self.assertLess(poisson_sf(8, 3.24), 0.05)          # 8 Shares bei 3,2 erwarteten: selten, aber kein Beleg
        self.assertGreater(poisson_sf(8, 3.24), 0.001)
        self.assertLess(poisson_sf(27, 2.7), 1e-6)          # 10x schneller: klarer Beleg


class ConfigTest(unittest.TestCase):
    def test_defaults_are_valid_and_match_spec_example_ranges(self):
        c = VarDiffConfig().validate()
        self.assertEqual((c.mode, c.start_difficulty, c.min_difficulty, c.target_share_time, c.retarget_interval),
                         ("auto", 256.0, 1.0, 15.0, 60.0))
        self.assertEqual(c.effective_max, 1_000_000.0)

    def test_unlimited_maximum(self):
        c = VarDiffConfig(max_difficulty=None).validate()
        self.assertEqual(c.effective_max, TECH_MAX_DIFFICULTY)
        self.assertEqual(c.clamp(1e30), TECH_MAX_DIFFICULTY)
        self.assertEqual(c.clamp(0.001), 1.0)

    def test_roundtrip(self):
        c = VarDiffConfig(mode="fixed", start_difficulty=512, max_difficulty=None, variance=0.2)
        self.assertEqual(VarDiffConfig.from_dict(c.to_dict()), c)

    def test_invalid_values_rejected(self):
        bad = [dict(mode="turbo"), dict(start_difficulty=0), dict(start_difficulty=-1), dict(start_difficulty=1e300),
               dict(start_difficulty=float("nan")), dict(start_difficulty="256"), dict(start_difficulty=True),
               dict(min_difficulty=0), dict(max_difficulty=0.5, min_difficulty=1.0),
               dict(start_difficulty=0.5, min_difficulty=1.0), dict(start_difficulty=2e6, max_difficulty=1e6),
               dict(target_share_time=0), dict(target_share_time=301), dict(retarget_interval=1),
               dict(retarget_interval=4000), dict(max_step=1.0), dict(max_step=5000), dict(variance=-0.1),
               dict(variance=0.95), dict(min_shares=0), dict(min_shares=2.5), dict(min_shares=True),
               dict(ema_alpha=0), dict(ema_alpha=1.5), dict(round_power_of_two="yes"), dict(honor_suggested=1)]
        for kw in bad:
            with self.assertRaises(ValueError, msg=kw):
                VarDiffConfig(**kw).validate()

    def test_from_dict_rejects_unknown_keys_and_non_dicts(self):
        with self.assertRaises(ValueError):
            VarDiffConfig.from_dict({"mode": "auto", "turbo": 1})
        with self.assertRaises(ValueError):
            VarDiffConfig.from_dict([1, 2])

    def test_max_may_equal_min_and_start(self):
        VarDiffConfig(start_difficulty=64, min_difficulty=64, max_difficulty=64).validate()


class FixedModeTest(unittest.TestCase):
    def test_fixed_never_changes(self):
        ctl = VarDiffController(VarDiffConfig(mode="fixed", start_difficulty=128, min_difficulty=1))
        self.assertEqual(ctl.attach("s", "w", "ip", 0, suggested=9999), 128)     # Vorschlag wird ignoriert
        for i in range(2000):
            self.assertIsNone(ctl.record_share("s", 128, i * 0.01))
        self.assertEqual(ctl.tick(1000), [])
        self.assertEqual(ctl.states["s"].difficulty, 128)

    def test_fixed_respects_bounds(self):
        ctl = VarDiffController(VarDiffConfig(mode="fixed", start_difficulty=100, min_difficulty=100, max_difficulty=100))
        self.assertEqual(ctl.attach("s", "w", "ip", 0), 100)


class StartDifficultyTest(unittest.TestCase):
    def test_start_value(self):
        self.assertEqual(VarDiffController(VarDiffConfig()).attach("s", "w", "ip", 0), 256)

    def test_suggested_difficulty_is_honored_and_clamped(self):
        cfg = VarDiffConfig(min_difficulty=16, max_difficulty=4096, start_difficulty=256)
        for sugg, expected in ((1024, 1024), (1, 16), (1e9, 4096)):
            ctl = VarDiffController(cfg)
            self.assertEqual(ctl.attach("s", "w", "ip", 0, suggested=sugg), expected)

    def test_suggested_can_be_disabled_and_garbage_ignored(self):
        self.assertEqual(VarDiffController(VarDiffConfig(honor_suggested=False)).attach("s", "w", "ip", 0, 1024), 256)
        for junk in (0, -5, float("nan"), float("inf"), None):
            self.assertEqual(VarDiffController(VarDiffConfig()).attach("s", "w", "ip", 0, junk), 256, junk)

    def test_reconnect_remembers_difficulty_per_ip_and_worker(self):
        ctl = VarDiffController(VarDiffConfig(**UNLIMITED))
        ctl.attach("a", "rig1", "10.0.0.5", 0)
        ctl.states["a"].difficulty = 4096
        ctl.states["a"].total_shares = 50
        ctl.detach("a", 100)
        self.assertEqual(ctl.attach("b", "rig1", "10.0.0.5", 200), 4096)             # gleicher Miner
        self.assertEqual(ctl.attach("c", "rig2", "10.0.0.5", 200), 256)              # anderer Worker
        self.assertEqual(ctl.attach("d", "rig1", "10.0.0.6", 200), 256)              # andere IP

    def test_remembered_value_expires_and_needs_real_data(self):
        ctl = VarDiffController(VarDiffConfig(**UNLIMITED))
        ctl.attach("a", "rig1", "ip", 0)
        ctl.states["a"].difficulty, ctl.states["a"].total_shares = 4096, 50
        ctl.detach("a", 0)
        self.assertEqual(ctl.attach("b", "rig1", "ip", 3601), 256)                   # abgelaufen
        ctl.attach("x", "rig9", "ip", 0)
        ctl.states["x"].difficulty = 4096                                            # nie Shares geliefert
        ctl.detach("x", 0)
        self.assertEqual(ctl.attach("y", "rig9", "ip", 10), 256)

    def test_remembered_beats_suggested_and_memory_is_bounded(self):
        ctl = VarDiffController(VarDiffConfig(**UNLIMITED))
        ctl.attach("a", "w", "ip", 0)
        ctl.states["a"].difficulty, ctl.states["a"].total_shares = 2048, 50
        ctl.detach("a", 0)
        self.assertEqual(ctl.attach("b", "w", "ip", 1, suggested=64), 2048)
        for i in range(700):
            ctl.attach(f"s{i}", f"w{i}", "ip", 0)
            ctl.states[f"s{i}"].total_shares = 50
            ctl.detach(f"s{i}", 0)
        self.assertLessEqual(len(ctl._remembered), 512)


class ConvergenceTest(unittest.TestCase):
    """Deterministische Share-Ankuenfte (Erwartungswert): exaktes, reproduzierbares Verhalten."""

    def test_converges_to_target_for_typical_devices(self):
        cfg = VarDiffConfig(**UNLIMITED)
        for hr in (10e9, 1e12, 100e12, 335e12):
            ctl, changes, final = simulate(cfg, lambda t, hr=hr: hr, 3600, dt=1.0)
            interval = final * HASHES_PER_DIFF1 / hr
            self.assertTrue(cfg.target_share_time / 2 <= interval <= cfg.target_share_time * 2, (hr, final, interval))
            # Kein Schwingen: die Difficulty bewegt sich monoton auf den Zielwert zu (keine Richtungsumkehr)
            directions = [1 if c[2] > c[1] else -1 for c in changes]
            self.assertTrue(all(a == b for a, b in zip(directions, directions[1:])), (hr, changes))
            self.assertEqual([c for c in changes if c[0] > 2400], [], hr)           # langsame Geraete schwingen bis ca. 30 min ein

    def test_ramp_up_is_fast_for_a_very_fast_miner(self):
        cfg = VarDiffConfig(**UNLIMITED)
        ctl, changes, final = simulate(cfg, lambda t: 335e12, 120, dt=0.25)
        self.assertGreaterEqual(final, ideal(cfg, 335e12) / 2)
        self.assertTrue(all(c[3] == "burst" for c in changes[:3]), changes[:3])
        self.assertLess(changes[-1][0], 60)                                          # in unter einer Minute am Ziel

    def test_rise_in_hashrate_is_followed_within_two_minutes(self):
        cfg = VarDiffConfig(**UNLIMITED)
        f = lambda t: 1e11 if t < 900 else 1e12
        ctl, changes, final = simulate(cfg, f, 1500, dt=1.0)
        after = [c for c in changes if c[0] > 900]
        self.assertTrue(after and after[0][0] - 900 < 30 and after[0][3] == "burst", after[:2])
        band = (cfg.target_share_time / 2, cfg.target_share_time * 2)
        self.assertTrue(band[0] <= final * HASHES_PER_DIFF1 / 1e12 <= band[1])
        self.assertLess(max(c[0] for c in after) - 900, 120)

    def test_drop_in_hashrate_is_followed_but_slower(self):
        cfg = VarDiffConfig(**UNLIMITED)
        f = lambda t: 1e12 if t < 900 else 1e11
        ctl, changes, final = simulate(cfg, f, 3000, dt=1.0)
        band = (cfg.target_share_time / 2, cfg.target_share_time * 2)
        self.assertTrue(band[0] <= final * HASHES_PER_DIFF1 / 1e11 <= band[1], final)
        self.assertTrue(all(c[3] == "idle" for c in changes if c[0] > 900))
        self.assertLess(max(c[0] for c in changes) - 900, 1100)                      # gemessen: ca. 830 s

    def test_every_step_respects_max_step_and_bounds(self):
        cfg = VarDiffConfig(max_step=2.0, min_difficulty=8, max_difficulty=100_000)
        f = lambda t: [1e10, 1e13, 1e9, 5e12][min(int(t // 600), 3)]
        ctl, changes, final = simulate(cfg, f, 2400, dt=1.0)
        self.assertTrue(changes)
        for _, old, new, _ in changes:
            self.assertLessEqual(max(new / old, old / new), 2.0 + 1e-9)
            self.assertTrue(8 <= new <= 100_000)

    def test_stays_within_user_limits(self):
        cfg = VarDiffConfig(start_difficulty=1000, min_difficulty=500, max_difficulty=2000)
        for hr in (1e9, 1e14):
            ctl, changes, final = simulate(cfg, lambda t, hr=hr: hr, 1800, dt=1.0)
            self.assertTrue(500 <= final <= 2000)
            self.assertTrue(all(500 <= c[2] <= 2000 for c in changes))

    def test_capped_maximum_is_reached_and_held(self):
        cfg = VarDiffConfig(max_difficulty=1_000_000)
        ctl, changes, final = simulate(cfg, lambda t: 335e12, 600, dt=0.25)
        self.assertEqual(final, 1_000_000)           # S21-Klasse wuerde ~1,17 Mio brauchen, Betreiber begrenzt auf 1 Mio

    def test_without_maximum_exceeds_one_million(self):
        cfg = VarDiffConfig(**UNLIMITED)
        ctl, changes, final = simulate(cfg, lambda t: 335e12, 600, dt=0.25)
        self.assertGreater(final, 1_000_000)

    def test_zero_shares_lower_difficulty_stepwise_to_the_minimum_never_below(self):
        cfg = VarDiffConfig(start_difficulty=4096, min_difficulty=64, max_difficulty=None)
        ctl = VarDiffController(cfg)
        ctl.attach("s", "w", "ip", 0)
        seen, t = [], 0.0
        while t < 20000:
            t += 5
            for ch in ctl.tick(t):
                seen.append(ch.new)
                self.assertEqual(ch.reason, "idle")
        self.assertEqual(ctl.states["s"].difficulty, 64)
        self.assertTrue(all(a > b for a, b in zip(seen, seen[1:])))
        self.assertTrue(all(x >= 64 for x in seen))

    def test_rounding_to_power_of_two_can_be_disabled(self):
        cfg = VarDiffConfig(round_power_of_two=False, **UNLIMITED)
        ctl, changes, final = simulate(cfg, lambda t: 3e12, 1200, dt=1.0)
        self.assertTrue(any(abs(math.log2(c[2]) - round(math.log2(c[2]))) > 1e-6 for c in changes))
        pow2 = simulate(VarDiffConfig(**UNLIMITED), lambda t: 3e12, 1200, dt=1.0)[1]
        self.assertTrue(all(abs(math.log2(c[2]) - round(math.log2(c[2]))) < 1e-9 for c in pow2))

    def test_hysteresis_ignores_small_deviations(self):
        cfg = VarDiffConfig(**UNLIMITED)
        ideal_d = 1024.0
        hr = ideal_d * HASHES_PER_DIFF1 / cfg.target_share_time * 1.2        # 20 % schneller als ideal
        ctl = VarDiffController(VarDiffConfig(start_difficulty=ideal_d, **UNLIMITED))
        ctl, changes, final = simulate(cfg, lambda t: hr, 1800, dt=1.0, controller=ctl)
        self.assertEqual(changes, [])
        self.assertEqual(final, ideal_d)

    def test_hashrate_estimate_is_close_to_truth(self):
        cfg = VarDiffConfig(**UNLIMITED)
        ctl, changes, final = simulate(cfg, lambda t: 1e12, 1800, dt=1.0)
        est = ctl.hashrate("s1")
        self.assertTrue(0.7e12 <= est <= 1.4e12, est)
        self.assertIsNone(ctl.hashrate("nope"))


class IndependenceTest(unittest.TestCase):
    def test_each_session_gets_its_own_difficulty(self):
        cfg = VarDiffConfig(**UNLIMITED)
        ctl = VarDiffController(cfg)
        rates = {"slow": 10e9, "mid": 1e12, "fast": 100e12}
        for sid in rates:
            ctl.attach(sid, sid, "ip", 0)
        acc = {sid: 0.0 for sid in rates}
        t = 0.0
        while t < 2400:
            t += 0.5
            for sid, hr in rates.items():
                d = ctl.states[sid].difficulty
                acc[sid] += hr * 0.5 / (d * HASHES_PER_DIFF1)
                n, acc[sid] = int(acc[sid]), acc[sid] - int(acc[sid])
                for i in range(n):
                    ctl.record_share(sid, d, t - 0.5 + 0.5 * (i + 1) / (n + 1))
            ctl.tick(t)
        d = {sid: ctl.states[sid].difficulty for sid in rates}
        self.assertLess(d["slow"], d["mid"] / 10)
        self.assertLess(d["mid"], d["fast"] / 10)
        for sid, hr in rates.items():
            interval = d[sid] * HASHES_PER_DIFF1 / hr
            self.assertTrue(7.5 <= interval <= 30, (sid, d[sid], interval))

    def test_changing_one_session_does_not_touch_another(self):
        ctl = VarDiffController(VarDiffConfig(**UNLIMITED))
        ctl.attach("a", "w", "ip", 0)
        ctl.attach("b", "w", "ip2", 0)
        before = ctl.states["b"].difficulty
        for i in range(200):
            ctl.record_share("a", 256, i * 0.05)
        self.assertNotEqual(ctl.states["a"].difficulty, 256)
        self.assertEqual(ctl.states["b"].difficulty, before)
        self.assertEqual(ctl.states["b"].window_count, 0)

    def test_unknown_sessions_and_bad_credit_are_ignored(self):
        ctl = VarDiffController(VarDiffConfig())
        self.assertIsNone(ctl.record_share("ghost", 10, 0))
        ctl.attach("s", "w", "ip", 0)
        for bad in (0, -1, None):
            self.assertIsNone(ctl.record_share("s", bad, 1))
        self.assertEqual(ctl.states["s"].window_count, 0)


class TechnicalLimitsTest(unittest.TestCase):
    def test_hard_cap_when_unlimited(self):
        ctl = VarDiffController(VarDiffConfig(start_difficulty=2.0 ** 52, **UNLIMITED))
        ctl.attach("s", "w", "ip", 0)
        st = ctl.states["s"]
        st.window_count, st.window_sum = 5000, 5000 * 2.0 ** 52          # absurd schnelle Hardware
        ch = ctl.tick(60)
        self.assertEqual(ch[0].new, TECH_MAX_DIFFICULTY)
        st.window_count, st.window_sum, st.window_start = 5000, 5000 * 2.0 ** 53, 60
        self.assertEqual(ctl.tick(120), [])                                 # bleibt am Deckel

    def test_floor_is_technical_minimum(self):
        ctl = VarDiffController(VarDiffConfig(start_difficulty=1e-10, min_difficulty=1e-10, max_difficulty=None))
        ctl.attach("s", "w", "ip", 0)
        for t in range(5, 5000, 5):
            ctl.tick(t)
        self.assertGreaterEqual(ctl.states["s"].difficulty, TECH_MIN_DIFFICULTY)


class UpdateConfigTest(unittest.TestCase):
    def test_new_limits_apply_immediately_to_running_sessions(self):
        ctl = VarDiffController(VarDiffConfig(start_difficulty=256, **UNLIMITED))
        ctl.attach("a", "w", "ip", 0)
        ctl.states["a"].difficulty = 100_000
        changes = ctl.update_config(VarDiffConfig(start_difficulty=256, max_difficulty=50_000), 10)
        self.assertEqual([(c.new, c.reason) for c in changes], [(50_000.0, "config")])
        self.assertEqual(ctl.update_config(VarDiffConfig(start_difficulty=256, max_difficulty=50_000), 11), [])

    def test_switching_to_fixed_resets_everyone_to_start(self):
        ctl = VarDiffController(VarDiffConfig(**UNLIMITED))
        for sid in "ab":
            ctl.attach(sid, sid, "ip", 0)
            ctl.states[sid].difficulty = 4096
        changes = ctl.update_config(VarDiffConfig(mode="fixed", start_difficulty=64), 5)
        self.assertEqual({(c.session_id, c.new) for c in changes}, {("a", 64.0), ("b", 64.0)})

    def test_invalid_update_is_refused_and_keeps_old_config(self):
        ctl = VarDiffController(VarDiffConfig())
        with self.assertRaises(ValueError):
            ctl.update_config(VarDiffConfig(variance=5), 0)
        self.assertEqual(ctl.config.variance, VarDiffConfig().variance)


class StatisticalRegressionTest(unittest.TestCase):
    """Echte Poisson-Zufallsfolgen mit festen Seeds. Schwellen aus Messungen (siehe docs/09-vardiff.md),
    mit Luft nach unten. Faellt ein Wert, ist die Entscheidungslogik schlechter geworden."""

    def test_steady_state_is_stable_for_typical_hardware(self):
        cfg = VarDiffConfig(**UNLIMITED)
        res = [quality(cfg, lambda t, hr=hr: hr, 3600, seed=s, dt=1.0)
               for hr in (10e9, 1e12, 100e12, 335e12) for s in range(1, 13)]
        band = sorted(r["in_band"] for r in res)
        self.assertGreaterEqual(statistics.median(band), 0.97)
        self.assertGreaterEqual(band[len(band) // 10], 0.85)             # 10 %-Quantil
        self.assertGreaterEqual(band[0], 0.6)
        self.assertLessEqual(statistics.median(r["changes_late"] for r in res), 1)
        self.assertLessEqual(sum(r["flips"] for r in res) / len(res), 1.0)

    def test_after_rise_and_drop_poisson_runs_recover(self):
        cfg = VarDiffConfig(**UNLIMITED)
        for f in (lambda t: 1e11 if t < 900 else 1e12, lambda t: 1e12 if t < 900 else 1e11):
            res = [quality(cfg, f, 3600, seed=s, steady_from=1800.0, dt=1.0) for s in range(1, 21)]
            band = sorted(r["in_band"] for r in res)
            self.assertGreaterEqual(statistics.median(band), 0.97)
            self.assertGreaterEqual(band[2], 0.6)

    def test_no_flip_flop_cascade_after_single_unlucky_window(self):
        """Regression: Fruehere Versionen sprangen alle 60 s zwischen 1024 und 256."""
        cfg = VarDiffConfig(**UNLIMITED)
        f = lambda t: 1e12 if t < 900 else 1e11
        for seed in range(1, 11):
            ctl, changes, final = simulate(cfg, f, 3600, seed=seed, dt=1.0)
            flips = sum(1 for a, b in zip(changes, changes[1:]) if abs(a[1] - b[2]) < 1e-9 and abs(a[2] - b[1]) < 1e-9)
            self.assertLessEqual(flips, 3, (seed, changes))
            self.assertLessEqual(len([c for c in changes if c[0] > 1800]), 5, seed)


if __name__ == "__main__":
    unittest.main()
