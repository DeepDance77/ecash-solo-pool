"""Lokale Implementierung von PoolControl: gibt dem API-Dienst Sicht auf den laufenden Pool im selben Prozess."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .runtime import PoolRuntime


class LocalPoolControl:
    def __init__(self, runtime: "PoolRuntime"):
        self.rt = runtime

    async def status(self) -> dict:
        rt = self.rt
        reason = None
        if rt.payout is None:
            reason = "no payout address configured"
        elif rt.manager.current is None:
            reason = rt.manager.not_ready_reason or rt.manager.last_error or "waiting for a block template from the node"
        tpl = rt.manager.current
        cur_job = rt.job_registry.current
        return {
            "running": rt.running, "uptime": round(rt.clock() - rt.started_at, 1) if rt.running else 0,
            "mining_blocked_reason": reason, "stratum_port": rt.server.port if rt.running else None,
            "template": None if tpl is None else {
                "height": tpl.height, "bits": tpl.bits_hex, "target": tpl.target_hex, "coinbase_value": tpl.coinbase_value,
                "miner_value": tpl.miner_value, "minerfund_value": tpl.minerfund_value, "staking_value": tpl.staking_value,
                "prev_hash": tpl.prev_hash, "transactions": len(tpl.transactions), "template_id": tpl.template_id,
                "age_seconds": rt.manager.status()["age_seconds"]},
            "template_manager": rt.manager.status()["stats"], "current_job": None if cur_job is None else cur_job.job_id,
            "validator": rt.validator.stats.as_dict(), "submitter": dict(rt.submitter.stats),
            "vardiff": {"mode": rt.vardiff.controller.config.mode, "sessions": len(rt.vardiff.controller.states)},
            "storage": dict(rt.sink.stats, pending=rt.sink.pending()), "websocket_clients": rt.hub.clients,
            "payout_configured": rt.payout is not None, "network": rt.cfg["network"]}

    async def miners(self) -> list[dict]:
        return self.rt.miners.snapshot()

    async def miner_totals(self) -> dict:
        return self.rt.miners.totals()

    async def attempts(self, limit: int) -> list[dict]:
        return self.rt.miners.recent_attempts(limit)

    async def apply_settings(self, changed: dict, settings: dict) -> dict:
        return await self.rt.apply_settings(changed, settings)
