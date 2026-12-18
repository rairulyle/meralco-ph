# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.1.1] - 2026-12-18

### Fixed

- Rates load again from November 2026 onward. MERALCO moved its PDFs, so they are now found through the [rates archive page](https://www.meralco.com.ph/governance/regulatory/rates-archive). ([#13](https://github.com/rairulyle/meralco-ph/issues/13))
- A corrected PDF republished by MERALCO is downloaded again instead of being served from the cache.
- A PDF listed under the wrong month is ignored.

## [2.1.0] - 2026-09-21

### Added

- Generation charge (PHP/kWh): new `sensor.meralco_generation_charge` in `mqtt` mode and a `generation_charge` field in all `/rates` responses. ([#9](https://github.com/rairulyle/meralco-ph/issues/9))

### Fixed

- `kwh_levels` is now a multi-select in the add-on UI. Saving it from the form no longer fails with "Invalid list for option 'kwh_levels'". Existing configs keep working. ([#8](https://github.com/rairulyle/meralco-ph/issues/8))
- Rate sensor no longer declares the `monetary` device class, which conflicted with `state_class: measurement` in Home Assistant. ([#10](https://github.com/rairulyle/meralco-ph/pull/10))

## [2.0.4] - 2026-06-16

### Fixed

- Add-on `config.yaml` version now matches the published image, so Home Assistant installs and updates correctly. The 2.0.3 add-on image shipped with a stale version and could fail to install.

## [2.0.3] - 2026-06-10

### Changed

- HA Add-on image is now a single multi-arch package (`meralco-ph-addon`) replacing the per-arch `amd64-meralco-ph` and `aarch64-meralco-ph` packages.

## [2.0.2] - 2026-04-22

### Changed

- Add-on now pulls a pre-built image from GHCR instead of building locally. Installs and updates are faster and the Rebuild button is replaced with Reinstall.
- Standalone Docker image is now multi-arch (amd64 + aarch64). `docker pull ghcr.io/rairulyle/meralco-ph:latest` works on ARM hosts.

## [2.0.1] - 2026-04-11

### Fixed

- Home Assistant add-on now installs correctly (added missing `repository.yaml`).
- Add-on no longer crashes on startup with `No MQTT broker available`.
- Add-on icon (`icon.png`) shown in the HA add-on store.

### Changed

- Renamed add-on to `MERALCO PH`.
- Replaced "scrape" wording with "parse" in user-facing docs and the HA device model field.

## [2.0.0] - 2026-04-11

### Changed

- **BREAKING**: Switched from web scraping to PDF-based rate parsing. Data source is MERALCO's official `residential_bills.pdf`, their own pre-computed bill table containing per-kWh rates at 15 consumption levels
- **BREAKING**: API routes now accept kWh consumption levels (`/rates/200`, `/rates/500`, etc.) instead of news article metadata
- Rates match MERALCO's published "typical household" article
- New routes: `/rates`, `/rates/typical`, `/rates/<kwh>`
- Response entries: `{kwh, rate, rate_change, rate_change_percent, trend}`
- Month-over-month rate changes computed by diffing current and previous month PDFs
- Standardized response shape with `success`, `error`, `warning`, `date`, `data`, `meta`
- Renamed `src/scraper.py` to `src/parser.py`
- Docker image significantly smaller (no Chromium dependency)
- The standalone GHCR image now builds from `Dockerfile.standalone`. The root `Dockerfile` is the Home Assistant add-on Dockerfile. The standalone image content and entrypoint are unchanged.

### Added

- `parse_residential_bills()` parser
- `/rates/<kwh>` routes for 15 consumption levels (50, 70, 100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1500, 3000, 5000)
- `/rates/typical` as an alias for `/rates/200`
- Home Assistant Supervisor add-on. Install via the HA add-on store by adding the repository URL.
- Two add-on modes: `mqtt` (default, auto-publishes sensors via Home Assistant MQTT discovery) and `rest` (runs the existing Flask API on port 5000 for `rest:` integration users).
- `kwh_levels` add-on option lets users expose multiple consumption levels as sensors (e.g. `[200, 300]`). Each level publishes four sensors under one device: rate, rate change, rate change percent, and trend. The 200 kWh "typical" baseline is always exposed with unsuffixed entity IDs (`sensor.meralco_rate`, etc.) so existing dashboards stay stable when other levels are added or removed.
- Auto-discovery of MQTT broker credentials via the Supervisor service API. Users never type broker credentials.

### Removed

- pyppeteer and beautifulsoup4 dependencies (replaced by pdfplumber)
- `raw_text` field from response

## [1.1.2] - 2026-02-21

### Fixed

- Updated rate page URL pattern to match MERALCO change: `higher-residential-rates-{month}-{year}` and `lower-residential-rates-{month}-{year}`

### Changed

- Added `docs/thoughts/` to `.gitignore` for local AI agent notes

## [1.1.1] - 2026-02-01

### Fixed

- Fixed infinite scraping loop when current month rates are unavailable by caching fallback data with a 1-hour retry interval
- Added fetch lock to prevent concurrent requests from spawning multiple Chromium browsers
- Fixed tests to use mocked dates instead of depending on the current month

## [1.1.0] - 2026-01-16

### Added

- Disable cache when current month data is unavailable and fallback to previous month data
- Test suite for improved code quality

### Changed

- Restructured project folder organization
- Refactored scraper to use parallel fetching for improved performance
- Updated URL format to prefer no year for 2026 and beyond
- Docker build now uses pyppeteer for smaller image size

## [1.0.0] - 2025-12-22

### Added

- Standardized API response format for consistent data structure
- Docker workflow for automated builds and publishing
- Cache expiration at the start of each month to ensure fresh data retrieval
- Home Assistant integration example with REST to sensor configuration

### Changed

- Optimized scraper to only open Chromium browser when HTTP HEAD request returns 200
- Improved logging with better formatting and production server preferences
- Docker image now uses `latest` tag
- Project renamed to `meralco-ph` for consistency

### Documentation

- Updated README with improved SEO keywords and formatting
- Added setup instructions and improvements
- Added Home Assistant sample configuration (REST to sensor)
- Standardized README format
- Added project signature
- Removed redundant sentence about MERALCO

[2.1.1]: https://github.com/rairulyle/meralco-ph/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/rairulyle/meralco-ph/compare/v2.0.4...v2.1.0
[2.0.4]: https://github.com/rairulyle/meralco-ph/compare/v2.0.3...v2.0.4
[2.0.3]: https://github.com/rairulyle/meralco-ph/compare/v2.0.2...v2.0.3
[2.0.2]: https://github.com/rairulyle/meralco-ph/compare/v2.0.1...v2.0.2
[2.0.1]: https://github.com/rairulyle/meralco-ph/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/rairulyle/meralco-ph/compare/v1.1.2...v2.0.0
[1.1.2]: https://github.com/rairulyle/meralco-ph/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/rairulyle/meralco-ph/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/rairulyle/meralco-ph/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/rairulyle/meralco-ph/releases/tag/v1.0.0
