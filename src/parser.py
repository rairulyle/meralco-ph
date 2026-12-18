"""
MERALCO API - Residential Bills PDF Parser

Parses the monthly residential bills PDF from MERALCO, which contains
pre-computed per-kWh rates at 15 consumption levels (50, 70, 100, 200, ...,
5000 kWh). These rates match MERALCO's published "typical household" figure
1:1 with no VAT math or franchise tax estimation required.

The PDF for each month is located through MERALCO's rates archive page,
because the file names are not predictable.
"""

import calendar
import hashlib
import io
import logging
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from typing import Literal, TypedDict

import pdfplumber
from dateutil.relativedelta import relativedelta

logger = logging.getLogger(__name__)

RATES_ARCHIVE_URL = "https://www.meralco.com.ph/governance/regulatory/rates-archive"
ARCHIVE_CATEGORY = "typical-consumption-level"

PDF_CACHE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), ".cache", "pdf"
)

PdfRow = list[str | None]

ArchiveIndex = dict[tuple[int, int], str]

Trend = Literal["up", "down", "stable"]


class ParsedRate(TypedDict):
    kwh: int
    rate: float


class RateEntry(TypedDict):
    kwh: int
    rate: float
    rate_change: float | None
    rate_change_percent: float | None
    trend: Trend | None


class MeralcoRatesMeta(TypedDict):
    timestamp: str
    source: str | None


class MeralcoRatesResult(TypedDict):
    success: bool
    error: str | None
    warning: str | None
    date: str | None
    generation_charge: float | None
    data: list[RateEntry] | None
    meta: MeralcoRatesMeta


class _ParsedMonth(TypedDict):
    entries: list[ParsedRate]
    generation_charge: float | None
    billing_date: str | None


_MONTH_INDEX = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}

MONTH_REGEX = re.compile(
    "(" + "|".join(name for name in calendar.month_name if name) + r")\s+(\d{4})",
    re.IGNORECASE,
)


def _month_key(match: re.Match[str]) -> tuple[int, int]:
    """Convert a MONTH_REGEX match to a (year, month) pair."""
    return int(match.group(2)), _MONTH_INDEX[match.group(1).lower()]


class _RatesArchiveParser(HTMLParser):
    """Collect the residential bills PDF link for each month of the archive page.

    Every document is an <li data-category="..."> whose <h3> holds one link
    labelled with the month, e.g. "December 2026". Other categories reuse the
    same markup and labels, so only ARCHIVE_CATEGORY entries are read.
    """

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.documents: ArchiveIndex = {}
        self._base_url = base_url
        self._in_category = False
        self._in_heading = False
        self._href: str | None = None
        self._label: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "li":
            self._in_category = attributes.get("data-category") == ARCHIVE_CATEGORY
            self._in_heading = False
            self._href = None
        elif tag == "h3":
            self._in_heading = self._in_category
        elif tag == "a" and self._in_heading:
            self._href = attributes.get("href")
            self._label = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._label.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "li":
            self._in_category = False
            self._in_heading = False
        elif tag == "h3":
            self._in_heading = False
        elif tag == "a" and self._href is not None:
            match = MONTH_REGEX.search(" ".join("".join(self._label).split()))
            if match and self._href:
                self.documents.setdefault(
                    _month_key(match), urllib.parse.urljoin(self._base_url, self._href)
                )
            self._href = None


def parse_rates_archive(html: str, base_url: str) -> ArchiveIndex:
    """Map (year, month) to the absolute residential bills PDF URL."""
    parser = _RatesArchiveParser(base_url)
    parser.feed(html)
    parser.close()
    return parser.documents


def fetch_rates_archive() -> ArchiveIndex | None:
    """Download the rates archive page and index its residential bills PDFs."""
    try:
        logger.info("Fetching rates archive: %s", RATES_ARCHIVE_URL)
        with urllib.request.urlopen(RATES_ARCHIVE_URL, timeout=30) as response:
            html = response.read().decode("utf-8", errors="replace")
    except Exception as e:
        logger.error(
            "Failed to load the MERALCO rates archive %s: %s", RATES_ARCHIVE_URL, e
        )
        return None

    documents = parse_rates_archive(html, RATES_ARCHIVE_URL)
    if not documents:
        logger.error(
            'The MERALCO rates archive %s lists no "%s" documents; '
            "the page markup may have changed",
            RATES_ARCHIVE_URL,
            ARCHIVE_CATEGORY,
        )
        return None
    return documents


NON_LIFELINE_MARKER = "For Non-Lifeline Customers"
GENERATION_CHARGE_HEADER = "generation charge"


def _last_non_lifeline_start(rows: list[PdfRow]) -> int | None:
    starts = [
        i
        for i, row in enumerate(rows)
        if row and (row[0] or "").strip() == NON_LIFELINE_MARKER
    ]
    return starts[-1] if starts else None


def _parse_number(cell: str | None) -> float | None:
    """Parse a PDF numeric cell, which may contain stray whitespace (e.g. '1 3.8161')."""
    try:
        return float((cell or "").strip().replace(" ", "").replace(",", ""))
    except ValueError:
        return None


def parse_residential_bills(rows: list[PdfRow]) -> list[ParsedRate]:
    """Extract per-kWh rates from the 'For Non-Lifeline Customers' rate section.

    Finds the LAST occurrence of 'For Non-Lifeline Customers' and reads
    numeric rows that follow until hitting a non-numeric first column.
    The last column of each row is the final per-kWh rate, which may
    contain stray whitespace (e.g. '1 3.8161') that must be stripped.
    """
    start = _last_non_lifeline_start(rows)
    if start is None:
        return []

    result: list[ParsedRate] = []
    for row in rows[start + 1 :]:
        if not row:
            continue
        first = (row[0] or "").strip()
        if not first.isdigit():
            break
        rate = _parse_number(row[-1])
        if rate is None:
            continue
        result.append({"kwh": int(first), "rate": rate})
    return result


def parse_generation_charge(rows: list[PdfRow]) -> float | None:
    """Extract the per-kWh Generation Charge from the 'For Non-Lifeline Customers'
    rate section. The charge is identical at every consumption level, so the
    first numeric row is used. The column is located via the table header.
    """
    start = _last_non_lifeline_start(rows)
    if start is None:
        return None

    column = next(
        (
            i
            for row in rows
            for i, cell in enumerate(row)
            if " ".join((cell or "").split()).lower() == GENERATION_CHARGE_HEADER
        ),
        None,
    )
    if column is None:
        return None

    return next(
        (
            _parse_number(row[column])
            for row in rows[start + 1 :]
            if len(row) > column and (row[0] or "").strip().isdigit()
        ),
        None,
    )


def compute_rate_changes(
    current_entries: list[ParsedRate], previous_entries: list[ParsedRate] | None
) -> list[RateEntry]:
    """Add rate_change, rate_change_percent, and trend to each entry by
    comparing with the previous month's rate at the same kWh level.
    """
    prev_map = {e["kwh"]: e["rate"] for e in (previous_entries or [])}
    result: list[RateEntry] = []
    for entry in current_entries:
        prev_rate = prev_map.get(entry["kwh"])
        change: float | None
        pct: float | None
        trend: Trend | None
        if prev_rate is not None:
            change = round(entry["rate"] - prev_rate, 4)
            pct = round((change / prev_rate) * 100, 2) if prev_rate else None
            if change > 0:
                trend = "up"
            elif change < 0:
                trend = "down"
            else:
                trend = "stable"
        else:
            change = None
            pct = None
            trend = None
        result.append(
            {
                "kwh": entry["kwh"],
                "rate": entry["rate"],
                "rate_change": change,
                "rate_change_percent": pct,
                "trend": trend,
            }
        )
    return result


def _get_cache_path(url: str) -> str:
    """Cache file for a PDF URL: readable stem plus a hash of the whole URL.

    The hash covers the folder and the "?v=" query, so a corrected PDF
    published under the same name is downloaded again.
    """
    name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", name.removesuffix(".pdf")).strip("-")
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    return os.path.join(PDF_CACHE_DIR, f"{stem[:60] or 'bills'}-{digest}.pdf")


def download_pdf(url: str) -> bytes | None:
    """Download PDF from URL with disk caching. Returns bytes or None on failure."""
    cache_path = _get_cache_path(url)

    if os.path.exists(cache_path):
        logger.info("Using cached PDF: %s", cache_path)
        with open(cache_path, "rb") as f:
            return f.read()

    try:
        logger.info("Downloading PDF: %s", url)
        os.makedirs(PDF_CACHE_DIR, exist_ok=True)
        with urllib.request.urlopen(url, timeout=30) as response:
            pdf_bytes: bytes = response.read()
        with open(cache_path, "wb") as f:
            f.write(pdf_bytes)
        return pdf_bytes
    except Exception as e:
        logger.error("Failed to download PDF from %s: %s", url, e)
        return None


def _cleanup_old_pdfs(keep_urls: list[str]) -> None:
    """Remove cached files that do not belong to the keep list."""
    if not os.path.exists(PDF_CACHE_DIR):
        return

    keep_filenames = {os.path.basename(_get_cache_path(url)) for url in keep_urls}

    for filename in os.listdir(PDF_CACHE_DIR):
        filepath = os.path.join(PDF_CACHE_DIR, filename)
        if filename not in keep_filenames and os.path.isfile(filepath):
            logger.info("Cleaning up old cached PDF: %s", filename)
            os.remove(filepath)


def _format_billing_date(match: re.Match[str]) -> str:
    """Convert a MONTH_REGEX match to a MM/YYYY string."""
    year, month = _month_key(match)
    return f"{month:02d}/{year}"


def _extract_billing_date(rows: list[PdfRow]) -> str | None:
    """Extract billing date as MM/YYYY from the PDF rows.

    The residential_bills PDF header contains the month name and year,
    e.g. 'RESIDENTIAL BILLS AT TYPICAL CONSUMPTION LEVELS' / 'April 2026'.
    """
    for row in rows:
        if not row:
            continue
        for cell in row:
            if not cell:
                continue
            match = MONTH_REGEX.search(str(cell))
            if match:
                return _format_billing_date(match)
    return None


def _parse_single_month(pdf_bytes: bytes) -> _ParsedMonth | None:
    """Parse a single month's residential_bills PDF, returning entries and billing date."""
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            if not pdf.pages:
                return None
            tables = pdf.pages[0].extract_tables()
            if not tables:
                return None
            rows: list[PdfRow] = [row for table in tables for row in table]
            entries = parse_residential_bills(rows)
            if not entries:
                return None
            billing_date = _extract_billing_date(rows)
            if not billing_date:
                # Fallback: try the raw page text
                page_text = pdf.pages[0].extract_text() or ""
                match = MONTH_REGEX.search(page_text)
                if match:
                    billing_date = _format_billing_date(match)
            return {
                "entries": entries,
                "generation_charge": parse_generation_charge(rows),
                "billing_date": billing_date,
            }
    except Exception as e:
        logger.error("Error parsing PDF: %s", e)
        return None


class _LoadedMonth(TypedDict):
    url: str
    parsed: _ParsedMonth


def _load_month(archive: ArchiveIndex, target: datetime) -> _LoadedMonth | None:
    """Download and parse the PDF the archive lists for the target month."""
    label = target.strftime("%B %Y")
    url = archive.get((target.year, target.month))
    if url is None:
        logger.warning("The rates archive lists no residential bills for %s", label)
        return None

    pdf_bytes = download_pdf(url)
    parsed = _parse_single_month(pdf_bytes) if pdf_bytes else None
    if not parsed:
        logger.warning("Could not read the %s residential bills from %s", label, url)
        return None

    expected = f"{target.month:02d}/{target.year}"
    if parsed["billing_date"] is None:
        logger.warning("No billing month found in %s; assuming %s", url, expected)
        parsed["billing_date"] = expected
    elif parsed["billing_date"] != expected:
        logger.error(
            "Ignoring %s: its billing month is %s, expected %s",
            url,
            parsed["billing_date"],
            expected,
        )
        return None

    return {"url": url, "parsed": parsed}


def _failure(error: str, meta: MeralcoRatesMeta) -> MeralcoRatesResult:
    return {
        "success": False,
        "error": error,
        "warning": None,
        "date": None,
        "generation_charge": None,
        "data": None,
        "meta": meta,
    }


def get_meralco_rates() -> MeralcoRatesResult:
    """Main entry point: fetch current and previous month PDFs, compute rate changes."""
    now = datetime.now()
    meta: MeralcoRatesMeta = {
        "timestamp": now.isoformat(),
        "source": None,
    }

    archive = fetch_rates_archive()
    if archive is None:
        return _failure("Could not load the MERALCO rates archive page", meta)

    current = _load_month(archive, now)
    warning: str | None = None
    prev_for_diff = now - relativedelta(months=1)

    if not current:
        logger.warning("Current month failed, trying previous month...")
        prev = now - relativedelta(months=1)
        current = _load_month(archive, prev)

        if not current:
            return _failure(
                "Could not find rate information for current or previous month", meta
            )

        warning = (
            f"{now.strftime('%B %Y')} rates not yet available. "
            f"Using {prev.strftime('%B %Y')} rates instead."
        )
        prev_for_diff = prev - relativedelta(months=1)

    previous = _load_month(archive, prev_for_diff)
    prev_entries = previous["parsed"]["entries"] if previous else None

    current_parsed = current["parsed"]
    entries_with_changes = compute_rate_changes(current_parsed["entries"], prev_entries)

    meta["source"] = current["url"]

    _cleanup_old_pdfs([month["url"] for month in (current, previous) if month])

    return {
        "success": True,
        "error": None,
        "warning": warning,
        "date": current_parsed["billing_date"],
        "generation_charge": current_parsed["generation_charge"],
        "data": entries_with_changes,
        "meta": meta,
    }


def main() -> None:
    """Main entry point for running the parser standalone."""
    import json

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logger.info("Fetching MERALCO electricity rates...")
    rates = get_meralco_rates()
    print(json.dumps(rates, indent=2, default=str))


if __name__ == "__main__":
    main()
