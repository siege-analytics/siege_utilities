"""Regression tests for #1545.

1. The public OSM Nominatim instance was detected by exact string equality, so
   `https://nominatim.openstreetmap.org/` and `http://nominatim.openstreetmap.org`
   bypassed the 1 req/s policy and ran at 20 req/s (0.05s).
2. The User-Agent was a generic, non-configurable string.
3. The default country filter was `us` only, dropping US-territory addresses
   (PR/GU/VI/AS/MP).
"""

from siege_utilities.geo.geocoding_core import (
    US_WORK_COUNTRY_CODES,
    is_public_nominatim,
)
from siege_utilities.geo.providers.nominatim_batch import (
    DEFAULT_RATE_LIMIT,
    NominatimBatchGeocoder,
)


class TestPublicHostDetection:
    def test_public_variants_detected(self):
        for url in (
            "https://nominatim.openstreetmap.org",
            "https://nominatim.openstreetmap.org/",
            "http://nominatim.openstreetmap.org",
            "https://nominatim.openstreetmap.org/search",
        ):
            assert is_public_nominatim(url), url

    def test_self_hosted_and_empty_not_public(self):
        assert not is_public_nominatim("http://nominatim.svc.cluster.local:80")
        assert not is_public_nominatim("https://nominatim.example.org/")
        assert not is_public_nominatim(None)
        assert not is_public_nominatim("")


class TestBatchRateLimit:
    def test_trailing_slash_public_url_keeps_1s_floor(self):
        # The exact #1545 falsifier.
        g = NominatimBatchGeocoder(server_url="https://nominatim.openstreetmap.org/")
        assert g._rate_limit >= 1.0

    def test_http_public_url_keeps_1s_floor(self):
        g = NominatimBatchGeocoder(server_url="http://nominatim.openstreetmap.org")
        assert g._rate_limit >= 1.0

    def test_canonical_public_url_is_1s(self):
        g = NominatimBatchGeocoder(server_url="https://nominatim.openstreetmap.org")
        assert g._rate_limit == DEFAULT_RATE_LIMIT

    def test_self_hosted_is_fast(self):
        g = NominatimBatchGeocoder(server_url="http://nominatim.svc.cluster.local:80")
        assert g._rate_limit < 1.0


class TestCountryCodesDefault:
    def test_default_includes_us_territories(self):
        g = NominatimBatchGeocoder()
        assert "pr" in g._country_codes and "us" in g._country_codes
        assert g._country_codes == US_WORK_COUNTRY_CODES


class TestConfigurableUserAgent:
    def test_user_agent_is_configurable(self):
        g = NominatimBatchGeocoder(user_agent="my-app/1.0 (+https://example.org)")
        assert g._user_agent == "my-app/1.0 (+https://example.org)"

    def test_default_user_agent_identifies_the_library(self):
        g = NominatimBatchGeocoder()
        assert "siege_utilities" in g._user_agent
        assert "http" in g._user_agent  # carries a project URL
