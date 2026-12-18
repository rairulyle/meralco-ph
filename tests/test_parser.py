"""Tests for the MERALCO residential bills PDF parser."""

import os
import re
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pdfplumber
import pytest

from src.parser import (
    RATES_ARCHIVE_URL,
    ArchiveIndex,
    MeralcoRatesResult,
    ParsedRate,
    PdfRow,
    _cleanup_old_pdfs,
    _extract_billing_date,
    _get_cache_path,
    _parse_single_month,
    compute_rate_changes,
    download_pdf,
    fetch_rates_archive,
    get_meralco_rates,
    parse_generation_charge,
    parse_rates_archive,
    parse_residential_bills,
)

FIXTURE_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
FIXTURE_BILLS_MAR = os.path.join(FIXTURE_DIR, "03-2026_residential_bills.pdf")
FIXTURE_BILLS_FEB = os.path.join(FIXTURE_DIR, "02-2026_residential_bills.pdf")
# Nov 2025 fixture: regression for the multi-line VAT cell format that
# broke parsing in commit 8db84eb. Keep until MERALCO drops the format.
FIXTURE_BILLS_NOV_2025 = os.path.join(FIXTURE_DIR, "11-2025_residential_bills.pdf")
# Dec 2026 fixture: first layout with a stray "1.1056" above the title.
FIXTURE_BILLS_DEC_2026 = os.path.join(FIXTURE_DIR, "12-2026_residential_bills.pdf")
FIXTURE_BILLS_NOV_2026 = os.path.join(FIXTURE_DIR, "11-2026_residential_bills.pdf")
FIXTURE_ARCHIVE_HTML = os.path.join(FIXTURE_DIR, "rates_archive.html")

DEC_2026_URL = (
    "https://www.meralco.com.ph/uploads/documents/"
    "12-2026-Residential-Bills.pdf?v=1796976168"
)
NOV_2026_URL = (
    "https://www.meralco.com.ph/uploads/documents/"
    "11-2026-Residential-Bills-1.pdf?v=1794557170"
)
OCT_2026_URL = (
    "https://www.meralco.com.ph/uploads/documents/source-delta/2026-10-25/"
    "5afca4c86acee54e324a937c7481894500ae62aa0a92140d65f6a0e6ea943f79.pdf"
    "?v=1793354026"
)
SEP_2026_URL = (
    "https://www.meralco.com.ph/uploads/documents/regulatory/rates/2026-09/"
    "09-2026-residential-bills.pdf?v=1790785709"
)

EXPECTED_KWH_LEVELS = [
    50,
    70,
    100,
    200,
    300,
    400,
    500,
    600,
    700,
    800,
    900,
    1000,
    1500,
    3000,
    5000,
]


def _load_rows(pdf_path: str) -> list[PdfRow]:
    """Concatenate all tables on page 1 into a single row list."""
    with pdfplumber.open(pdf_path) as pdf:
        rows: list[PdfRow] = []
        for table in pdf.pages[0].extract_tables():
            rows.extend(table)
        return rows


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _archive_html() -> str:
    return _read(FIXTURE_ARCHIVE_HTML).decode("utf-8")


# -------------------------------------------------------------------
# parse_rates_archive
# -------------------------------------------------------------------


class TestParseRatesArchive:
    def test_maps_months_to_absolute_urls(self) -> None:
        assert parse_rates_archive(_archive_html(), RATES_ARCHIVE_URL) == {
            (2026, 12): DEC_2026_URL,
            (2026, 11): NOV_2026_URL,
            (2026, 10): OCT_2026_URL,
            (2026, 9): SEP_2026_URL,
        }

    def test_ignores_other_categories(self) -> None:
        urls = parse_rates_archive(_archive_html(), RATES_ARCHIVE_URL).values()
        assert not [u for u in urls if "GC-Table" in u or "Rate-Schedule" in u]

    def test_only_other_categories_returns_empty(self) -> None:
        html = """
        <li data-rates-archive-document data-category="generation" data-year="2026">
          <h3><a href="/uploads/documents/12-2026-GC-Table.pdf?v=1">December 2026</a></h3>
        </li>
        """
        assert parse_rates_archive(html, RATES_ARCHIVE_URL) == {}

    def test_ignores_links_outside_the_heading(self) -> None:
        html = """
        <li data-rates-archive-document data-category="typical-consumption-level">
          <a href="/other.pdf">December 2026</a>
          <h3><a href="/uploads/a.pdf?v=2">December 2026</a></h3>
        </li>
        """
        assert parse_rates_archive(html, RATES_ARCHIVE_URL) == {
            (2026, 12): "https://www.meralco.com.ph/uploads/a.pdf?v=2"
        }

    def test_skips_entries_without_a_month_label(self) -> None:
        html = """
        <li data-rates-archive-document data-category="typical-consumption-level">
          <h3><a href="/uploads/a.pdf">Typical bills</a></h3>
        </li>
        """
        assert parse_rates_archive(html, RATES_ARCHIVE_URL) == {}

    def test_first_entry_wins_for_duplicate_months(self) -> None:
        html = """
        <li data-category="typical-consumption-level">
          <h3><a href="/new.pdf">December 2026</a></h3>
        </li>
        <li data-category="typical-consumption-level">
          <h3><a href="/old.pdf">December 2026</a></h3>
        </li>
        """
        assert parse_rates_archive(html, RATES_ARCHIVE_URL) == {
            (2026, 12): "https://www.meralco.com.ph/new.pdf"
        }

    def test_empty_page_returns_empty(self) -> None:
        assert parse_rates_archive("", RATES_ARCHIVE_URL) == {}


# -------------------------------------------------------------------
# fetch_rates_archive (mocked)
# -------------------------------------------------------------------


class TestFetchRatesArchive:
    def test_success(self) -> None:
        mock_response = MagicMock()
        mock_response.read.return_value = _read(FIXTURE_ARCHIVE_HTML)
        mock_response.__enter__.return_value = mock_response

        with patch(
            "src.parser.urllib.request.urlopen", return_value=mock_response
        ) as mock_urlopen:
            archive = fetch_rates_archive()

        assert archive is not None
        assert archive[(2026, 12)] == DEC_2026_URL
        assert mock_urlopen.call_args.args[0] == RATES_ARCHIVE_URL

    def test_network_failure_returns_none(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with patch("src.parser.urllib.request.urlopen", side_effect=OSError("boom")):
            assert fetch_rates_archive() is None
        assert "rates archive" in caplog.text

    def test_page_without_documents_returns_none(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_response = MagicMock()
        mock_response.read.return_value = b"<html><body>Maintenance</body></html>"
        mock_response.__enter__.return_value = mock_response

        with patch("src.parser.urllib.request.urlopen", return_value=mock_response):
            assert fetch_rates_archive() is None
        assert "typical-consumption-level" in caplog.text


# -------------------------------------------------------------------
# parse_residential_bills
# -------------------------------------------------------------------


class TestParseResidentialBills:
    def test_returns_all_consumption_levels(self) -> None:
        result = parse_residential_bills(_load_rows(FIXTURE_BILLS_MAR))
        assert [r["kwh"] for r in result] == EXPECTED_KWH_LEVELS

    def test_200_kwh_matches_published_rate_mar(self) -> None:
        result = parse_residential_bills(_load_rows(FIXTURE_BILLS_MAR))
        row_200 = next(r for r in result if r["kwh"] == 200)
        assert row_200["rate"] == 13.8161

    def test_200_kwh_matches_published_rate_feb(self) -> None:
        result = parse_residential_bills(_load_rows(FIXTURE_BILLS_FEB))
        row_200 = next(r for r in result if r["kwh"] == 200)
        assert row_200["rate"] == 13.1734

    def test_each_entry_has_kwh_and_rate_only(self) -> None:
        result = parse_residential_bills(_load_rows(FIXTURE_BILLS_MAR))
        for entry in result:
            assert set(entry.keys()) == {"kwh", "rate"}
            assert isinstance(entry["kwh"], int)
            assert isinstance(entry["rate"], float)

    def test_empty_rows_returns_empty_list(self) -> None:
        assert parse_residential_bills([]) == []

    def test_rows_without_non_lifeline_marker_returns_empty(self) -> None:
        rows: list[PdfRow] = [["50", "foo", "bar"], ["100", "baz", "qux"]]
        assert parse_residential_bills(rows) == []

    def test_skips_empty_rows(self) -> None:
        rows: list[PdfRow] = [
            ["For Non-Lifeline Customers", None, None, None],
            [],
            ["50", None, None, "13.5"],
        ]
        result = parse_residential_bills(rows)
        assert result == [{"kwh": 50, "rate": 13.5}]

    def test_nov_2025_multi_line_vat_format(self) -> None:
        """Regression: Nov 2025 PDF used multi-line VAT cells that broke parsing.

        Commit 8db84eb fixed the parser; this fixture locks in the fix.
        """
        result = parse_residential_bills(_load_rows(FIXTURE_BILLS_NOV_2025))
        assert [r["kwh"] for r in result] == EXPECTED_KWH_LEVELS
        row_200 = next(r for r in result if r["kwh"] == 200)
        assert row_200["rate"] == 13.4702

    def test_dec_2026_all_levels(self) -> None:
        result = parse_residential_bills(_load_rows(FIXTURE_BILLS_DEC_2026))
        assert [r["kwh"] for r in result] == EXPECTED_KWH_LEVELS

    @pytest.mark.parametrize(
        ("kwh", "expected"),
        [
            (200, 15.5903),
            (300, 15.8990),
            (400, 16.2095),
            (500, 16.7752),
            (1000, 16.7843),
        ],
    )
    def test_dec_2026_published_rates(self, kwh: int, expected: float) -> None:
        result = parse_residential_bills(_load_rows(FIXTURE_BILLS_DEC_2026))
        assert next(r["rate"] for r in result if r["kwh"] == kwh) == expected

    def test_nov_2026_200_kwh(self) -> None:
        result = parse_residential_bills(_load_rows(FIXTURE_BILLS_NOV_2026))
        assert next(r["rate"] for r in result if r["kwh"] == 200) == 15.5510


# -------------------------------------------------------------------
# parse_generation_charge
# -------------------------------------------------------------------


class TestParseGenerationCharge:
    @pytest.mark.parametrize(
        ("fixture", "expected"),
        [
            (FIXTURE_BILLS_MAR, 7.8607),
            (FIXTURE_BILLS_FEB, 7.6398),
            (FIXTURE_BILLS_NOV_2025, 7.9),
            (FIXTURE_BILLS_DEC_2026, 11.4943),
        ],
    )
    def test_matches_published_generation_charge(
        self, fixture: str, expected: float
    ) -> None:
        assert parse_generation_charge(_load_rows(fixture)) == expected

    def test_empty_rows_returns_none(self) -> None:
        assert parse_generation_charge([]) is None

    def test_missing_header_returns_none(self) -> None:
        rows: list[PdfRow] = [
            ["For Non-Lifeline Customers", None, None],
            ["50", "7.8607", "13.5"],
        ]
        assert parse_generation_charge(rows) is None

    def test_missing_non_lifeline_marker_returns_none(self) -> None:
        rows: list[PdfRow] = [
            ["kWh\nConsumption", "Generation\nCharge", "Total\nBill"],
            ["50", "7.8607", "13.5"],
        ]
        assert parse_generation_charge(rows) is None

    def test_reads_header_column_from_last_non_lifeline_section(self) -> None:
        rows: list[PdfRow] = [
            ["kWh\nConsumption", "Generation\nCharge", "Total\nBill"],
            ["For Non-Lifeline Customers", None, None],
            ["50", "393.04", "708.87"],
            ["For Non-Lifeline Customers", None, None],
            ["50", "7 .8607", "1 4.1766"],
        ]
        assert parse_generation_charge(rows) == 7.8607


# -------------------------------------------------------------------
# compute_rate_changes
# -------------------------------------------------------------------


class TestComputeRateChanges:
    def test_correct_length(self) -> None:
        mar = parse_residential_bills(_load_rows(FIXTURE_BILLS_MAR))
        feb = parse_residential_bills(_load_rows(FIXTURE_BILLS_FEB))
        changed = compute_rate_changes(mar, feb)
        assert len(changed) == len(mar) == 15

    def test_positive_change_mar_vs_feb(self) -> None:
        mar = parse_residential_bills(_load_rows(FIXTURE_BILLS_MAR))
        feb = parse_residential_bills(_load_rows(FIXTURE_BILLS_FEB))
        changed = compute_rate_changes(mar, feb)
        entry_200 = next(e for e in changed if e["kwh"] == 200)
        assert entry_200["rate"] == 13.8161
        assert entry_200["rate_change"] == round(13.8161 - 13.1734, 4)
        assert entry_200["rate_change_percent"] is not None
        assert entry_200["trend"] == "up"

    def test_null_changes_when_no_previous(self) -> None:
        mar = parse_residential_bills(_load_rows(FIXTURE_BILLS_MAR))
        changed = compute_rate_changes(mar, None)
        for entry in changed:
            assert entry["rate_change"] is None
            assert entry["rate_change_percent"] is None
            assert entry["trend"] is None

    def test_null_changes_when_empty_previous(self) -> None:
        mar = parse_residential_bills(_load_rows(FIXTURE_BILLS_MAR))
        changed = compute_rate_changes(mar, [])
        for entry in changed:
            assert entry["rate_change"] is None

    def test_down_trend(self) -> None:
        current: list[ParsedRate] = [{"kwh": 200, "rate": 12.0}]
        previous: list[ParsedRate] = [{"kwh": 200, "rate": 13.0}]
        result = compute_rate_changes(current, previous)
        assert result[0]["rate_change"] == -1.0
        assert result[0]["trend"] == "down"

    def test_stable_trend(self) -> None:
        current: list[ParsedRate] = [{"kwh": 200, "rate": 13.0}]
        previous: list[ParsedRate] = [{"kwh": 200, "rate": 13.0}]
        result = compute_rate_changes(current, previous)
        assert result[0]["rate_change"] == 0.0
        assert result[0]["trend"] == "stable"


# -------------------------------------------------------------------
# _extract_billing_date
# -------------------------------------------------------------------


class TestExtractBillingDate:
    def test_extracts_date_from_mar_fixture(self) -> None:
        rows = _load_rows(FIXTURE_BILLS_MAR)
        assert _extract_billing_date(rows) == "03/2026"

    def test_extracts_date_from_feb_fixture(self) -> None:
        rows = _load_rows(FIXTURE_BILLS_FEB)
        assert _extract_billing_date(rows) == "02/2026"

    def test_nov_2025_date_falls_back_to_page_text(self) -> None:
        """Nov 2025 PDF has the month outside the table grid; the row-only
        extractor returns None and `_parse_single_month` should fall back to
        extract_text() to recover the date.
        """
        parsed = _parse_single_month(_read(FIXTURE_BILLS_NOV_2025))
        assert parsed is not None
        assert parsed["billing_date"] == "11/2025"

    def test_dec_2026_ignores_stray_number_above_title(self) -> None:
        parsed = _parse_single_month(_read(FIXTURE_BILLS_DEC_2026))
        assert parsed is not None
        assert parsed["billing_date"] == "12/2026"

    def test_returns_none_for_empty_rows(self) -> None:
        assert _extract_billing_date([]) is None

    def test_returns_none_when_no_month_found(self) -> None:
        assert _extract_billing_date([["foo", "bar"]]) is None


# -------------------------------------------------------------------
# download_pdf (mocked)
# -------------------------------------------------------------------


class TestDownloadPdf:
    def test_success(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.parser.PDF_CACHE_DIR", str(tmp_path))
        mock_response = MagicMock()
        mock_response.read.return_value = b"pdf-bytes"
        mock_response.__enter__.return_value = mock_response

        with patch("src.parser.urllib.request.urlopen", return_value=mock_response):
            result = download_pdf("https://example.com/test.pdf")

        assert result == b"pdf-bytes"

    def test_failure_returns_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.parser.PDF_CACHE_DIR", str(tmp_path))
        with patch(
            "src.parser.urllib.request.urlopen", side_effect=Exception("network error")
        ):
            result = download_pdf("https://example.com/test.pdf")
        assert result is None

    def test_uses_cache_on_second_call(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.parser.PDF_CACHE_DIR", str(tmp_path))
        mock_response = MagicMock()
        mock_response.read.return_value = b"pdf-bytes"
        mock_response.__enter__.return_value = mock_response

        with patch(
            "src.parser.urllib.request.urlopen", return_value=mock_response
        ) as mock_urlopen:
            download_pdf("https://example.com/test.pdf")
            download_pdf("https://example.com/test.pdf")
            assert mock_urlopen.call_count == 1


# -------------------------------------------------------------------
# _get_cache_path
# -------------------------------------------------------------------


class TestGetCachePath:
    @pytest.mark.parametrize(
        "url", [DEC_2026_URL, NOV_2026_URL, OCT_2026_URL, SEP_2026_URL]
    )
    def test_name_is_a_safe_pdf_filename(
        self, url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.parser.PDF_CACHE_DIR", str(tmp_path))
        path = Path(_get_cache_path(url))
        assert path.parent == tmp_path
        assert path.suffix == ".pdf"
        assert re.fullmatch(r"[A-Za-z0-9._-]+", path.name)

    def test_keeps_the_readable_stem(self) -> None:
        name = os.path.basename(_get_cache_path(DEC_2026_URL))
        assert name.startswith("12-2026-Residential-Bills-")

    def test_changes_when_version_query_changes(self) -> None:
        bumped = DEC_2026_URL.replace("v=1796976168", "v=1796999999")
        assert _get_cache_path(DEC_2026_URL) != _get_cache_path(bumped)

    def test_stable_for_the_same_url(self) -> None:
        assert _get_cache_path(DEC_2026_URL) == _get_cache_path(DEC_2026_URL)

    def test_same_filename_in_different_folders_does_not_collide(self) -> None:
        assert _get_cache_path("https://x.com/a/bills.pdf") != _get_cache_path(
            "https://x.com/b/bills.pdf"
        )


# -------------------------------------------------------------------
# _cleanup_old_pdfs
# -------------------------------------------------------------------


class TestCleanupOldPdfs:
    def test_removes_everything_but_the_kept_urls(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.parser.PDF_CACHE_DIR", str(tmp_path))
        kept = [_get_cache_path(DEC_2026_URL), _get_cache_path(NOV_2026_URL)]
        stale = [
            _get_cache_path(OCT_2026_URL),
            _get_cache_path(DEC_2026_URL.replace("v=1796976168", "v=1")),
            str(tmp_path / "10-2026_residential_bills.pdf"),
            str(tmp_path / "12-2026-Residential-Bills.pdf?v=1796976168"),
        ]
        for path in kept + stale:
            Path(path).write_bytes(b"pdf")

        _cleanup_old_pdfs([DEC_2026_URL, NOV_2026_URL])

        assert sorted(os.listdir(tmp_path)) == sorted(
            os.path.basename(path) for path in kept
        )

    def test_missing_cache_dir_is_a_no_op(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.parser.PDF_CACHE_DIR", str(tmp_path / "missing"))
        _cleanup_old_pdfs([DEC_2026_URL])


# -------------------------------------------------------------------
# get_meralco_rates (integration)
# -------------------------------------------------------------------

ARCHIVE: ArchiveIndex = {
    (2026, 12): DEC_2026_URL,
    (2026, 11): NOV_2026_URL,
    (2026, 10): OCT_2026_URL,
}
PDF_BY_URL = {
    DEC_2026_URL: FIXTURE_BILLS_DEC_2026,
    NOV_2026_URL: FIXTURE_BILLS_NOV_2026,
}


def _run(
    now: datetime,
    archive: ArchiveIndex | None,
    pdfs: dict[str, str] | None = None,
) -> tuple[MeralcoRatesResult, MagicMock, MagicMock]:
    """Run get_meralco_rates with the clock, archive page and downloads faked."""
    fixtures = PDF_BY_URL if pdfs is None else pdfs

    def fake_download(url: str) -> bytes | None:
        return _read(fixtures[url]) if url in fixtures else None

    with (
        patch("src.parser.datetime") as mock_datetime,
        patch("src.parser.fetch_rates_archive", return_value=archive) as mock_fetch,
        patch("src.parser.download_pdf", side_effect=fake_download) as mock_download,
        patch("src.parser._cleanup_old_pdfs") as mock_cleanup,
    ):
        mock_datetime.now.return_value = now
        result = get_meralco_rates()

    mock_fetch.assert_called_once_with()
    return result, mock_download, mock_cleanup


class TestGetMeralcoRates:
    def test_december_2026(self) -> None:
        result, mock_download, mock_cleanup = _run(datetime(2026, 12, 18), ARCHIVE)

        assert result["success"] is True
        assert result["error"] is None
        assert result["warning"] is None
        assert result["date"] == "12/2026"
        assert result["generation_charge"] == 11.4943
        assert result["meta"]["source"] == DEC_2026_URL
        data = result["data"]
        assert data is not None
        assert [e["kwh"] for e in data] == EXPECTED_KWH_LEVELS
        rates = {e["kwh"]: e["rate"] for e in data}
        assert rates[200] == 15.5903
        assert rates[300] == 15.8990
        assert rates[400] == 16.2095
        assert rates[500] == 16.7752
        assert rates[1000] == 16.7843
        entry_200 = next(e for e in data if e["kwh"] == 200)
        assert entry_200["rate_change"] == 0.0393
        assert entry_200["trend"] == "up"
        assert [c.args[0] for c in mock_download.call_args_list] == [
            DEC_2026_URL,
            NOV_2026_URL,
        ]
        mock_cleanup.assert_called_once_with([DEC_2026_URL, NOV_2026_URL])

    def test_current_month_not_listed_falls_back(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        archive: ArchiveIndex = {(2026, 12): DEC_2026_URL, (2026, 11): NOV_2026_URL}
        result, _, _ = _run(datetime(2027, 1, 5), archive)

        assert result["success"] is True
        assert result["date"] == "12/2026"
        assert result["warning"] == (
            "January 2027 rates not yet available. Using December 2026 rates instead."
        )
        data = result["data"]
        assert data is not None
        assert next(e for e in data if e["kwh"] == 200)["rate_change"] == 0.0393
        assert "January 2027" in caplog.text

    def test_current_month_download_fails_falls_back(self) -> None:
        archive: ArchiveIndex = {**ARCHIVE, (2027, 1): "https://x.com/jan.pdf?v=1"}
        result, _, _ = _run(datetime(2027, 1, 5), archive)

        assert result["success"] is True
        assert result["date"] == "12/2026"
        assert result["warning"] is not None

    def test_comparison_month_missing_gives_null_changes(self) -> None:
        result, _, mock_cleanup = _run(
            datetime(2026, 12, 18), {(2026, 12): DEC_2026_URL}
        )

        assert result["success"] is True
        data = result["data"]
        assert data is not None
        assert all(e["rate_change"] is None and e["trend"] is None for e in data)
        mock_cleanup.assert_called_once_with([DEC_2026_URL])

    def test_both_months_missing(self) -> None:
        result, mock_download, mock_cleanup = _run(
            datetime(2027, 3, 1), {(2026, 12): DEC_2026_URL}
        )

        assert result["success"] is False
        assert result["error"] == (
            "Could not find rate information for current or previous month"
        )
        assert result["data"] is None
        assert result["date"] is None
        assert result["generation_charge"] is None
        mock_download.assert_not_called()
        mock_cleanup.assert_not_called()

    def test_archive_page_failure(self) -> None:
        result, mock_download, mock_cleanup = _run(datetime(2026, 12, 18), None)

        assert result["success"] is False
        assert result["error"] == "Could not load the MERALCO rates archive page"
        assert result["warning"] is None
        assert result["data"] is None
        assert result["date"] is None
        assert result["generation_charge"] is None
        assert result["meta"]["source"] is None
        mock_download.assert_not_called()
        mock_cleanup.assert_not_called()

    def test_pdf_for_a_different_month_is_rejected(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The archive links December to a PDF whose title says November."""
        result, _, _ = _run(
            datetime(2026, 12, 18),
            ARCHIVE,
            {
                DEC_2026_URL: FIXTURE_BILLS_NOV_2026,
                NOV_2026_URL: FIXTURE_BILLS_NOV_2026,
            },
        )

        assert result["success"] is True
        assert result["date"] == "11/2026"
        assert result["warning"] is not None
        assert result["meta"]["source"] == NOV_2026_URL
        assert "expected 12/2026" in caplog.text

    def test_mismatched_comparison_month_is_not_used(self) -> None:
        result, _, _ = _run(
            datetime(2026, 12, 18),
            ARCHIVE,
            {DEC_2026_URL: FIXTURE_BILLS_DEC_2026, NOV_2026_URL: FIXTURE_BILLS_MAR},
        )

        assert result["success"] is True
        data = result["data"]
        assert data is not None
        assert all(e["rate_change"] is None for e in data)
