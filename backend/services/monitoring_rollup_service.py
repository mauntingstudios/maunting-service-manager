"""Dreistufige Aufbewahrung und Verdichtung fuer Monitoring (Phase 4.2).

Rohproben (Default 7 Tage) werden stuendlich in ``monitoring_rollups_hourly``
verdichtet (Erfolgsrate, Durchschnitts- und p95-Latenz, Ausfall- und
Wartungsminuten), daraus taeglich ``monitoring_rollups_daily`` fuer die
Uptime-Leiste. Naechtliche Bereinigung loescht nach den Fristen aus
``panel_settings_service.monitoring_retention_days``.

Alle Schritte sind idempotent: Verdichtungen werden ueber die vorhandenen
Unique-Schluessel (Ziel + Zeitfenster) aktualisiert, nie doppelt angelegt.
Wartungsproben und ueberlappende Wartungsfenster zaehlen als Wartungsminuten
und nie als Ausfall.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy.orm import Session

from models import (
    MonitoringMaintenanceWindow,
    MonitoringProbeSample,
    MonitoringRollupDaily,
    MonitoringRollupHourly,
    MonitoringTarget,
)
from services.monitoring_maintenance_service import component_key_for_target_key
from services.panel_settings_service import monitoring_retention_days

_DEFAULT_INTERVAL_SECONDS = 60
_MAX_COVERAGE_SECONDS = 300.0


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def floor_hour(value: datetime) -> datetime:
    point = _utc(value)
    return point.replace(minute=0, second=0, microsecond=0)


def p95(values: Iterable[float]) -> float | None:
    """p95 nach Nearest-Rank-Verfahren (deterministisch, ohne Interpolation)."""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return round(ordered[rank - 1], 3)


def _weighted_p95(pairs: list[tuple[float, int]]) -> float | None:
    weighted = sorted((float(value), int(weight)) for value, weight in pairs if weight > 0)
    total = sum(weight for _, weight in weighted)
    if total <= 0:
        return None
    rank = max(1, math.ceil(0.95 * total))
    cumulative = 0
    for value, weight in weighted:
        cumulative += weight
        if cumulative >= rank:
            return round(value, 3)
    return round(weighted[-1][0], 3)


def _merge_intervals(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    valid = sorted(
        ((_utc(start), _utc(end)) for start, end in intervals if end > start),
        key=lambda pair: pair[0],
    )
    merged: list[tuple[datetime, datetime]] = []
    for start, end in valid:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _intervals_overlap_seconds(
    a: list[tuple[datetime, datetime]], b: list[tuple[datetime, datetime]]
) -> float:
    """Schnittfläche zweier bereits gemergter Intervalllisten in Sekunden."""
    total = 0.0
    i = 0
    j = 0
    while i < len(a) and j < len(b):
        start = max(a[i][0], b[j][0])
        end = min(a[i][1], b[j][1])
        if end > start:
            total += (end - start).total_seconds()
        if a[i][1] <= b[j][1]:
            i += 1
        else:
            j += 1
    return total


def _total_seconds(intervals: list[tuple[datetime, datetime]]) -> float:
    return sum((end - start).total_seconds() for start, end in intervals)


def _target_interval_seconds(target: MonitoringTarget | None) -> float:
    if target is not None and target.check_interval_seconds:
        try:
            return float(max(1, int(target.check_interval_seconds)))
        except (TypeError, ValueError):
            pass
    return float(_DEFAULT_INTERVAL_SECONDS)


def _maintenance_intervals_for_bucket(
    db: Session,
    target: MonitoringTarget,
    bucket_start: datetime,
    bucket_end: datetime,
) -> list[tuple[datetime, datetime]]:
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.status.notin_(["ended", "cancelled"]),
        MonitoringMaintenanceWindow.starts_at < bucket_end,
        (MonitoringMaintenanceWindow.ends_at.is_(None))
        | (MonitoringMaintenanceWindow.ends_at > bucket_start),
    )
    from sqlalchemy import or_

    scope_filters = [MonitoringMaintenanceWindow.scope == "panel"]
    if target.server_id is not None:
        scope_filters.append(
            (MonitoringMaintenanceWindow.scope == "server")
            & (MonitoringMaintenanceWindow.server_id == target.server_id)
        )
    node_id = target.node_id
    if node_id is None and target.server_id is not None:
        from models import Server

        server = db.get(Server, target.server_id)
        if server is not None:
            node_id = server.node_id
    if node_id is not None:
        scope_filters.append(
            (MonitoringMaintenanceWindow.scope == "node")
            & (MonitoringMaintenanceWindow.node_id == node_id)
        )
    component_key = component_key_for_target_key(target.target_key)
    if component_key is not None:
        scope_filters.append(
            (MonitoringMaintenanceWindow.scope == "component")
            & (MonitoringMaintenanceWindow.component_key == component_key)
        )
    windows = query.filter(or_(*scope_filters)).all()
    intervals: list[tuple[datetime, datetime]] = []
    for window in windows:
        start = max(_utc(window.starts_at), bucket_start)
        end_raw = _utc(window.ends_at) if window.ends_at is not None else bucket_end
        end = min(end_raw, bucket_end)
        if end > start:
            intervals.append((start, end))
    return intervals


def _compute_hourly_row(
    db: Session,
    target: MonitoringTarget,
    bucket_start: datetime,
    samples: list[MonitoringProbeSample],
    previous_sample: MonitoringProbeSample | None = None,
) -> dict[str, float | int | None]:
    bucket_end = bucket_start + timedelta(hours=1)
    ordered = sorted(
        samples, key=lambda item: (_utc(item.checked_at), item.id or 0)
    )
    nominal = min(float(_target_interval_seconds(target)), _MAX_COVERAGE_SECONDS)

    failed_intervals: list[tuple[datetime, datetime]] = []
    maintenance_sample_intervals: list[tuple[datetime, datetime]] = []
    if (
        previous_sample is not None
        and ordered
        and _utc(previous_sample.checked_at) < bucket_start
    ):
        # Das letzte Sample der Vorstunde reicht bis zum ersten Sample dieses
        # Buckets weiter; die Vorstunde hat nur bis zur Stundengrenze gezaehlt.
        first_at = min(_utc(ordered[0].checked_at), bucket_end)
        if first_at > bucket_start:
            if previous_sample.maintenance:
                maintenance_sample_intervals.append((bucket_start, first_at))
            elif not previous_sample.success:
                failed_intervals.append((bucket_start, first_at))
    for index, sample in enumerate(ordered):
        start = max(_utc(sample.checked_at), bucket_start)
        if start >= bucket_end:
            continue
        if index + 1 < len(ordered):
            end = min(_utc(ordered[index + 1].checked_at), bucket_end)
        else:
            end = min(start + timedelta(seconds=nominal), bucket_end)
        if end <= start:
            continue
        if sample.maintenance:
            maintenance_sample_intervals.append((start, end))
        elif not sample.success:
            failed_intervals.append((start, end))

    maintenance_intervals = _merge_intervals(
        maintenance_sample_intervals
        + _maintenance_intervals_for_bucket(db, target, bucket_start, bucket_end)
    )
    failed_merged = _merge_intervals(failed_intervals)
    overlap_seconds = _intervals_overlap_seconds(failed_merged, maintenance_intervals)
    downtime_seconds = max(0.0, _total_seconds(failed_merged) - overlap_seconds)
    maintenance_seconds = _total_seconds(maintenance_intervals)

    evaluated = [sample for sample in ordered if not sample.maintenance]
    probe_count = len(evaluated)
    success_count = sum(1 for sample in evaluated if sample.success)
    uptime = (
        round(success_count / probe_count * 100.0, 3) if probe_count > 0 else None
    )
    latencies = [
        float(sample.latency_ms)
        for sample in evaluated
        if sample.success and sample.latency_ms is not None
    ]
    avg_latency = round(sum(latencies) / len(latencies), 3) if latencies else None
    p95_latency = p95(latencies)
    return {
        "probe_count": probe_count,
        "success_count": success_count,
        "uptime_percent": uptime,
        "avg_latency_ms": avg_latency,
        "p95_latency_ms": p95_latency,
        "downtime_minutes": round(downtime_seconds / 60.0, 3),
        "maintenance_minutes": round(maintenance_seconds / 60.0, 3),
    }


def _upsert_hourly(
    db: Session,
    target_id: int,
    bucket_start: datetime,
    values: dict[str, float | int | None],
) -> tuple[MonitoringRollupHourly, bool]:
    row = (
        db.query(MonitoringRollupHourly)
        .filter(
            MonitoringRollupHourly.target_id == target_id,
            MonitoringRollupHourly.bucket_start == bucket_start,
        )
        .first()
    )
    created = row is None
    if row is None:
        row = MonitoringRollupHourly(
            target_id=target_id,
            bucket_start=bucket_start,
            probe_count=0,
            success_count=0,
        )
        db.add(row)
    row.probe_count = int(values["probe_count"] or 0)
    row.success_count = int(values["success_count"] or 0)
    row.uptime_percent = values["uptime_percent"]
    row.avg_latency_ms = values["avg_latency_ms"]
    row.p95_latency_ms = values["p95_latency_ms"]
    row.downtime_minutes = float(values["downtime_minutes"] or 0.0)
    row.maintenance_minutes = float(values["maintenance_minutes"] or 0.0)
    row.updated_at = _utc()
    return row, created


def compute_hourly_rollups(
    db: Session,
    *,
    now: datetime | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    lookback_hours: int = 72,
    target_ids: list[int] | None = None,
    commit: bool = True,
) -> int:
    """Verdichtet Rohproben stuendlich (idempotenter Upsert je Ziel + Stunde)."""
    point = _utc(now)
    window_end = floor_hour(until) if until is not None else floor_hour(point)
    window_start = (
        floor_hour(since)
        if since is not None
        else window_end - timedelta(hours=max(1, int(lookback_hours)))
    )
    query = db.query(MonitoringProbeSample).filter(
        MonitoringProbeSample.checked_at >= window_start,
        MonitoringProbeSample.checked_at < window_end,
    )
    if target_ids:
        query = query.filter(MonitoringProbeSample.target_id.in_(list(target_ids)))
    samples = query.order_by(
        MonitoringProbeSample.target_id.asc(), MonitoringProbeSample.checked_at.asc()
    ).all()
    if not samples:
        return 0

    grouped: dict[tuple[int, datetime], list[MonitoringProbeSample]] = defaultdict(list)
    samples_by_target: dict[int, list[MonitoringProbeSample]] = defaultdict(list)
    for sample in samples:
        bucket = floor_hour(sample.checked_at)
        if bucket < window_start or bucket >= window_end:
            continue
        grouped[(sample.target_id, bucket)].append(sample)
        samples_by_target[sample.target_id].append(sample)

    # Vorgaenger vor dem Lookback-Fenster, damit auch die erste Stunde keine
    # Ausfall- oder Wartungszeit verliert.
    predecessors: dict[int, MonitoringProbeSample] = {}
    for target_id in samples_by_target:
        previous = (
            db.query(MonitoringProbeSample)
            .filter(
                MonitoringProbeSample.target_id == target_id,
                MonitoringProbeSample.checked_at < window_start,
            )
            .order_by(
                MonitoringProbeSample.checked_at.desc(),
                MonitoringProbeSample.id.desc(),
            )
            .first()
        )
        if previous is not None:
            predecessors[target_id] = previous

    targets = {
        target.id: target
        for target in db.query(MonitoringTarget)
        .filter(MonitoringTarget.id.in_({target_id for target_id, _ in grouped}))
        .all()
    }
    processed = 0
    for (target_id, bucket_start), bucket_samples in sorted(grouped.items()):
        target = targets.get(target_id)
        if target is None:
            continue
        previous_before_bucket = [
            item
            for item in samples_by_target[target_id]
            if _utc(item.checked_at) < bucket_start
        ]
        if previous_before_bucket:
            previous_sample = max(
                previous_before_bucket,
                key=lambda item: (_utc(item.checked_at), item.id or 0),
            )
        else:
            previous_sample = predecessors.get(target_id)
        values = _compute_hourly_row(
            db, target, bucket_start, bucket_samples, previous_sample
        )
        _upsert_hourly(db, target_id, bucket_start, values)
        processed += 1
    db.flush()
    if commit:
        db.commit()
    return processed


def _upsert_daily(
    db: Session, target_id: int, day: date, values: dict[str, float | int | None]
) -> MonitoringRollupDaily:
    row = (
        db.query(MonitoringRollupDaily)
        .filter(
            MonitoringRollupDaily.target_id == target_id,
            MonitoringRollupDaily.day == day,
        )
        .first()
    )
    if row is None:
        row = MonitoringRollupDaily(
            target_id=target_id,
            day=day,
            probe_count=0,
            success_count=0,
        )
        db.add(row)
    row.probe_count = int(values["probe_count"] or 0)
    row.success_count = int(values["success_count"] or 0)
    row.uptime_percent = values["uptime_percent"]
    row.avg_latency_ms = values["avg_latency_ms"]
    row.p95_latency_ms = values["p95_latency_ms"]
    row.downtime_minutes = float(values["downtime_minutes"] or 0.0)
    row.maintenance_minutes = float(values["maintenance_minutes"] or 0.0)
    row.updated_at = _utc()
    return row


def compute_daily_rollups(
    db: Session,
    *,
    now: datetime | None = None,
    days: int = 2,
    day: date | None = None,
    commit: bool = True,
) -> int:
    """Verdichtet Stundenwerte taeglich (idempotenter Upsert je Ziel + Tag)."""
    query = db.query(MonitoringRollupHourly)
    if day is not None:
        day_start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        day_end = day_start + timedelta(days=1)
        query = query.filter(
            MonitoringRollupHourly.bucket_start >= day_start,
            MonitoringRollupHourly.bucket_start < day_end,
        )
    else:
        point = _utc(now)
        cutoff = (point - timedelta(days=max(1, int(days)) - 1)).date()
        cutoff_dt = datetime(cutoff.year, cutoff.month, cutoff.day, tzinfo=timezone.utc)
        query = query.filter(MonitoringRollupHourly.bucket_start >= cutoff_dt)
    hourly_rows = query.order_by(
        MonitoringRollupHourly.target_id.asc(), MonitoringRollupHourly.bucket_start.asc()
    ).all()
    if not hourly_rows:
        return 0

    grouped: dict[tuple[int, date], list[MonitoringRollupHourly]] = defaultdict(list)
    for row in hourly_rows:
        grouped[(row.target_id, _utc(row.bucket_start).date())].append(row)

    processed = 0
    for (target_id, bucket_day), rows in sorted(grouped.items()):
        probe_count = sum(int(row.probe_count or 0) for row in rows)
        success_count = sum(int(row.success_count or 0) for row in rows)
        uptime = (
            round(success_count / probe_count * 100.0, 3) if probe_count > 0 else None
        )
        latency_rows = [
            (float(row.avg_latency_ms), int(row.success_count or 0))
            for row in rows
            if row.avg_latency_ms is not None and int(row.success_count or 0) > 0
        ]
        latency_weight = sum(weight for _, weight in latency_rows)
        avg_latency = (
            round(sum(value * weight for value, weight in latency_rows) / latency_weight, 3)
            if latency_weight > 0
            else None
        )
        p95_latency = _weighted_p95(
            [
                (float(row.p95_latency_ms), int(row.success_count or 0))
                for row in rows
                if row.p95_latency_ms is not None and int(row.success_count or 0) > 0
            ]
        )
        values = {
            "probe_count": probe_count,
            "success_count": success_count,
            "uptime_percent": uptime,
            "avg_latency_ms": avg_latency,
            "p95_latency_ms": p95_latency,
            "downtime_minutes": round(sum(float(row.downtime_minutes or 0.0) for row in rows), 3),
            "maintenance_minutes": round(
                sum(float(row.maintenance_minutes or 0.0) for row in rows), 3
            ),
        }
        _upsert_daily(db, target_id, bucket_day, values)
        processed += 1
    db.flush()
    if commit:
        db.commit()
    return processed


def cleanup_expired_monitoring_data(
    db: Session,
    *,
    now: datetime | None = None,
    commit: bool = True,
) -> dict[str, int]:
    """Naechtliche Bereinigung nach den drei Aufbewahrungsfristen (idempotent)."""
    point = _utc(now)
    retention = monitoring_retention_days(db=db)
    probe_cutoff = point - timedelta(days=retention["monitoring_probe_retention_days"])
    hourly_cutoff = point - timedelta(days=retention["monitoring_hourly_retention_days"])
    daily_retention = max(1, int(retention["monitoring_daily_retention_days"]))
    daily_cutoff = point.date() - timedelta(days=daily_retention - 1)

    deleted_samples = (
        db.query(MonitoringProbeSample)
        .filter(MonitoringProbeSample.checked_at < probe_cutoff)
        .delete(synchronize_session=False)
    )
    deleted_hourly = (
        db.query(MonitoringRollupHourly)
        .filter(MonitoringRollupHourly.bucket_start < hourly_cutoff)
        .delete(synchronize_session=False)
    )
    deleted_daily = (
        db.query(MonitoringRollupDaily)
        .filter(MonitoringRollupDaily.day < daily_cutoff)
        .delete(synchronize_session=False)
    )
    db.flush()
    if commit:
        db.commit()
    return {
        "probe_samples": int(deleted_samples or 0),
        "rollups_hourly": int(deleted_hourly or 0),
        "rollups_daily": int(deleted_daily or 0),
    }
