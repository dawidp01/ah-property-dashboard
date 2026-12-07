# Centurion & Laezonia Smallholding Scout

Automated daily property scouting pipeline that searches South African property portals for **Agricultural Holdings (AH) and Smallholdings** around **Laezonia, Mnandi, and Centurion**, enforces strict residential-house and price-cap filtering (`<= R2,000,000`), stores history in SQLite, and publishes a live mobile-friendly static dashboard (`docs/index.html`) via GitHub Pages.

## Strict Filtering Rules

- **Property Type:** Agricultural Holding / Smallholding / Farm.
- **Price Cap:** `R2,000,000` (ZAR) or below (`> 0` and `<= 2,000,000`).
- **Existing House Required:** Rejects `"vacant land"`, `"empty stand"`, `"no house"`, `"plot only"`, `"build your dream"` (when 0 bedrooms), and requires `bedrooms >= 1` plus positive residential keywords (`"house"`, `"bedroom"`, `"dwelling"`, `"cottage"`, `"home"`).
- **Target Areas (~20 km radius around Laezonia / Mnandi):**
  - Laezonia AH, Mnandi AH, Knoppieslaagte, Gerhardsville, Timsrand, Vlakplaats, Olievenhoutbosch outskirts, Raslouw AH, Celtisdal outskirts, Erasmia, Mooiplaats (Centurion side), and Hennops River.

## Project Structure

```text
.
├── .github/workflows/daily_scout.yml   # Daily 05:00 UTC (07:00 SAST) GitHub Action
├── data/properties.db                  # Persistent SQLite database (auto-created)
├── docs/index.html                     # Generated mobile-friendly Tailwind dashboard
├── tests/test_pipeline.py              # Unit tests for filter, storage, and dashboard
├── scraper.py                          # Playwright Chromium scraper across SA portals & Google
├── filter.py                           # Strict price, suburb, vacant-land & dwelling rules
├── storage.py                          # SQLite persistence, deduplication & price-drop tracking
├── build_site.py                       # Static HTML + client-side filter/sort/search generator
├── main.py                             # Pipeline orchestrator
└── requirements.txt
```

## Local Setup & Usage

1. **Install Python 3.11+ and dependencies:**

   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   # Linux / macOS:
   # source .venv/bin/activate

   pip install -r requirements.txt
   python -m playwright install chromium
   ```

2. **Run the full scouting pipeline:**

   ```bash
   python main.py
   ```

   Optional flags:
   - `python main.py --rebuild-only` — regenerate `docs/index.html` from existing `data/properties.db` without scraping.
   - `python main.py --headed` — run Playwright Chromium visibly for debugging.

3. **Run unit tests:**

   ```bash
   python -m unittest discover -s tests -v
   ```

## GitHub Pages & Cloud Automation Setup

1. Create a GitHub repository and push this project to the `main` branch.
2. In GitHub **Settings → Pages**:
   - **Source:** `Deploy from a branch`
   - **Branch:** `main` / `/docs`
3. In GitHub **Settings → Actions → General**, ensure **Workflow permissions** allow **Read and write permissions** (the workflow also declares `contents: write`).
4. The workflow in `.github/workflows/daily_scout.yml` runs automatically every day at `05:00 UTC` (`07:00 SAST`) and can be triggered anytime from the **Actions** tab via **Run workflow** (`workflow_dispatch`).
