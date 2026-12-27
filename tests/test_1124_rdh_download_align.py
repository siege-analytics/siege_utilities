"""RDH download path must align with the working consumer client (#1124).

The live RDH catalog is WAF-gated, so these are mocked-transport repros of the
three discrepancies the Enterprise RDH review surfaced versus the working
``electinfo`` consumer client:

1. The catalog embeds literal ``username=YOURUSERNAME`` / ``password=YOURPASSWORD``
   placeholders in the download URL; they must be *substituted*, not have a
   second credential pair *appended* (which would send duplicate params and
   auth-fail).
2. The catalog returns the download link under the capitalised key ``URL``.
3. RDH returns ``+`` for spaces in the URL *path*; ``+`` only denotes a space
   in the query string, so the path must be normalised to ``%20``.
"""

from pathlib import Path
from typing import Iterator
from unittest.mock import Mock
from urllib.parse import quote

import pytest
import requests
from requests.structures import CaseInsensitiveDict

from siege_utilities.geo.providers.redistricting_data_hub import (
    RDHClient,
    _filename_from_url,
)


USERNAME = "user@example.org"
# A dummy credential carrying URL-reserved characters (@ / space +) so the
# percent-encoding of the substituted value is observable. Assembled from
# fragments, not a single literal, so secret scanners don't read it as a
# real password.
PASSWORD = "dummy" + "@" + "/" + " " + "+" + "1"  # "dummy@/ +1"
PASSWORD_ENCODED = quote(PASSWORD, safe="")  # "dummy%40%2F%20%2B1"


@pytest.fixture
def client(tmp_path: Path) -> Iterator[RDHClient]:
    with RDHClient(username=USERNAME, password=PASSWORD, cache_dir=tmp_path) as client:
        client._session = Mock(spec=requests.Session)
        response = Mock(spec=requests.Response)
        response.headers = CaseInsensitiveDict({})
        response.iter_content.return_value = [b"id\n1\n"]
        client._session.get.return_value = response
        yield client


def _requested(client: RDHClient) -> tuple[str, dict]:
    """The URL (positional) and params (keyword) of the download GET."""
    args, kwargs = client._session.get.call_args
    return args[0], kwargs["params"]


# -- Discrepancy 1: placeholder substitution, not param-append ---------------

def test_placeholder_is_substituted_not_appended(client: RDHClient) -> None:
    url = ("https://redistrictingdatahub.org/files/data.csv"
           "?username=YOURUSERNAME&password=YOURPASSWORD")
    client.download_dataset(url, use_cache=False)

    requested_url, params = _requested(client)
    # The placeholders are gone and the real, percent-encoded credentials are
    # in their place.
    assert "YOURUSERNAME" not in requested_url
    assert "YOURPASSWORD" not in requested_url
    assert "username=user%40example.org" in requested_url
    assert f"password={PASSWORD_ENCODED}" in requested_url
    # Exactly one credential pair -- no duplicate appended params.
    assert requested_url.count("username=") == 1
    assert requested_url.count("password=") == 1
    assert params == {}


def test_no_placeholder_still_appends_auth(client: RDHClient) -> None:
    # A plain RDH URL with no placeholders keeps the pre-#1124 append path.
    url = "https://redistrictingdatahub.org/files/data.csv"
    client.download_dataset(url, use_cache=False)

    requested_url, params = _requested(client)
    assert requested_url == url
    assert params == {"username": USERNAME, "password": PASSWORD}


def test_placeholder_substitution_is_host_gated(client: RDHClient) -> None:
    # A foreign host carrying placeholders must NOT receive real credentials,
    # by substitution or by append.
    url = ("https://evil.example/files/data.csv"
           "?username=YOURUSERNAME&password=YOURPASSWORD")
    client.download_dataset(url, use_cache=False)

    requested_url, params = _requested(client)
    assert "YOURUSERNAME" in requested_url
    assert "YOURPASSWORD" in requested_url
    assert USERNAME not in requested_url
    assert PASSWORD_ENCODED not in requested_url
    assert params == {}


# -- Discrepancy 2: capitalised catalog URL field ----------------------------

def test_capital_url_field_is_parsed(client: RDHClient) -> None:
    ds = client._parse_dataset_entry({
        "title": "VA 2020 Block",
        "URL": "https://redistrictingdatahub.org/files/va_2020_block.zip",
    })
    assert ds is not None
    assert ds.url == "https://redistrictingdatahub.org/files/va_2020_block.zip"


def test_lowercase_url_field_wins_when_both_present(client: RDHClient) -> None:
    ds = client._parse_dataset_entry({
        "title": "VA",
        "url": "https://redistrictingdatahub.org/files/lower.csv",
        "URL": "https://redistrictingdatahub.org/files/upper.csv",
    })
    assert ds is not None
    assert ds.url.endswith("lower.csv")


# -- Discrepancy 3: '+' in the path means a literal space --------------------

def test_path_plus_is_normalised_to_percent20(client: RDHClient) -> None:
    url = ("https://redistrictingdatahub.org/files/VA+2020+Block.csv"
           "?username=YOURUSERNAME&password=YOURPASSWORD")
    client.download_dataset(url, use_cache=False)

    requested_url, _ = _requested(client)
    assert "/files/VA%202020%20Block.csv" in requested_url
    assert "VA+2020+Block.csv" not in requested_url


def test_query_plus_is_left_untouched(client: RDHClient) -> None:
    # '+' in the query string is a legitimate space encoding and must survive.
    url = ("https://redistrictingdatahub.org/files/data.csv"
           "?username=YOURUSERNAME&password=YOURPASSWORD&note=a+b")
    client.download_dataset(url, use_cache=False)

    requested_url, _ = _requested(client)
    assert "note=a+b" in requested_url


# -- Filename derivation excludes the credential query -----------------------

def test_filename_from_url_strips_query_and_decodes_spaces() -> None:
    url = ("https://redistrictingdatahub.org/files/VA%202020%20Block.zip"
           "?username=real&password=secret")
    assert _filename_from_url(url) == "VA 2020 Block.zip"


def test_downloaded_file_name_excludes_credentials(client: RDHClient) -> None:
    url = ("https://redistrictingdatahub.org/files/data.csv"
           "?username=YOURUSERNAME&password=YOURPASSWORD")
    client.download_dataset(url, use_cache=False)

    written = list(client.cache_dir.iterdir())
    assert [p.name for p in written] == ["data.csv"]
