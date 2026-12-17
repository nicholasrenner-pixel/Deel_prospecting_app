"""Daily job: pending data migrations, the retention sweep, re-applying the suppression list,
then re-scoring every account, because signal points decay with time.

The app runs it once a day on the first page load. Outside the app, schedule `make maintenance`
with cron or Windows Task Scheduler.
"""

from __future__ import annotations

from deel_signal.core import compliance, migrate
from deel_signal.core.config import configure_logging
from deel_signal.core.models import utcnow
from deel_signal.core.scoring import rescore_all


def run() -> str:
    now = utcnow()
    migrated = migrate.run()
    retention = compliance.retention_sweep(now)
    blocked = compliance.apply_suppression()
    rescored = rescore_all(now=now)
    return (f"{len(migrated)} migrations applied. {retention.summary()}. {blocked} contacts "
            f"suppressed. Re-scored {rescored} accounts.")


if __name__ == "__main__":
    configure_logging()
    print(run())
