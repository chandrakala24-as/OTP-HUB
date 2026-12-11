"""Dashboard numbers: buckets follow the viewer's clock, and every request lands in one bucket."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from django.utils import timezone as dj_timezone

from hub.models import AppUser, OtpRequest
from hub.services import stats

from .conftest import Hub
from .test_admin import sign_in

IST = 330  # India, UTC+05:30: hour boundaries fall on :30 in UTC


def _seed(hub: Hub, times: list[datetime]) -> None:
    app_id, _ = hub.create_app()
    user = AppUser.objects.create(app_id=app_id, user_ref="u-1")
    OtpRequest.objects.bulk_create([
        OtpRequest(
            app_id=app_id, user=user, purpose="login", channel_used="email", status="verified",
            created_at=t, expires_at=t + timedelta(minutes=5), verified_at=t,
        )
        for t in times
    ])


def _local(iso: str, offset: int) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone(timedelta(minutes=offset)))


def test_hourly_buckets_follow_the_viewers_clock(hub: Hub) -> None:
    now = dj_timezone.now()
    times = [now - timedelta(hours=h, minutes=7) for h in (1, 2, 2, 5, 20)]
    _seed(hub, times)
    for offset in (0, IST, -300):
        data = stats.overview(hours=24, tz_offset_minutes=offset)
        series = data["timeseries"]
        assert all(_local(p["bucket"], offset).minute == 0 for p in series)
        assert [p["partial"] for p in series] == [False] * (len(series) - 1) + [True]  # only "now" is in progress
        assert sum(p["requested"] for p in series) == len(times) == data["totals"]["requested"]
        for t in times:  # each request is counted in the local hour it happened in
            local = t.astimezone(timezone(timedelta(minutes=offset))).replace(minute=0, second=0, microsecond=0)
            point = next(p for p in series if _local(p["bucket"], offset) == local)
            assert point["requested"] >= 1


def test_daily_buckets_start_at_local_midnight(hub: Hub) -> None:
    now = dj_timezone.now()
    times = [now - timedelta(days=d, hours=3) for d in (1, 3, 3, 6)]
    _seed(hub, times)
    data = stats.overview(hours=24 * 7, tz_offset_minutes=IST)
    assert data["bucket"] == "day"
    series = data["timeseries"]
    assert all((_local(p["bucket"], IST).hour, _local(p["bucket"], IST).minute) == (0, 0) for p in series)
    assert sum(p["requested"] for p in series) == len(times)


def test_stats_endpoint_rejects_impossible_offsets(hub: Hub) -> None:
    hub.create_admin()
    sign_in(hub)
    assert hub.client.get("/admin/stats?hours=24&tz_offset=330").status_code == 200
    assert hub.client.get("/admin/stats?hours=24&tz_offset=5000").status_code == 422
