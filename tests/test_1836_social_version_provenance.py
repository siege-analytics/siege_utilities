"""#1836: social connectors pin their API version with provenance.

Each social connector must record the API version it targets as an importable
constant (not buried only in a URL literal), and derive its base URL from that
constant so the pin and the request path cannot drift apart. X API v2 is
path-versioned and carries no announced retirement; Instagram uses a dated Meta
Graph version whose retirement is tracked (#1474).
"""
from siege_utilities.analytics import instagram, x_twitter


def test_x_twitter_pins_api_version_as_a_constant():
    # Version is a named constant, not just a substring of a URL literal.
    assert x_twitter.API_VERSION == "2"


def test_x_twitter_base_url_is_derived_from_the_pinned_version():
    # Deriving BASE_URL from API_VERSION means a reviewed version bump moves the
    # request path too; the two cannot silently disagree.
    assert x_twitter.BASE_URL == f"https://api.x.com/{x_twitter.API_VERSION}"
    # The currently-pinned, docs-verified value (see module provenance comment).
    assert x_twitter.BASE_URL == "https://api.x.com/2"


def test_instagram_pins_graph_version_with_dated_retirement():
    # House provenance pattern: a named Graph-version constant, a BASE_URL
    # derived from it, and a dated retirement to review before (#1474).
    assert instagram.API_VERSION == "v22.0"
    assert instagram.BASE_URL == f"https://graph.facebook.com/{instagram.API_VERSION}"
    assert instagram.API_VERSION in instagram._API_VERSION_EXPIRES
