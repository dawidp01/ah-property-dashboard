"""Unit tests for filtering rules, SQLite storage, and dashboard generation."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from build_site import generate_dashboard
from filter import PropertyListing, filter_listings, parse_land_size, parse_price
from storage import PropertyStorage


class FilterTests(unittest.TestCase):
    def test_price_and_land_parsing(self) -> None:
        self.assertEqual(parse_price("R 1 850 000"), 1_850_000)
        self.assertEqual(parse_price("R1.95m"), 1_950_000)
        self.assertIsNone(parse_price("POA"))

        disp, sqm = parse_land_size("2.1 ha")
        self.assertEqual(disp, "2.1 ha")
        self.assertEqual(sqm, 21_000.0)

        disp2, sqm2 = parse_land_size("8 565 m²")
        self.assertEqual(disp2, "8 565 m²")
        self.assertEqual(sqm2, 8565.0)

    def test_accepts_valid_smallholding_with_house(self) -> None:
        raw = [
            PropertyListing(
                title="3 Bedroom House on Smallholding in Laezonia AH",
                price=1_890_000,
                suburb="Laezonia AH",
                bedrooms=3,
                bathrooms=2,
                land_size_display="2.1 ha",
                land_size_sqm=21_000.0,
                thumbnail_url="https://example.com/img.jpg",
                source="Property24",
                url="https://www.property24.com/for-sale/laezonia-ah/centurion/gauteng/10567/114000123",
                description="Neat 3 bedroom family house with borehole and workshop on 2.1 ha agricultural holding.",
                property_type="Agricultural Holding",
            )
        ]
        accepted, rejected = filter_listings(raw)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(len(rejected), 0)
        self.assertEqual(accepted[0].suburb, "Laezonia AH")

    def test_rejects_vacant_land_over_cap_and_zero_beds(self) -> None:
        raw = [
            PropertyListing(
                title="Vacant Land in Mnandi AH",
                price=1_200_000,
                suburb="Mnandi AH",
                bedrooms=0,
                bathrooms=0,
                land_size_display="1.5 ha",
                land_size_sqm=15_000.0,
                thumbnail_url="",
                source="Property24",
                url="https://www.property24.com/for-sale/1",
                description="Vacant land ready to build your dream home.",
                property_type="Agricultural Holding",
            ),
            PropertyListing(
                title="4 Bed House in Raslouw AH",
                price=2_450_000,
                suburb="Raslouw AH",
                bedrooms=4,
                bathrooms=2,
                land_size_display="1 ha",
                land_size_sqm=10_000.0,
                thumbnail_url="",
                source="Private Property",
                url="https://www.privateproperty.co.za/for-sale/2",
                description="Spacious house on 1ha plot.",
                property_type="Smallholding",
            ),
            PropertyListing(
                title="2 Bed Cottage in Mooiplaats",
                price=1_650_000,
                suburb="Mooiplaats",
                bedrooms=2,
                bathrooms=1,
                land_size_display="1.2 ha",
                land_size_sqm=12_000.0,
                thumbnail_url="",
                source="MyProperty",
                url="https://www.myproperty.co.za/for-sale/3",
                description="Lovely cottage in Mooiplaats Pretoria East near Zwavelpoort.",
                property_type="Smallholding",
            ),
            PropertyListing(
                title="2 Bedroom Townhouse",
                price=899_000,
                suburb="Raslouw AH",
                bedrooms=2,
                bathrooms=1,
                land_size_display="110 m²",
                land_size_sqm=110.0,
                thumbnail_url="",
                source="Property24",
                url="https://www.property24.com/for-sale/4",
                description="Modern 2 bedroom townhouse in Raslouw AH complex.",
                property_type="",
            ),
        ]
        accepted, rejected = filter_listings(raw)
        self.assertEqual(len(accepted), 0)
        self.assertEqual(len(rejected), 4)


class StorageAndSiteTests(unittest.TestCase):
    def test_upsert_price_drop_delist_and_html_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "properties.db"
            html_path = Path(tmp) / "index.html"
            storage = PropertyStorage(db_path)

            t1 = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
            t2 = t1 + timedelta(days=2)

            listing = PropertyListing(
                title="3 Bed Smallholding with Borehole",
                price=1_950_000,
                suburb="Mnandi AH",
                bedrooms=3,
                bathrooms=2,
                land_size_display="1.8 ha",
                land_size_sqm=18_000.0,
                thumbnail_url="https://example.com/a.jpg",
                source="Property24",
                url="https://www.property24.com/for-sale/mnandi/999001?utm_source=test",
                description="Existing 3 bedroom house, cottage and borehole.",
            )
            stats1 = storage.upsert_listings([listing], succeeded_sources={"Property24"}, now=t1)
            self.assertEqual(stats1["new"], 1)

            # Price drop on subsequent run
            listing_dropped = PropertyListing(**{**listing.__dict__, "price": 1_790_000})
            stats2 = storage.upsert_listings([listing_dropped], succeeded_sources={"Property24"}, now=t2)
            self.assertEqual(stats2["price_dropped"], 1)

            active = storage.get_active_properties()
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]["price"], 1_790_000)
            self.assertEqual(active[0]["previous_price"], 1_950_000)
            self.assertEqual(active[0]["price_dropped"], 1)

            out = generate_dashboard(db_path=db_path, output_path=html_path, now=t2)
            content = out.read_text(encoding="utf-8")
            self.assertIn("Mnandi AH", content)
            self.assertIn("1790000", content)
            self.assertIn("View Listing", content)
            self.assertIn("Last Updated:", content)


if __name__ == "__main__":
    unittest.main()
