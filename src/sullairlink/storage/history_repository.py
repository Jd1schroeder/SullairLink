"""SQLite history queries, rollups, and retention policy."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timezone
import json
import math
import sqlite3
from typing import Any


class HistoryRepository:
    """Own historian reads, numeric rollups, and local-history retention.

    ``SullairDatabase`` injects its configured connection factory and UTC
    helpers, so this repository uses the same SQLite functions, pragmas, and
    timestamp policy as collection and delivery. Poll ingestion and its
    counter/discrete event writes remain in ``SullairDatabase.record_poll``
    and continue to share one transaction.
    """

    def __init__(
        self,
        connect: Callable[[], AbstractContextManager[sqlite3.Connection]],
        *,
        normalize_timestamp: Callable[..., str],
        parse_timestamp: Callable[..., datetime],
        format_timestamp: Callable[[datetime], str],
    ) -> None:
        self._connect = connect
        self._normalize_timestamp = normalize_timestamp
        self._parse_timestamp = parse_timestamp
        self._format_timestamp = format_timestamp

    def rollup_numeric_history_before(
        self,
        *,
        compressor_id: int,
        before_utc: str,
        bucket_seconds: int = 3600,
        limit: int = 100,
    ) -> int:
        """Roll up at most ``limit`` closed buckets, atomically with source markers.

        A bucket is marked complete in the same transaction as its aggregate, so
        a restart can safely resume without losing source data or double-counting.
        """

        before_utc = self._normalize_timestamp(before_utc, field_name="before_utc")
        bucket_seconds = max(60, min(int(bucket_seconds), 86_400))
        limit = max(1, min(int(limit), 1000))
        candidate_scan_limit = min(100_000, max(limit * 500, limit))
        bucket_expr = "strftime('%Y-%m-%dT%H:%M:%SZ', datetime((CAST(strftime('%s', captured_at_utc) AS INTEGER) / ?) * ?, 'unixepoch'))"
        # Invalid observations stay stored for diagnosis but never enter numeric rollups.
        with self._connect() as connection:
            candidates = connection.execute(
                f"""WITH pending_candidates AS (
                    SELECT register_definition_id, {bucket_expr} AS bucket_start_utc
                    FROM register_observations
                    WHERE compressor_id=? AND status='ok' AND decoded_numeric IS NOT NULL
                      AND rollup_complete=0 AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)
                      AND register_definition_id NOT IN (
                        SELECT id FROM register_definitions
                        WHERE category='minute_meters_and_counters'
                      )
                      AND utc_timestamp_us({bucket_expr}) + (? * 1000000) <= utc_timestamp_us(?)
                      AND NOT EXISTS (
                        SELECT 1 FROM metric_rollups r
                        WHERE r.compressor_id=register_observations.compressor_id
                          AND r.register_definition_id=register_observations.register_definition_id
                          AND r.bucket_start_utc={bucket_expr}
                          AND r.bucket_seconds=?
                      )
                    ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?
                )
                SELECT register_definition_id,bucket_start_utc
                FROM pending_candidates
                GROUP BY register_definition_id,bucket_start_utc
                ORDER BY bucket_start_utc,register_definition_id LIMIT ?""",
                (bucket_seconds, bucket_seconds, compressor_id, before_utc,
                 bucket_seconds, bucket_seconds, bucket_seconds, before_utc,
                 bucket_seconds, bucket_seconds, bucket_seconds,
                 candidate_scan_limit, limit),
            ).fetchall()
            # Commit each aggregate with its source-complete markers. A restart
            # can retry an uncommitted bucket without double-counting it.
            for candidate in candidates:
                register_id = int(candidate["register_definition_id"])
                bucket_start = str(candidate["bucket_start_utc"])
                stats = connection.execute(
                    f"""SELECT COUNT(*) AS sample_count,
                               (SELECT decoded_numeric FROM register_observations
                                WHERE compressor_id=? AND register_definition_id=?
                                  AND status='ok' AND rollup_complete=0 AND decoded_numeric IS NOT NULL
                                  AND {bucket_expr}=? ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT 1) AS first_numeric,
                               MIN(decoded_numeric) AS minimum_numeric,
                               AVG(decoded_numeric) AS average_numeric,
                               MAX(decoded_numeric) AS maximum_numeric,
                               (SELECT decoded_numeric FROM register_observations
                                WHERE compressor_id=? AND register_definition_id=?
                                  AND status='ok' AND rollup_complete=0 AND decoded_numeric IS NOT NULL
                                  AND {bucket_expr}=? ORDER BY utc_timestamp_us(captured_at_utc) DESC,id DESC LIMIT 1) AS last_numeric
                        FROM register_observations
                        WHERE compressor_id=? AND register_definition_id=?
                          AND status='ok' AND rollup_complete=0 AND decoded_numeric IS NOT NULL
                          AND {bucket_expr}=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)""",
                    (compressor_id, register_id, bucket_seconds, bucket_seconds, bucket_start,
                     compressor_id, register_id, bucket_seconds, bucket_seconds, bucket_start,
                     compressor_id, register_id, bucket_seconds, bucket_seconds, bucket_start, before_utc),
                ).fetchone()
                if stats is None or int(stats["sample_count"]) == 0:
                    continue
                connection.execute(
                    """INSERT INTO metric_rollups (
                        compressor_id, register_definition_id, bucket_start_utc,
                        bucket_seconds, sample_count, first_numeric, minimum_numeric,
                        average_numeric, maximum_numeric, last_numeric
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (compressor_id, register_id, bucket_start, bucket_seconds,
                     int(stats["sample_count"]), stats["first_numeric"], stats["minimum_numeric"],
                     stats["average_numeric"], stats["maximum_numeric"], stats["last_numeric"]),
                )
                connection.execute(
                    f"""UPDATE register_observations SET rollup_complete=1
                        WHERE compressor_id=? AND register_definition_id=?
                          AND status='ok' AND rollup_complete=0 AND decoded_numeric IS NOT NULL
                          AND {bucket_expr}=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)""",
                    (compressor_id, register_id, bucket_seconds, bucket_seconds,
                     bucket_start, before_utc),
                )
            connection.commit()
        return len(candidates)

    def latest_observations(
        self,
        *,
        compressor_id: int,
        register_key: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return recent observations for local dashboard/history consumers."""

        query = """
            SELECT o.*, d.register_key, d.tag, d.description, d.metric
            FROM register_observations o
            JOIN register_definitions d ON d.id=o.register_definition_id
            WHERE o.compressor_id=?
        """
        params: list[Any] = [compressor_id]
        if register_key is not None:
            query += " AND d.register_key=?"
            params.append(register_key)
        query += " ORDER BY utc_timestamp_us(o.captured_at_utc) DESC LIMIT ?"
        params.append(max(1, min(limit, 10_000)))
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        results = [dict(row) for row in rows]
        for row in results:
            row["captured_at_utc"] = self._normalize_timestamp(
                row["captured_at_utc"], field_name="captured_at_utc"
            )
        return results

    def history_observations(
        self,
        *,
        compressor_id: int,
        register_key: str | None = None,
        limit: int = 500,
        start_utc: str | None = None,
        end_utc: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return recent samples or bounded, time-bucketed range history.

        Range results combine raw observations and eligible rollups, then cap
        the number of returned buckets while preserving requested time coverage.
        """

        if (start_utc is None) != (end_utc is None):
            raise ValueError("Both start_utc and end_utc are required for range history")

        if start_utc is not None and end_utc is not None:
            start = self._parse_timestamp(start_utc, field_name="start_utc")
            end = self._parse_timestamp(end_utc, field_name="end_utc")
            if end <= start:
                raise ValueError("end_utc must be later than start_utc")

            limit = max(2, min(int(limit), 5_000))
            duration_seconds = (end - start).total_seconds()
            bucket_seconds = max(1, math.ceil((duration_seconds + 2) / limit))
            start_iso = self._format_timestamp(start)
            end_iso = self._format_timestamp(end)
            start_epoch = int(start.timestamp())
            indexed_start = datetime.fromtimestamp(
                start_epoch - 15 * 60 * 60, timezone.utc
            ).isoformat(timespec="seconds").replace("+00:00", "Z")
            indexed_end = datetime.fromtimestamp(
                int(end.timestamp()) + 15 * 60 * 60, timezone.utc
            ).isoformat(timespec="seconds").replace("+00:00", "Z")
            end_epoch = int(end.timestamp())

            if register_key:
                with self._connect() as connection:
                    is_counter = connection.execute(
                        """SELECT 1 FROM register_definitions
                            WHERE register_key=?
                              AND category='minute_meters_and_counters'
                            LIMIT 1""",
                        (register_key,),
                    ).fetchone() is not None
                    if is_counter:
                        counter_query = """WITH selected AS (
                            SELECT *,CAST((CAST(strftime('%s',captured_at_utc) AS INTEGER)-?)/?
                                         AS INTEGER) AS bucket_index
                            FROM (
                                SELECT o.id,o.captured_at_utc,o.decoded_numeric,
                                       1 AS represented_count,
                                       o.captured_at_utc AS source_start_utc,
                                       o.captured_at_utc AS source_end_utc,
                                       0 AS source_resolution_seconds,
                                       0 AS contains_rollup,
                                       'counter_last_sample' AS source,
                                       'last_sample' AS point_time_semantics
                                FROM register_observations o
                                JOIN register_definitions d ON d.id=o.register_definition_id
                                WHERE o.compressor_id=? AND d.register_key=?
                                  AND o.status='ok' AND o.decoded_numeric IS NOT NULL
                                  AND o.captured_at_utc>=? AND o.captured_at_utc<?
                                  AND utc_timestamp_us(o.captured_at_utc)>=utc_timestamp_us(?)
                                  AND utc_timestamp_us(o.captured_at_utc)<utc_timestamp_us(?)
                                  AND (o.rollup_complete=0 OR NOT EXISTS (
                                    SELECT 1 FROM metric_rollups existing
                                    WHERE existing.compressor_id=o.compressor_id
                                      AND existing.register_definition_id=o.register_definition_id
                                      AND existing.bucket_start_utc=strftime(
                                        '%Y-%m-%dT%H:%M:%SZ',datetime(
                                          (CAST(strftime('%s',o.captured_at_utc) AS INTEGER)/3600)*3600,
                                          'unixepoch'))
                                      AND existing.bucket_seconds=3600
                                  ))
                                UNION ALL
                                SELECT -r.id AS id,
                                       r.bucket_start_utc AS captured_at_utc,
                                       r.last_numeric AS decoded_numeric,
                                       r.sample_count AS represented_count,
                                       r.bucket_start_utc AS source_start_utc,
                                       strftime('%Y-%m-%dT%H:%M:%SZ',
                                         CAST(strftime('%s',r.bucket_start_utc) AS INTEGER)
                                         + r.bucket_seconds,'unixepoch') AS source_end_utc,
                                       r.bucket_seconds AS source_resolution_seconds,
                                       1 AS contains_rollup,
                                       'legacy_counter_rollup' AS source,
                                       'interval_last_sample' AS point_time_semantics
                                FROM metric_rollups r
                                JOIN register_definitions d ON d.id=r.register_definition_id
                                WHERE r.compressor_id=? AND d.register_key=?
                                  AND r.last_numeric IS NOT NULL
                                  AND r.bucket_start_utc<?
                                  AND strftime('%Y-%m-%dT%H:%M:%SZ',
                                    CAST(strftime('%s',r.bucket_start_utc) AS INTEGER)
                                    + r.bucket_seconds,'unixepoch')>?
                            ) source_points
                            WHERE captured_at_utc>=? AND captured_at_utc<?
                              AND utc_timestamp_us(captured_at_utc)>=utc_timestamp_us(?)
                              AND utc_timestamp_us(captured_at_utc)<utc_timestamp_us(?)
                        ), ranked AS (
                            SELECT *,SUM(represented_count) OVER (
                                       PARTITION BY bucket_index) AS sample_count,
                                   COUNT(*) OVER (
                                       PARTITION BY bucket_index) AS source_point_count,
                                   MIN(source_start_utc) OVER (
                                       PARTITION BY bucket_index) AS represented_start_utc,
                                   MAX(source_end_utc) OVER (
                                       PARTITION BY bucket_index) AS represented_end_utc,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY bucket_index
                                       ORDER BY utc_timestamp_us(captured_at_utc) DESC,id DESC
                                   ) AS bucket_row
                            FROM selected
                        )
                        SELECT captured_at_utc,decoded_numeric,
                               decoded_numeric AS minimum_numeric,
                               decoded_numeric AS maximum_numeric,
                               sample_count,source_point_count,
                               ? AS bucket_seconds,
                               represented_start_utc AS source_start_utc,
                               represented_end_utc AS source_end_utc,
                               source_resolution_seconds,contains_rollup,source,
                               point_time_semantics AS time_semantics
                        FROM ranked WHERE bucket_row=1
                        ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?"""
                        rows = connection.execute(
                            counter_query,
                            (
                                start_epoch, bucket_seconds, compressor_id, register_key,
                                indexed_start, indexed_end, start_iso, end_iso,
                                compressor_id, register_key, end_iso, start_iso,
                                indexed_start, indexed_end, start_iso, end_iso,
                                bucket_seconds, limit,
                            ),
                        ).fetchall()
                        return [dict(row) for row in rows]

            query = """
                WITH history_points AS (
                    SELECT
                        o.captured_at_utc,
                        o.decoded_numeric,
                        1 AS represented_count,
                        o.decoded_numeric AS minimum_numeric,
                        o.decoded_numeric AS maximum_numeric,
                        o.captured_at_utc AS source_start_utc,
                        o.captured_at_utc AS source_end_utc,
                        0 AS source_resolution_seconds,
                        0 AS contains_rollup,
                        o.compressor_id,
                        o.register_definition_id
                    FROM register_observations o
                    WHERE o.compressor_id=?
                      -- Bad-quality numeric values must not appear as trend points.
                      AND o.status='ok'
                      AND o.decoded_numeric IS NOT NULL
                      AND (o.rollup_complete=0 OR NOT EXISTS (
                        SELECT 1 FROM metric_rollups r
                        WHERE r.compressor_id=o.compressor_id
                          AND r.register_definition_id=o.register_definition_id
                          AND r.bucket_start_utc=strftime(
                            '%Y-%m-%dT%H:%M:%SZ', datetime(
                              (CAST(strftime('%s',o.captured_at_utc) AS INTEGER)/3600)*3600,
                              'unixepoch'))
                          AND r.bucket_seconds=3600
                      ))
                    UNION ALL
                    SELECT
                        r.bucket_start_utc AS captured_at_utc,
                        r.average_numeric AS decoded_numeric,
                        r.sample_count AS represented_count,
                        r.minimum_numeric,
                        r.maximum_numeric,
                        r.bucket_start_utc AS source_start_utc,
                        strftime(
                            '%Y-%m-%dT%H:%M:%SZ',
                            CAST(strftime('%s', r.bucket_start_utc) AS INTEGER) + r.bucket_seconds,
                            'unixepoch'
                        ) AS source_end_utc,
                        r.bucket_seconds AS source_resolution_seconds,
                        1 AS contains_rollup,
                        r.compressor_id,
                        r.register_definition_id
                    FROM metric_rollups r
                    WHERE r.compressor_id=?
                      AND r.average_numeric IS NOT NULL
                ), selected_points AS (
                    SELECT
                        h.captured_at_utc,
                        h.decoded_numeric,
                        h.represented_count,
                        h.minimum_numeric,
                        h.maximum_numeric,
                        h.source_start_utc,
                        h.source_end_utc,
                        h.source_resolution_seconds,
                        h.contains_rollup,
                        h.register_definition_id
                    FROM history_points h
                    JOIN register_definitions d ON d.id=h.register_definition_id
                    WHERE h.captured_at_utc >= ?
                      AND h.captured_at_utc < ?
                      AND utc_timestamp_us(h.captured_at_utc) >= utc_timestamp_us(?)
                      AND utc_timestamp_us(h.captured_at_utc) < utc_timestamp_us(?)
                      AND (? IS NULL OR d.register_key=?)
                ), bucketed AS (
                    SELECT
                        CAST(
                            (CAST(strftime('%s', captured_at_utc) AS INTEGER) - ?) / ?
                            AS INTEGER
                        ) AS bucket_index,
                        decoded_numeric,
                        represented_count,
                        minimum_numeric,
                        maximum_numeric,
                        source_start_utc,
                        source_end_utc,
                        source_resolution_seconds,
                        contains_rollup
                    FROM selected_points
                )
                SELECT
                    CASE WHEN bucket_index=0 THEN ? ELSE strftime(
                        '%Y-%m-%dT%H:%M:%SZ',
                        ? + bucket_index * ?,
                        'unixepoch'
                    ) END AS bucket_start_utc,
                    CASE WHEN (? + (bucket_index + 1) * ?) >= ? THEN ? ELSE
                        strftime(
                            '%Y-%m-%dT%H:%M:%SZ',
                            ? + (bucket_index + 1) * ?,
                            'unixepoch'
                        )
                    END AS bucket_end_utc,
                    SUM(decoded_numeric * represented_count)
                        / SUM(represented_count) AS decoded_numeric,
                    MIN(minimum_numeric) AS minimum_numeric,
                    MAX(maximum_numeric) AS maximum_numeric,
                    SUM(represented_count) AS sample_count,
                    COUNT(*) AS source_point_count,
                    ? AS bucket_seconds,
                    MIN(source_start_utc) AS source_start_utc,
                    MAX(source_end_utc) AS source_end_utc,
                    MAX(source_resolution_seconds) AS source_resolution_seconds,
                    MAX(contains_rollup) AS contains_rollup,
                    'range_bucket' AS source
                FROM bucketed
                GROUP BY bucket_index
                ORDER BY bucket_index
                LIMIT ?
            """
            params: list[Any] = [
                compressor_id,
                compressor_id,
                indexed_start,
                indexed_end,
                start_iso,
                end_iso,
                register_key,
                register_key,
                start_epoch,
                bucket_seconds,
                start_iso,
                start_epoch,
                bucket_seconds,
                start_epoch,
                bucket_seconds,
                end_epoch,
                end_iso,
                start_epoch,
                bucket_seconds,
                bucket_seconds,
                limit,
            ]
            with self._connect() as connection:
                rows = connection.execute(query, params).fetchall()
            results = [dict(row) for row in rows]
            for row in results:
                source_start = self._parse_timestamp(
                    str(row["source_start_utc"]), field_name="source_start_utc"
                )
                source_end = self._parse_timestamp(
                    str(row["source_end_utc"]), field_name="source_end_utc"
                )
                has_interval_average = (
                    bool(row["contains_rollup"])
                    or int(row["source_point_count"]) > 1
                )
                timestamp = (
                    source_start + (source_end - source_start) / 2
                    if has_interval_average else source_start
                )
                row["captured_at_utc"] = self._format_timestamp(timestamp)
                row["source_start_utc"] = self._format_timestamp(source_start)
                row["source_end_utc"] = self._format_timestamp(source_end)
                row["time_semantics"] = (
                    "interval_average" if has_interval_average else "sample"
                )
            return results

        query = """
            SELECT h.*, d.register_key, d.tag, d.description, d.metric
            FROM (
                SELECT
                    o.id, o.poll_run_id, o.compressor_id,
                    o.register_definition_id, o.captured_at_utc, o.source,
                    o.raw_word_0, o.raw_word_1, o.raw_words_json,
                    o.decoded_numeric, o.decoded_text, o.decoded_json,
                    o.unit, o.status, o.error_code, o.error_text,
                    o.response_ms
                FROM register_observations o
                WHERE o.compressor_id=? AND (o.rollup_complete=0 OR NOT EXISTS (
                    SELECT 1 FROM metric_rollups r
                    WHERE r.compressor_id=o.compressor_id
                      AND r.register_definition_id=o.register_definition_id
                      AND r.bucket_start_utc=strftime(
                        '%Y-%m-%dT%H:%M:%SZ', datetime(
                          (CAST(strftime('%s',o.captured_at_utc) AS INTEGER)/3600)*3600,
                          'unixepoch'))
                      AND r.bucket_seconds=3600
                ))
                UNION ALL
                SELECT
                    NULL AS id, NULL AS poll_run_id, r.compressor_id,
                    r.register_definition_id, r.bucket_start_utc,
                    'rollup' AS source, NULL AS raw_word_0,
                    NULL AS raw_word_1, NULL AS raw_words_json,
                    r.average_numeric AS decoded_numeric,
                    NULL AS decoded_text, NULL AS decoded_json,
                    NULL AS unit, 'ok' AS status, NULL AS error_code,
                    NULL AS error_text, NULL AS response_ms
                FROM metric_rollups r
                WHERE r.compressor_id=?
            ) h
            JOIN register_definitions d ON d.id=h.register_definition_id
            WHERE h.decoded_numeric IS NOT NULL
        """
        params: list[Any] = [compressor_id, compressor_id]
        if register_key is not None:
            query += " AND d.register_key=?"
            params.append(register_key)
        query += " ORDER BY utc_timestamp_us(h.captured_at_utc) DESC LIMIT ?"
        params.append(max(1, min(limit, 10_000)))
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        results = [dict(row) for row in rows]
        for row in results:
            row["captured_at_utc"] = self._normalize_timestamp(
                row["captured_at_utc"], field_name="captured_at_utc"
            )
            if row.get("bucket_start_utc"):
                row["bucket_start_utc"] = self._normalize_timestamp(
                    row["bucket_start_utc"], field_name="bucket_start_utc"
                )
        return results

    def history_offline_intervals(
        self,
        *,
        compressor_id: int,
        register_key: str,
        start_utc: str,
        end_utc: str,
    ) -> list[dict[str, str]]:
        """Return offline poll windows for poll groups that record this point."""

        start_utc = self._normalize_timestamp(start_utc, field_name="start_utc")
        end_utc = self._normalize_timestamp(end_utc, field_name="end_utc")
        if self._parse_timestamp(end_utc, field_name="end_utc") <= self._parse_timestamp(
            start_utc, field_name="start_utc"
        ):
            raise ValueError("end_utc must be later than start_utc")

        query = """
            SELECT p.started_at_utc, p.finished_at_utc, p.poll_group
            FROM poll_runs p
            WHERE p.compressor_id=?
              AND p.connection_state='offline'
              AND utc_timestamp_us(p.started_at_utc) < utc_timestamp_us(?)
              AND utc_timestamp_us(p.finished_at_utc) >= utc_timestamp_us(?)
              AND p.poll_group IN (
                  SELECT DISTINCT source_poll.poll_group
                  FROM register_observations o
                  JOIN poll_runs source_poll ON source_poll.id=o.poll_run_id
                  JOIN register_definitions d ON d.id=o.register_definition_id
                  WHERE o.compressor_id=? AND d.register_key=?
              )
            ORDER BY utc_timestamp_us(p.started_at_utc), utc_timestamp_us(p.finished_at_utc)
            LIMIT 5000
        """
        with self._connect() as connection:
            rows = connection.execute(
                query, (compressor_id, end_utc, start_utc, compressor_id, register_key)
            ).fetchall()
        results = [dict(row) for row in rows]
        for row in results:
            for key in ("started_at_utc", "finished_at_utc"):
                if row[key] is not None:
                    row[key] = self._normalize_timestamp(row[key], field_name=key)
        return results

    def counter_history_events(
        self,
        *,
        compressor_id: int,
        start_utc: str,
        end_utc: str,
        register_key: str | None = None,
        limit: int = 5_000,
    ) -> list[dict[str, Any]]:
        """Return retained counter anomalies and invalid-read transitions."""

        start = self._parse_timestamp(start_utc, field_name="start_utc")
        end = self._parse_timestamp(end_utc, field_name="end_utc")
        if end <= start:
            raise ValueError("end_utc must be later than start_utc")
        start_iso = self._format_timestamp(start)
        end_iso = self._format_timestamp(end)
        limit = max(1, min(int(limit), 5_000))
        query = """SELECT e.id,e.source_observation_id,e.captured_at_utc,e.event_type,
                          e.previous_value,e.current_value,e.delta_value,e.details_json,
                          d.register_key,d.description,d.unit
                   FROM counter_events e
                   JOIN register_definitions d ON d.id=e.register_definition_id
                   WHERE e.compressor_id=?
                     AND utc_timestamp_us(e.captured_at_utc)>=utc_timestamp_us(?)
                     AND utc_timestamp_us(e.captured_at_utc)<utc_timestamp_us(?)"""
        params: list[Any] = [compressor_id, start_iso, end_iso]
        if register_key:
            query += " AND d.register_key=?"
            params.append(register_key)
        query += " ORDER BY utc_timestamp_us(e.captured_at_utc),e.id LIMIT ?"
        params.append(limit + 1)
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        events = [dict(row) for row in rows]
        for event in events:
            event["captured_at_utc"] = self._normalize_timestamp(
                event["captured_at_utc"], field_name="captured_at_utc"
            )
            event["details"] = json.loads(event.pop("details_json"))
        return events

    def discrete_history_events(
        self,
        *,
        compressor_id: int,
        start_utc: str,
        end_utc: str,
        register_key: str | None = None,
        limit: int = 5_000,
    ) -> list[dict[str, Any]]:
        """Return retained structured-register transitions with one overflow row."""

        start = self._parse_timestamp(start_utc, field_name="start_utc")
        end = self._parse_timestamp(end_utc, field_name="end_utc")
        if end <= start:
            raise ValueError("end_utc must be later than start_utc")
        start_iso = self._format_timestamp(start)
        end_iso = self._format_timestamp(end)
        limit = max(1, min(int(limit), 5_000))
        query = """
            SELECT e.id, e.captured_at_utc, e.event_type, e.decoder,
                   e.previous_value_json, e.new_value_json,
                   e.previous_status, e.previous_error_code,
                   e.status, e.error_code, e.error_text, e.raw_words_json,
                   d.register_key, d.tag, d.description, c.version_key AS catalog_version
            FROM discrete_state_events e
            JOIN register_definitions d ON d.id=e.register_definition_id
            JOIN catalog_versions c ON c.id=e.catalog_version_id
            WHERE e.compressor_id=?
              AND utc_timestamp_us(e.captured_at_utc) >= utc_timestamp_us(?)
              AND utc_timestamp_us(e.captured_at_utc) < utc_timestamp_us(?)
        """
        params: list[Any] = [compressor_id, start_iso, end_iso]
        if register_key:
            query += " AND d.register_key=?"
            params.append(register_key)
        query += " ORDER BY utc_timestamp_us(e.captured_at_utc) DESC, e.id DESC LIMIT ?"
        params.append(limit + 1)
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        events = [dict(row) for row in rows]
        for event in events:
            event["captured_at_utc"] = self._normalize_timestamp(
                event["captured_at_utc"], field_name="captured_at_utc"
            )
            for column in ("previous_value_json", "new_value_json", "raw_words_json"):
                value_column = column.removesuffix("_json")
                event[value_column] = (
                    json.loads(event[column]) if event[column] is not None else None
                )
            del event["previous_value_json"]
            del event["new_value_json"]
            del event["raw_words_json"]
        return list(reversed(events))

    def history_counts(self, *, compressor_id: int) -> dict[str, int]:
        """Return numeric observation counts by register for trend selection."""

        query = """
            SELECT register_key, SUM(sample_count) AS sample_count
            FROM (
                SELECT d.register_key, COUNT(*) AS sample_count
                FROM register_observations o
                JOIN register_definitions d ON d.id=o.register_definition_id
                WHERE o.compressor_id=? AND o.status='ok' AND o.decoded_numeric IS NOT NULL
                  AND (o.rollup_complete=0 OR NOT EXISTS (
                    SELECT 1 FROM metric_rollups r
                    WHERE r.compressor_id=o.compressor_id
                      AND r.register_definition_id=o.register_definition_id
                      AND r.bucket_start_utc=strftime(
                        '%Y-%m-%dT%H:%M:%SZ', datetime(
                          (CAST(strftime('%s',o.captured_at_utc) AS INTEGER)/3600)*3600,
                          'unixepoch'))
                      AND r.bucket_seconds=3600
                  ))
                GROUP BY d.register_key
                UNION ALL
                SELECT d.register_key, SUM(r.sample_count) AS sample_count
                FROM metric_rollups r
                JOIN register_definitions d ON d.id=r.register_definition_id
                WHERE r.compressor_id=?
                GROUP BY d.register_key
            )
            GROUP BY register_key
        """
        with self._connect() as connection:
            rows = connection.execute(query, (compressor_id, compressor_id)).fetchall()
        return {str(row["register_key"]): int(row["sample_count"]) for row in rows}

    def purge_history_before(
        self,
        *,
        compressor_id: int,
        before_utc: str,
        raw_before_utc: str | None = None,
        limit: int = 5000,
    ) -> int:
        """Delete a bounded batch while preserving history still in use.

        Numeric raw rows stay until their rollup is complete or total retention
        expires. Rows linked to an outbox event stay until that delivery record
        is removed, and each table advances independently by at most ``limit``.
        """

        before_utc = self._normalize_timestamp(before_utc, field_name="before_utc")
        raw_cutoff = self._normalize_timestamp(
            raw_before_utc or before_utc, field_name="raw_before_utc"
        )
        limit = max(1, min(int(limit), 50_000))

        with self._connect() as connection:
            observation_cursor = connection.execute(
                """
                DELETE FROM register_observations
                WHERE id IN (SELECT id FROM register_observations
                WHERE compressor_id=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)
                  AND (decoded_numeric IS NULL OR rollup_complete=1 OR utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?))
                  AND NOT EXISTS (
                      SELECT 1 FROM telemetry_outbox e
                      WHERE e.observation_id=register_observations.id
                  ) ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?)
                """,
                (compressor_id, raw_cutoff, before_utc, limit),
            )
            rollup_cursor = connection.execute(
                """DELETE FROM metric_rollups WHERE id IN (
                    SELECT id FROM metric_rollups WHERE compressor_id=? AND utc_timestamp_us(bucket_start_utc) < utc_timestamp_us(?)
                    ORDER BY utc_timestamp_us(bucket_start_utc),id LIMIT ?)""",
                (compressor_id, before_utc, limit),
            )
            discrete_cursor = connection.execute(
                """DELETE FROM discrete_state_events WHERE id IN (
                    SELECT id FROM discrete_state_events WHERE compressor_id=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)
                    ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?)""",
                (compressor_id, before_utc, limit),
            )
            counter_event_cursor = connection.execute(
                """DELETE FROM counter_events WHERE id IN (
                    SELECT id FROM counter_events
                    WHERE compressor_id=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)
                    ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?)""",
                (compressor_id, before_utc, limit),
            )
            poll_cursor = connection.execute(
                """
                DELETE FROM poll_runs
                WHERE id IN (SELECT p.id FROM poll_runs p WHERE p.compressor_id=? AND p.finished_at_utc < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM register_observations o
                      WHERE o.poll_run_id=p.id
                  ) ORDER BY p.finished_at_utc,p.id LIMIT ?)
                """,
                (compressor_id, raw_cutoff, limit),
            )
            connection.commit()
            return sum(
                max(0, int(cursor.rowcount))
                for cursor in (
                    observation_cursor, rollup_cursor, discrete_cursor,
                    counter_event_cursor, poll_cursor,
                )
            )

    def purge_all_history(self, *, compressor_id: int) -> int:
        """Atomically clear local history and queued exports for one compressor.

        Outbox rows are deleted in the same transaction as their observations;
        a partial clear would otherwise leave dangling delivery work or history.
        """

        with self._connect() as connection:
            cursors = [
                connection.execute(
                    "DELETE FROM telemetry_outbox WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM metric_rollups WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM discrete_state_events WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM counter_events WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM alarm_events WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM register_observations WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM poll_runs WHERE compressor_id=?",
                    (compressor_id,),
                ),
            ]
            connection.commit()
            return sum(max(0, int(cursor.rowcount)) for cursor in cursors)
