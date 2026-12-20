"""How old the Fidelity export is (ingest.export_age): the audit of 2026-12-02 found nothing said when it went stale."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from financial_data_collector import ingest

NY = ZoneInfo("America/New_York")


def test_a_morning_export_is_one_session_old_that_evening():
    now = datetime(2026, 12, 2, 17, 0, tzinfo=NY)
    assert ingest.export_age("2026-12-02T13:12:14Z", now) == 1          # it holds the 1st; the 2nd's close is out
    assert ingest.export_age("2026-12-02T13:12:14Z", datetime(2026, 12, 2, 12, 0, tzinfo=NY)) == 0
    assert ingest.export_age("2026-12-01T01:00:00Z", now) == 2          # 20:00 New York on Nov 30


def test_a_long_weekend_is_not_staleness():
    now = datetime(2026, 11, 30, 10, 0, tzinfo=NY)                     # Monday morning
    assert ingest.export_age("2026-11-27T13:00:00Z", now) == 1          # Friday's morning export: Friday's close since
    assert ingest.export_age("2026-11-26T01:00:00Z", now) == 1          # Wednesday evening: Thanksgiving is no session


def test_freshness_line():
    now = datetime(2026, 12, 3, 17, 0, tzinfo=NY)
    line, stale = ingest.export_freshness("2026-12-02T13:12:14Z", now)
    assert stale and line == "Fidelity export fetched 2026-12-02 08:12 New York, 2 sessions behind"
    line, stale = ingest.export_freshness("2026-12-03T13:00:00Z", now)
    assert not stale and line == "Fidelity export fetched 2026-12-03 08:00 New York"
    assert ingest.export_freshness(None, now) == ("", False)
