from pathlib import Path
from typing import Any
from unittest.mock import patch

from weasyprint import URLFetcher

from webcaf.webcaf.utils.pdf import CustomURLFetcher


def test_custom_url_fetcher_resolves_assets_to_static_root(settings: Any, tmp_path: Path) -> None:
    settings.STATIC_ROOT = str(tmp_path)
    asset_file = tmp_path / "css" / "app.css"
    asset_file.parent.mkdir(parents=True)
    asset_file.write_text("body { color: black; }")

    fetcher = CustomURLFetcher()
    headers = {"Accept": "text/css"}

    with patch.object(URLFetcher, "fetch", return_value={"string": b"ok"}) as mock_super_fetch:
        result = fetcher.fetch("https://example.gov.uk/assets/css/app.css", headers=headers)

    assert result == {"string": b"ok"}
    mock_super_fetch.assert_called_once_with(asset_file.as_uri(), headers=headers)


def test_custom_url_fetcher_handles_relative_assets_path(settings: Any, tmp_path: Path) -> None:
    settings.STATIC_ROOT = str(tmp_path)
    expected_uri = (tmp_path / "images" / "logo.svg").as_uri()

    fetcher = CustomURLFetcher()
    with patch.object(URLFetcher, "fetch", return_value={"string": b"<svg/>"}) as mock_super_fetch:
        result = fetcher.fetch("/assets/images/logo.svg")

    assert result == {"string": b"<svg/>"}
    mock_super_fetch.assert_called_once_with(expected_uri, headers=None)


def test_custom_url_fetcher_delegates_non_asset_urls_unchanged() -> None:
    fetcher = CustomURLFetcher()
    url = "https://example.gov.uk/other/page.html"
    headers = {"User-Agent": "webcaf-test"}

    with patch.object(URLFetcher, "fetch", return_value={"string": b"html"}) as mock_super_fetch:
        result = fetcher.fetch(url, headers=headers)

    assert result == {"string": b"html"}
    mock_super_fetch.assert_called_once_with(url, headers=headers)
