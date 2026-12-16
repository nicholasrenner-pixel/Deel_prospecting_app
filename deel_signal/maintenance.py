"""Daily job: retention sweep, re-apply the suppression list, then re-score every account,
because signal points decay with time.

The app runs it once a day on the first page load. Outside the app, schedule `make maintenance`
with cron or Windows Task Scheduler.
"""

from __future__ import annotations

from deel_signal.core import compliance
from deel_signal.core.config import configure_logging
from deel_signal.core.models import utcnow
from deel_signal.core.scoring import rescore_all


def run() -> str:
    now = utcnow()
    retention = compliance.retention_sweep(now)
    blocked = compliance.apply_suppression()
    rescored = rescore_all(now=now)
    return f"{retention.summary()}. {blocked} contacts suppressed. Re-scored {rescored} accounts."


if __name__ == "__main__":
    configure_logging()
    print(run())
