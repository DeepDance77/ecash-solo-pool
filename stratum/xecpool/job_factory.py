"""Baut Stratum-Jobs aus Blockvorlagen (Phase 6). Implementiert das Interface JobFactory."""
from __future__ import annotations

import time

from .address import PayoutTarget
from .coinbase import DEFAULT_TAG, build_coinbase_parts
from .jobs import Job
from .merkle import display_to_internal, merkle_branch
from .template import BlockTemplate


class CoinbaseJobFactory:
    def __init__(self, payout: PayoutTarget, *, extranonce1_size: int = 4, extranonce2_size: int = 4,
                 tag: bytes = DEFAULT_TAG):
        self.payout = payout
        self.extranonce1_size = extranonce1_size
        self.extranonce2_size = extranonce2_size
        self.tag = tag

    def build(self, template: BlockTemplate, job_id: str, clean_jobs: bool, ntime: int) -> Job:
        parts = build_coinbase_parts(
            height=template.height, coinbase_value=template.coinbase_value, payout_script=self.payout.script,
            required_outputs=template.required_outputs, extranonce1_size=self.extranonce1_size,
            extranonce2_size=self.extranonce2_size, tag=self.tag)
        branch = merkle_branch([display_to_internal(t.txid) for t in template.transactions])
        return Job(job_id=job_id, template=template, coinb1=parts.coinb1, coinb2=parts.coinb2,
                   merkle_branch=tuple(branch), version=template.version, ntime=ntime,
                   clean_jobs=clean_jobs, created_at=time.time(),
                   payout_script=self.payout.script, payout_address=self.payout.address)
