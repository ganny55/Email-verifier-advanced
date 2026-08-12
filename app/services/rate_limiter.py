"""
Per-domain concurrency + rate limiting for outbound SMTP probes.

Two independent controls, both required for a well-behaved bulk
verifier so a single large domain (e.g. gmail.com) in the batch
doesn't get hammered with hundreds of simultaneous connections:

  1. Concurrency limit — a semaphore caps how many SMTP connections to
     one domain can be open at the same time (network.per_domain_concurrency).
  2. Rate limit — a sliding-window token count caps how many *new*
     connections to one domain may be opened per minute
     (network.per_domain_rate_limit_per_minute).

Use as a context manager:

    with domain_limiter.acquire(domain):
        ... open SMTP connection, probe, close ...

Acquiring blocks (sleeps) the calling thread until both a concurrency
slot and a rate-limit token are available — callers should invoke this
from a worker thread, not the event loop.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from contextlib import contextmanager

from app.config import get_rules


class _DomainLimiter:
    def __init__(self) -> None:
        self._semaphores: dict[str, threading.Semaphore] = {}
        self._semaphore_lock = threading.Lock()
        self._recent_connections: dict[str, list[float]] = defaultdict(list)
        self._rate_lock = threading.Lock()

    def _get_semaphore(self, domain: str) -> threading.Semaphore:
        with self._semaphore_lock:
            sem = self._semaphores.get(domain)
            if sem is None:
                limit = max(1, int(get_rules()["network"].get("per_domain_concurrency", 3)))
                sem = threading.Semaphore(limit)
                self._semaphores[domain] = sem
            return sem

    def _wait_for_rate_slot(self, domain: str) -> None:
        limit = max(1, int(get_rules()["network"].get("per_domain_rate_limit_per_minute", 30)))
        window = 60.0

        while True:
            with self._rate_lock:
                now = time.time()
                bucket = self._recent_connections[domain]
                # drop entries outside the sliding window
                cutoff = now - window
                while bucket and bucket[0] < cutoff:
                    bucket.pop(0)

                if len(bucket) < limit:
                    bucket.append(now)
                    return

                sleep_for = max(0.05, window - (now - bucket[0]))

            time.sleep(min(sleep_for, 5.0))  # re-check periodically rather than one long sleep

    @contextmanager
    def acquire(self, domain: str):
        domain = (domain or "unknown").lower()
        sem = self._get_semaphore(domain)
        sem.acquire()
        try:
            self._wait_for_rate_slot(domain)
            yield
        finally:
            sem.release()


domain_limiter = _DomainLimiter()
