"""Nur fuer Tests: synthetische Jobs. Die echte JobFactory (Coinbase, Merkle) folgt in Phase 6/7."""
import time

from gbt_fixture import gbt
from xecpool.jobs import Job
from xecpool.template import parse_template


class StubJobFactory:
    def __init__(self):
        self.built = []

    def build(self, template, job_id, clean_jobs, ntime):
        job = Job(job_id=job_id, template=template, coinb1=b"\x01" * 10, coinb2=b"\x02" * 8,
                  merkle_branch=(b"\xaa" * 32,), version=template.version, ntime=ntime,
                  clean_jobs=clean_jobs, created_at=time.time())
        self.built.append(job)
        return job


def make_template(**kw):
    return parse_template(gbt(**kw))
