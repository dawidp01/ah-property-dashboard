"""Orchestrator for daily South African smallholding scouting pipeline."""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path

from build_site import DEFAULT_OUTPUT_PATH, generate_dashboard
from filter import filter_listings
from scraper import run_scraper
from storage import DEFAULT_DB_PATH, PropertyStorage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("smallholding_scout")


def run_pipeline(
    db_path: Path = DEFAULT_DB_PATH,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    headless: bool = True,
    rebuild_only: bool = False,
) -> int:
    """Execute scraping, strict filtering, SQLite persistence, and HTML generation."""
    storage = PropertyStorage(db_path)

    if not rebuild_only:
        logger.info("Starting multi-portal Playwright scrape...")
        report = run_scraper(headless=headless)

        for source_name, src_res in report.source_results.items():
            logger.info(
                "Source %-16s | status=%-20s | raw=%d | urls=%d%s",
                source_name,
                src_res.status,
                len(src_res.listings),
                src_res.urls_checked,
                f" | {src_res.error_message}" if src_res.error_message else "",
            )

        accepted, rejected = filter_listings(report.listings)
        reason_counts = Counter(reason.split(":")[0] for _, reason in rejected)
        logger.info(
            "Filtering complete: %d raw -> %d accepted, %d rejected %s",
            len(report.listings),
            len(accepted),
            len(rejected),
            dict(reason_counts),
        )

        stats = storage.upsert_listings(
            accepted,
            succeeded_sources=report.succeeded_sources,
        )
        storage.record_run(
            raw_count=len(report.listings),
            filtered_count=len(accepted),
            stats=stats,
            source_summary=report.summary_dict(),
        )
        logger.info(
            "Database updated (%s): new=%d, updated=%d, price_dropped=%d, delisted=%d",
            db_path,
            stats["new"],
            stats["updated"],
            stats["price_dropped"],
            stats["delisted"],
        )
    else:
        logger.info("Rebuild-only mode: skipping scrape, reading existing database %s", db_path)

    dashboard_path = generate_dashboard(db_path=db_path, output_path=output_path)
    summary = storage.get_summary_counts()
    logger.info(
        "Dashboard generated at %s (active=%d, delisted=%d, price_drops=%d)",
        dashboard_path,
        summary["active_count"],
        summary["delisted_count"],
        summary["price_drop_count"],
    )
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scout Centurion/Laezonia/Mnandi smallholdings <= R2M and build GitHub Pages dashboard."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Path to SQLite database (default: data/properties.db)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Path to generated HTML dashboard (default: docs/index.html)",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Run Chromium in headed mode instead of headless",
    )
    parser.add_argument(
        "--rebuild-only",
        action="store_true",
        help="Skip scraping and rebuild docs/index.html from existing SQLite DB",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    sys.exit(
        run_pipeline(
            db_path=args.db,
            output_path=args.output,
            headless=not args.headed,
            rebuild_only=args.rebuild_only,
        )
    )
