"""Static HTML dashboard generator for docs/index.html."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from filter import TARGET_SUBURBS
from storage import DEFAULT_DB_PATH, PropertyStorage

DEFAULT_OUTPUT_PATH = Path("docs/index.html")
SAST = timezone(timedelta(hours=2))


def _parse_iso(dt_str: str | None) -> datetime | None:
    if not dt_str:
        return None
    try:
        dt = datetime.fromisoformat(dt_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _prepare_listings_payload(
    rows: list[dict[str, Any]],
    now_utc: datetime,
) -> list[dict[str, Any]]:
    week_cutoff = now_utc - timedelta(days=7)
    payload: list[dict[str, Any]] = []

    for row in rows:
        first_seen_dt = _parse_iso(row.get("first_seen_date"))
        is_new_this_week = bool(first_seen_dt and first_seen_dt >= week_cutoff)
        date_found_display = (
            first_seen_dt.astimezone(SAST).strftime("%d %b %Y")
            if first_seen_dt
            else "Unknown"
        )
        payload.append(
            {
                "id": row.get("id"),
                "title": row.get("title") or "Agricultural Holding",
                "price": int(row.get("price") or 0),
                "previous_price": int(row["previous_price"]) if row.get("previous_price") else None,
                "price_dropped": bool(row.get("price_dropped")),
                "suburb": row.get("suburb") or "Centurion",
                "bedrooms": int(row.get("bedrooms") or 0),
                "bathrooms": row.get("bathrooms"),
                "land_size_display": row.get("land_size_display") or "Size N/A",
                "land_size_sqm": float(row.get("land_size_sqm") or 0.0),
                "thumbnail_url": row.get("thumbnail_url") or "",
                "source": row.get("source") or "Portal",
                "url": row.get("url") or "#",
                "description": row.get("description") or "",
                "first_seen_date": row.get("first_seen_date") or "",
                "date_found_display": date_found_display,
                "is_new": is_new_this_week,
            }
        )

    return payload


def _safe_json_for_html(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def generate_dashboard(
    db_path: Path | str = DEFAULT_DB_PATH,
    output_path: Path | str = DEFAULT_OUTPUT_PATH,
    now: datetime | None = None,
) -> Path:
    """Read active properties from SQLite and write the responsive HTML dashboard."""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_sast = now_utc.astimezone(SAST)
    last_updated_str = now_sast.strftime("%d %b %Y, %H:%M SAST")

    storage = PropertyStorage(db_path)
    active_rows = storage.get_active_properties()
    summary = storage.get_summary_counts()
    listings_payload = _prepare_listings_payload(active_rows, now_utc)
    suburb_list = list(TARGET_SUBURBS.keys())

    listings_json = _safe_json_for_html(listings_payload)
    suburbs_json = _safe_json_for_html(suburb_list)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Centurion &amp; Laezonia Smallholding Scout (&le; R2M)</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <style>
    .line-clamp-3 {{
      display: -webkit-box;
      -webkit-line-clamp: 3;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }}
  </style>
</head>
<body class="bg-stone-50 text-stone-900 min-h-screen flex flex-col antialiased">
  <!-- Header -->
  <header class="bg-emerald-950 text-white shadow-md">
    <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6">
      <div class="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <div class="inline-flex items-center gap-2 text-emerald-300 text-xs font-semibold uppercase tracking-wider mb-1">
            <span class="inline-block w-2 h-2 rounded-full bg-emerald-400"></span>
            Daily Automated Property Scout
          </div>
          <h1 class="text-2xl sm:text-3xl font-bold tracking-tight">
            Laezonia, Mnandi &amp; Centurion Smallholdings
          </h1>
          <p class="text-emerald-100/80 text-sm mt-1">
            Agricultural Holdings &amp; Smallholdings with Existing Houses &bull; Price Cap: R2,000,000
          </p>
        </div>
        <div class="flex flex-col sm:items-end gap-1 text-sm">
          <div class="inline-flex items-center gap-2 bg-emerald-900/80 border border-emerald-700/60 px-3 py-1.5 rounded-lg text-emerald-100">
            <svg class="w-4 h-4 text-emerald-300 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/>
            </svg>
            <span>Last Updated: <strong class="font-semibold text-white">{last_updated_str}</strong></span>
          </div>
          <span class="text-xs text-emerald-200/70">
            Active DB: {summary["active_count"]} &bull; Delisted: {summary["delisted_count"]}
          </span>
        </div>
      </div>

      <!-- Summary Stat Cards -->
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-6">
        <div class="bg-emerald-900/60 border border-emerald-800/70 rounded-xl p-3">
          <div class="text-xs text-emerald-200/80">Active Matching</div>
          <div id="stat-total" class="text-xl font-bold text-white mt-0.5">{len(listings_payload)}</div>
        </div>
        <div class="bg-emerald-900/60 border border-emerald-800/70 rounded-xl p-3">
          <div class="text-xs text-emerald-200/80">New This Week</div>
          <div id="stat-new" class="text-xl font-bold text-amber-300 mt-0.5">0</div>
        </div>
        <div class="bg-emerald-900/60 border border-emerald-800/70 rounded-xl p-3">
          <div class="text-xs text-emerald-200/80">Price Drops</div>
          <div id="stat-drops" class="text-xl font-bold text-rose-300 mt-0.5">0</div>
        </div>
        <div class="bg-emerald-900/60 border border-emerald-800/70 rounded-xl p-3">
          <div class="text-xs text-emerald-200/80">Lowest Price</div>
          <div id="stat-lowest" class="text-xl font-bold text-emerald-300 mt-0.5">—</div>
        </div>
      </div>
    </div>
  </header>

  <!-- Main Content -->
  <main class="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-6">
    <!-- Controls Panel -->
    <section class="bg-white rounded-2xl shadow-sm border border-stone-200 p-4 sm:p-5 mb-6 space-y-4">
      <div class="flex flex-col md:flex-row gap-3">
        <!-- Search Input -->
        <div class="relative flex-1">
          <svg class="w-5 h-5 text-stone-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M21 21l-4.35-4.35m1.85-5.15a7 7 0 11-14 0 7 7 0 0114 0z"/>
          </svg>
          <input
            id="search-input"
            type="search"
            placeholder="Search keywords (e.g. borehole, cottage, workshop, solar, electric fence)..."
            class="w-full pl-11 pr-4 py-2.5 rounded-xl border border-stone-300 bg-stone-50 focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600 focus:border-emerald-600 text-sm"
          />
        </div>

        <!-- Sort Dropdown -->
        <div class="flex items-center gap-2 shrink-0">
          <label for="sort-select" class="text-xs font-semibold uppercase tracking-wide text-stone-500 whitespace-nowrap">
            Sort by
          </label>
          <select
            id="sort-select"
            class="rounded-xl border border-stone-300 bg-stone-50 px-3.5 py-2.5 text-sm font-medium text-stone-800 focus:outline-none focus:ring-2 focus:ring-emerald-600"
          >
            <option value="newest">Newest Found</option>
            <option value="price_asc">Lowest Price</option>
            <option value="land_desc">Largest Land Size</option>
          </select>
        </div>
      </div>

      <!-- Quick Status Toggles + Suburb Filter Pills -->
      <div class="space-y-2.5">
        <div class="flex flex-wrap items-center gap-2">
          <button
            id="toggle-new"
            type="button"
            class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold border transition cursor-pointer bg-white border-stone-300 text-stone-700 hover:border-amber-500"
          >
            <span class="w-2 h-2 rounded-full bg-amber-500"></span>
            New This Week
          </button>
          <button
            id="toggle-drops"
            type="button"
            class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold border transition cursor-pointer bg-white border-stone-300 text-stone-700 hover:border-rose-500"
          >
            <span class="w-2 h-2 rounded-full bg-rose-500"></span>
            Price Drops
          </button>
          <button
            id="reset-filters"
            type="button"
            class="ml-auto text-xs font-medium text-emerald-700 hover:text-emerald-900 underline hidden"
          >
            Reset all filters
          </button>
        </div>

        <div id="suburb-pills" class="flex flex-wrap gap-2 pt-1"></div>
      </div>
    </section>

    <!-- Results Header -->
    <div class="flex items-center justify-between mb-4 px-1">
      <p id="results-count" class="text-sm text-stone-600 font-medium"></p>
    </div>

    <!-- Property Grid -->
    <section id="property-grid" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6"></section>

    <!-- Empty State -->
    <section id="empty-state" class="hidden bg-white rounded-2xl border border-stone-200 p-10 text-center max-w-xl mx-auto my-8">
      <svg class="w-12 h-12 text-stone-400 mx-auto mb-3" fill="none" stroke="currentColor" stroke-width="1.5" viewBox="0 0 24 24">
        <path stroke-linecap="round" stroke-linejoin="round" d="M3 10.5L12 3l9 7.5V20a1 1 0 01-1 1h-5.5v-6h-5v6H4a1 1 0 01-1-1v-9.5z"/>
      </svg>
      <h2 class="text-lg font-semibold text-stone-800">No matching smallholdings found</h2>
      <p id="empty-message" class="text-sm text-stone-500 mt-1">
        Try clearing your search keyword or selecting "All Suburbs".
      </p>
      <button
        id="empty-reset-btn"
        type="button"
        class="mt-4 inline-flex items-center px-4 py-2 rounded-xl bg-emerald-700 text-white text-sm font-medium hover:bg-emerald-800 transition"
      >
        Show All Active Listings
      </button>
    </section>
  </main>

  <footer class="border-t border-stone-200 bg-white mt-12">
    <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-5 flex flex-col sm:flex-row items-center justify-between gap-2 text-xs text-stone-500">
      <span>Centurion Smallholding Scout &bull; Automated daily scan at 07:00 SAST</span>
      <span>Strict filter: AH / Smallholding / Farm &bull; Existing House (&ge; 1 bed) &bull; &le; R2,000,000</span>
    </div>
  </footer>

  <script id="listings-data" type="application/json">{listings_json}</script>
  <script id="suburbs-data" type="application/json">{suburbs_json}</script>

  <script>
    (function () {{
      const listings = JSON.parse(document.getElementById("listings-data").textContent || "[]");
      const targetSuburbs = JSON.parse(document.getElementById("suburbs-data").textContent || "[]");

      const state = {{
        suburb: "All",
        onlyNew: false,
        onlyDrops: false,
        query: "",
        sort: "newest",
      }};

      const searchInput = document.getElementById("search-input");
      const sortSelect = document.getElementById("sort-select");
      const toggleNewBtn = document.getElementById("toggle-new");
      const toggleDropsBtn = document.getElementById("toggle-drops");
      const resetFiltersBtn = document.getElementById("reset-filters");
      const emptyResetBtn = document.getElementById("empty-reset-btn");
      const suburbPillsEl = document.getElementById("suburb-pills");
      const gridEl = document.getElementById("property-grid");
      const emptyEl = document.getElementById("empty-state");
      const emptyMsgEl = document.getElementById("empty-message");
      const resultsCountEl = document.getElementById("results-count");

      function escapeHtml(str) {{
        return String(str ?? "")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;")
          .replace(/'/g, "&#039;");
      }}

      function formatZar(amount) {{
        if (!amount || amount <= 0) return "Price N/A";
        return "R " + Number(amount).toLocaleString("en-ZA").replace(/,/g, " ");
      }}

      function updateSummaryStats() {{
        const newCount = listings.filter((x) => x.is_new).length;
        const dropCount = listings.filter((x) => x.price_dropped).length;
        const prices = listings.map((x) => x.price).filter((p) => p > 0);
        const lowest = prices.length ? formatZar(Math.min(...prices)) : "—";

        document.getElementById("stat-total").textContent = listings.length;
        document.getElementById("stat-new").textContent = newCount;
        document.getElementById("stat-drops").textContent = dropCount;
        document.getElementById("stat-lowest").textContent = lowest;
      }}

      function renderSuburbPills() {{
        const counts = {{}};
        for (const item of listings) {{
          counts[item.suburb] = (counts[item.suburb] || 0) + 1;
        }}

        const pillNames = ["All", ...targetSuburbs];
        suburbPillsEl.innerHTML = pillNames
          .map((name) => {{
            const count = name === "All" ? listings.length : (counts[name] || 0);
            const active = state.suburb === name;
            const cls = active
              ? "bg-emerald-700 text-white border-emerald-700 shadow-sm"
              : count > 0 || name === "All"
              ? "bg-stone-100 text-stone-700 border-stone-200 hover:bg-stone-200"
              : "bg-stone-50 text-stone-400 border-stone-200 hover:bg-stone-100";
            return `
              <button
                type="button"
                data-suburb="${{escapeHtml(name)}}"
                class="suburb-pill inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium border transition cursor-pointer ${{cls}}"
              >
                <span>${{escapeHtml(name === "All" ? "All Suburbs" : name)}}</span>
                <span class="px-1.5 py-0.5 rounded-full text-[11px] ${{active ? "bg-emerald-800 text-emerald-100" : "bg-white/80 text-stone-600"}}">${{count}}</span>
              </button>
            `;
          }})
          .join("");

        suburbPillsEl.querySelectorAll(".suburb-pill").forEach((btn) => {{
          btn.addEventListener("click", () => {{
            state.suburb = btn.getAttribute("data-suburb") || "All";
            render();
          }});
        }});
      }}

      function updateToggleStyles() {{
        if (state.onlyNew) {{
          toggleNewBtn.className = "inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold border transition cursor-pointer bg-amber-500 text-white border-amber-500 shadow-sm";
        }} else {{
          toggleNewBtn.className = "inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold border transition cursor-pointer bg-white border-stone-300 text-stone-700 hover:border-amber-500";
        }}

        if (state.onlyDrops) {{
          toggleDropsBtn.className = "inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold border transition cursor-pointer bg-rose-600 text-white border-rose-600 shadow-sm";
        }} else {{
          toggleDropsBtn.className = "inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold border transition cursor-pointer bg-white border-stone-300 text-stone-700 hover:border-rose-500";
        }}

        const hasActiveFilter =
          state.suburb !== "All" || state.onlyNew || state.onlyDrops || state.query.trim() !== "";
        resetFiltersBtn.classList.toggle("hidden", !hasActiveFilter);
      }}

      function getFilteredSortedListings() {{
        const q = state.query.trim().toLowerCase();
        const filtered = listings.filter((item) => {{
          if (state.suburb !== "All" && item.suburb !== state.suburb) return false;
          if (state.onlyNew && !item.is_new) return false;
          if (state.onlyDrops && !item.price_dropped) return false;
          if (q) {{
            const hay = `${{item.title}} ${{item.suburb}} ${{item.description}} ${{item.source}}`.toLowerCase();
            if (!hay.includes(q)) return false;
          }}
          return true;
        }});

        filtered.sort((a, b) => {{
          if (state.sort === "price_asc") {{
            return (a.price || 0) - (b.price || 0);
          }}
          if (state.sort === "land_desc") {{
            return (b.land_size_sqm || 0) - (a.land_size_sqm || 0);
          }}
          return String(b.first_seen_date).localeCompare(String(a.first_seen_date));
        }});

        return filtered;
      }}

      const FALLBACK_SVG =
        "data:image/svg+xml;utf8," +
        encodeURIComponent(
          '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" fill="none">' +
            '<rect width="640" height="360" fill="#ecfdf5"/>' +
            '<path d="M0 285 Q160 245 320 275 T640 260 L640 360 L0 360 Z" fill="#a7f3d0"/>' +
            '<path d="M220 220 L320 140 L420 220 V290 H220 Z" fill="#065f46"/>' +
            '<rect x="295" y="235" width="50" height="55" fill="#d1fae5"/>' +
            '<text x="320" y="330" text-anchor="middle" fill="#065f46" font-family="sans-serif" font-size="18" font-weight="600">Smallholding Listing</text>' +
          "</svg>"
        );

      function renderCard(item) {{
        const thumb = item.thumbnail_url ? escapeHtml(item.thumbnail_url) : FALLBACK_SVG;
        const bathText = item.bathrooms !== null && item.bathrooms !== undefined ? `${{item.bathrooms}} Bath` : "Bath N/A";
        const prevPriceHtml =
          item.price_dropped && item.previous_price
            ? `<span class="text-xs text-stone-400 line-through ml-2">${{formatZar(item.previous_price)}}</span>`
            : "";

        const badges = [];
        if (item.is_new) {{
          badges.push(
            '<span class="px-2.5 py-1 rounded-md text-[11px] font-bold uppercase tracking-wide bg-amber-400 text-stone-950 shadow">NEW</span>'
          );
        }}
        if (item.price_dropped) {{
          badges.push(
            '<span class="px-2.5 py-1 rounded-md text-[11px] font-bold uppercase tracking-wide bg-rose-600 text-white shadow">PRICE DROP</span>'
          );
        }}

        return `
          <article class="bg-white rounded-2xl border border-stone-200 shadow-sm hover:shadow-md transition overflow-hidden flex flex-col">
            <div class="relative aspect-[16/10] bg-stone-100 overflow-hidden">
              <img
                src="${{thumb}}"
                alt="${{escapeHtml(item.title)}}"
                loading="lazy"
                onerror="this.onerror=null;this.src='${{FALLBACK_SVG}}';"
                class="w-full h-full object-cover"
              />
              <div class="absolute top-3 left-3 flex flex-wrap gap-1.5">
                ${{badges.join("")}}
              </div>
              <span class="absolute top-3 right-3 px-2.5 py-1 rounded-md text-[11px] font-semibold bg-stone-900/75 text-white backdrop-blur-sm">
                ${{escapeHtml(item.source)}}
              </span>
            </div>

            <div class="p-4 sm:p-5 flex-1 flex flex-col">
              <div class="flex items-baseline flex-wrap">
                <span class="text-2xl font-extrabold text-emerald-900 tracking-tight">${{formatZar(item.price)}}</span>
                ${{prevPriceHtml}}
              </div>

              <h3 class="text-base font-bold text-stone-900 mt-1.5 leading-snug">
                ${{escapeHtml(item.title)}}
              </h3>

              <div class="flex items-center gap-1.5 text-xs font-semibold text-emerald-700 mt-1.5">
                <svg class="w-4 h-4 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M12 21s-6-5.686-6-10a6 6 0 1112 0c0 4.314-6 10-6 10z"/>
                  <circle cx="12" cy="11" r="2.2"/>
                </svg>
                <span>${{escapeHtml(item.suburb)}}</span>
              </div>

              <!-- Specs Row -->
              <div class="grid grid-cols-3 gap-2 my-3.5 py-2.5 px-3 rounded-xl bg-stone-50 border border-stone-100 text-xs font-medium text-stone-700">
                <div class="flex items-center gap-1.5">
                  <span class="text-stone-400">🛏</span>
                  <span>${{item.bedrooms}} Bed</span>
                </div>
                <div class="flex items-center gap-1.5">
                  <span class="text-stone-400">🛁</span>
                  <span>${{escapeHtml(bathText)}}</span>
                </div>
                <div class="flex items-center gap-1.5 truncate" title="${{escapeHtml(item.land_size_display)}}">
                  <span class="text-stone-400">🌿</span>
                  <span class="truncate">${{escapeHtml(item.land_size_display)}}</span>
                </div>
              </div>

              <p class="text-xs text-stone-600 line-clamp-3 flex-1">
                ${{escapeHtml(item.description || "Agricultural holding / smallholding with existing dwelling.")}}
              </p>

              <div class="mt-4 pt-3.5 border-t border-stone-100 flex items-center justify-between gap-3">
                <span class="text-xs text-stone-400">Found ${{escapeHtml(item.date_found_display)}}</span>
                <a
                  href="${{escapeHtml(item.url)}}"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-semibold transition shadow-sm"
                >
                  <span>View Listing</span>
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M14 5l7 7m0 0l-7 7m7-7H3"/>
                  </svg>
                </a>
              </div>
            </div>
          </article>
        `;
      }}

      function render() {{
        renderSuburbPills();
        updateToggleStyles();
        const items = getFilteredSortedListings();

        resultsCountEl.textContent = `Showing ${{items.length}} of ${{listings.length}} active smallholding${{listings.length === 1 ? "" : "s"}}`;

        if (items.length === 0) {{
          gridEl.innerHTML = "";
          emptyEl.classList.remove("hidden");
          if (listings.length === 0) {{
            emptyMsgEl.textContent =
              "No active properties are currently stored in data/properties.db. Portals may have been blocked or returned zero qualifying smallholdings under R2,000,000.";
            emptyResetBtn.classList.add("hidden");
          }} else {{
            emptyMsgEl.textContent = "Try clearing your search keyword or selecting \\"All Suburbs\\".";
            emptyResetBtn.classList.remove("hidden");
          }}
          return;
        }}

        emptyEl.classList.add("hidden");
        gridEl.innerHTML = items.map(renderCard).join("");
      }}

      function resetAll() {{
        state.suburb = "All";
        state.onlyNew = false;
        state.onlyDrops = false;
        state.query = "";
        searchInput.value = "";
        render();
      }}

      searchInput.addEventListener("input", (e) => {{
        state.query = e.target.value || "";
        render();
      }});

      sortSelect.addEventListener("change", (e) => {{
        state.sort = e.target.value;
        render();
      }});

      toggleNewBtn.addEventListener("click", () => {{
        state.onlyNew = !state.onlyNew;
        render();
      }});

      toggleDropsBtn.addEventListener("click", () => {{
        state.onlyDrops = !state.onlyDrops;
        render();
      }});

      resetFiltersBtn.addEventListener("click", resetAll);
      emptyResetBtn.addEventListener("click", resetAll);

      updateSummaryStats();
      render();
    }})();
  </script>
</body>
</html>
"""

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


if __name__ == "__main__":
    path = generate_dashboard()
    print(f"Generated dashboard at {path}")
