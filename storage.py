"""SQLite persistent storage for smallholding listings and run history."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from filter import PropertyListing, make_dedupe_key

DEFAULT_DB_PATH = Path("data/properties.db")


class PropertyStorage:
    """Manages SQLite persistence, deduplication, price-drop detection, and delisting."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS properties (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedupe_key TEXT UNIQUE NOT NULL,
                    external_id TEXT,
                    title TEXT NOT NULL,
                    price INTEGER NOT NULL,
                    previous_price INTEGER,
                    price_dropped INTEGER NOT NULL DEFAULT 0,
                    suburb TEXT NOT NULL,
                    bedrooms INTEGER NOT NULL,
                    bathrooms REAL,
                    land_size_display TEXT,
                    land_size_sqm REAL,
                    thumbnail_url TEXT,
                    source TEXT NOT NULL,
                    url TEXT NOT NULL,
                    description TEXT,
                    property_type TEXT,
                    first_seen_date TEXT NOT NULL,
                    last_seen_date TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active'
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_properties_status
                ON properties(status)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_properties_source
                ON properties(source, status)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scrape_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_at TEXT NOT NULL,
                    raw_count INTEGER NOT NULL,
                    filtered_count INTEGER NOT NULL,
                    new_count INTEGER NOT NULL,
                    price_drop_count INTEGER NOT NULL,
                    delisted_count INTEGER NOT NULL,
                    source_summary_json TEXT NOT NULL
                )
                """
            )

    def upsert_listings(
        self,
        listings: list[PropertyListing],
        succeeded_sources: set[str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, int]:
        """Insert or update filtered listings and track price drops / delistings.

        Only marks listings as 'delisted' for sources present in `succeeded_sources`
        to avoid wiping listings when a portal temporarily blocks or times out.
        """
        timestamp = (now or datetime.now(timezone.utc)).isoformat()
        new_count = 0
        updated_count = 0
        price_drop_count = 0
        delisted_count = 0

        seen_keys_by_source: dict[str, set[str]] = {}

        with self._connect() as conn:
            for item in listings:
                if item.price is None or item.bedrooms is None:
                    continue

                dedupe_key = make_dedupe_key(item.source, item.url, item.external_id)
                seen_keys_by_source.setdefault(item.source, set()).add(dedupe_key)

                existing = conn.execute(
                    """
                    SELECT id, price, previous_price, price_dropped
                    FROM properties
                    WHERE dedupe_key = ?
                    """,
                    (dedupe_key,),
                ).fetchone()

                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO properties (
                            dedupe_key, external_id, title, price, previous_price,
                            price_dropped, suburb, bedrooms, bathrooms,
                            land_size_display, land_size_sqm, thumbnail_url,
                            source, url, description, property_type,
                            first_seen_date, last_seen_date, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')
                        """,
                        (
                            dedupe_key,
                            item.external_id,
                            item.title,
                            item.price,
                            None,
                            0,
                            item.suburb,
                            item.bedrooms,
                            item.bathrooms,
                            item.land_size_display,
                            item.land_size_sqm,
                            item.thumbnail_url,
                            item.source,
                            item.url,
                            item.description,
                            item.property_type,
                            timestamp,
                            timestamp,
                        ),
                    )
                    new_count += 1
                else:
                    old_price = int(existing["price"])
                    previous_price = existing["previous_price"]
                    price_dropped = int(existing["price_dropped"])

                    if item.price < old_price:
                        previous_price = old_price
                        price_dropped = 1
                        price_drop_count += 1
                    elif item.price > old_price:
                        previous_price = old_price
                        price_dropped = 0

                    conn.execute(
                        """
                        UPDATE properties
                        SET external_id = COALESCE(NULLIF(?, ''), external_id),
                            title = ?,
                            price = ?,
                            previous_price = ?,
                            price_dropped = ?,
                            suburb = ?,
                            bedrooms = ?,
                            bathrooms = COALESCE(?, bathrooms),
                            land_size_display = COALESCE(NULLIF(?, ''), land_size_display),
                            land_size_sqm = COALESCE(?, land_size_sqm),
                            thumbnail_url = COALESCE(NULLIF(?, ''), thumbnail_url),
                            url = ?,
                            description = CASE
                                WHEN length(?) > length(COALESCE(description, '')) THEN ?
                                ELSE description
                            END,
                            property_type = COALESCE(NULLIF(?, ''), property_type),
                            last_seen_date = ?,
                            status = 'active'
                        WHERE id = ?
                        """,
                        (
                            item.external_id,
                            item.title,
                            item.price,
                            previous_price,
                            price_dropped,
                            item.suburb,
                            item.bedrooms,
                            item.bathrooms,
                            item.land_size_display,
                            item.land_size_sqm,
                            item.thumbnail_url,
                            item.url,
                            item.description,
                            item.description,
                            item.property_type,
                            timestamp,
                            existing["id"],
                        ),
                    )
                    updated_count += 1

            # Mark missing active listings as delisted ONLY for sources that succeeded cleanly.
            if succeeded_sources:
                for source in succeeded_sources:
                    seen_keys = seen_keys_by_source.get(source, set())
                    rows = conn.execute(
                        """
                        SELECT id, dedupe_key
                        FROM properties
                        WHERE source = ? AND status = 'active'
                        """,
                        (source,),
                    ).fetchall()
                    to_delist = [
                        (row["id"],)
                        for row in rows
                        if row["dedupe_key"] not in seen_keys
                    ]
                    if to_delist:
                        conn.executemany(
                            "UPDATE properties SET status = 'delisted' WHERE id = ?",
                            to_delist,
                        )
                        delisted_count += len(to_delist)

        return {
            "new": new_count,
            "updated": updated_count,
            "price_dropped": price_drop_count,
            "delisted": delisted_count,
        }

    def record_run(
        self,
        raw_count: int,
        filtered_count: int,
        stats: dict[str, int],
        source_summary: dict[str, Any],
        now: datetime | None = None,
    ) -> None:
        """Persist telemetry for the completed scouting run."""
        timestamp = (now or datetime.now(timezone.utc)).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scrape_runs (
                    run_at, raw_count, filtered_count, new_count,
                    price_drop_count, delisted_count, source_summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    timestamp,
                    raw_count,
                    filtered_count,
                    stats.get("new", 0),
                    stats.get("price_dropped", 0),
                    stats.get("delisted", 0),
                    json.dumps(source_summary),
                ),
            )

    def get_active_properties(self) -> list[dict[str, Any]]:
        """Return all active listings ordered newest-first."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    id, dedupe_key, external_id, title, price, previous_price,
                    price_dropped, suburb, bedrooms, bathrooms,
                    land_size_display, land_size_sqm, thumbnail_url,
                    source, url, description, property_type,
                    first_seen_date, last_seen_date, status
                FROM properties
                WHERE status = 'active'
                ORDER BY first_seen_date DESC, price ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_summary_counts(self) -> dict[str, Any]:
        """Return aggregate active/delisted counts and last run metadata."""
        with self._connect() as conn:
            counts_row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active_count,
                    SUM(CASE WHEN status = 'delisted' THEN 1 ELSE 0 END) AS delisted_count,
                    SUM(CASE WHEN status = 'active' AND price_dropped = 1 THEN 1 ELSE 0 END) AS price_drop_count
                FROM properties
                """
            ).fetchone()
            last_run = conn.execute(
                """
                SELECT run_at, raw_count, filtered_count, new_count, source_summary_json
                FROM scrape_runs
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()

        return {
            "active_count": int(counts_row["active_count"] or 0),
            "delisted_count": int(counts_row["delisted_count"] or 0),
            "price_drop_count": int(counts_row["price_drop_count"] or 0),
            "last_run": dict(last_run) if last_run else None,
        }
