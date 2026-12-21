"""TimescaleDB integration module.

Provides:
- HypertableManager: Convert tables to hypertables
- CompressionManager: Enable and manage compression
- RetentionPolicy: Automatic data retention
- ContinuousAggregateManager: Manage continuous aggregates
- JobsManager: Register, inspect, alter and run background jobs
- Aggregate / TimeBucketRow: typed helpers for the time-series model (see
  ``timescale.stream``)

The multi-stream hypertable model itself lives in
``tortoise_extended.models.time_series`` (``BaseTimeSeriesModel``) and
uses the helpers exported here.

Usage (illustrative; needs async context + configured DB)::

    from tortoise_extended.timescale import (
        HypertableManager,
        CompressionManager,
        RetentionPolicy,
        ContinuousAggregateManager,
        JobsManager,
    )

    # Convert table to hypertable
    await HypertableManager.create_hypertable(
        "events",
        time_column="created_at",
        chunk_time_interval="7 days",
    )

    # Enable compression
    await CompressionManager.enable_compression("events")

    # Set retention policy
    await RetentionPolicy.set_retention(
        "events",
        drop_after="90 days",
    )

    # Create continuous aggregate
    await ContinuousAggregateManager.create(
        "daily_events",
        "events",
        "SELECT time_bucket('1 day', created_at) AS bucket, "
        "COUNT(*) AS count FROM events GROUP BY bucket",
    )
"""

from tortoise_extended.timescale.compression import CompressionManager, CompressionStats
from tortoise_extended.timescale.continuous_aggregate import (
    ContinuousAggregateInfo,
    ContinuousAggregateManager,
)
from tortoise_extended.timescale.hypertable import HypertableInfo, HypertableManager
from tortoise_extended.timescale.jobs import JobInfo, JobsManager
from tortoise_extended.timescale.retention import RetentionPolicy, RetentionPolicyInfo
from tortoise_extended.timescale.stream import Aggregate, TimeBucketRow

__all__ = [
    "Aggregate",
    "CompressionManager",
    "CompressionStats",
    "ContinuousAggregateInfo",
    "ContinuousAggregateManager",
    "HypertableInfo",
    "HypertableManager",
    "JobInfo",
    "JobsManager",
    "RetentionPolicy",
    "RetentionPolicyInfo",
    "TimeBucketRow",
]
