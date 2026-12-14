"""The sign-in page is the only front door to the authenticated tier.

It is a static file served straight to browsers, so nothing else in the repo
validates it — no build step compiles it, no linter reads it. These tests hold
the handful of properties that would silently break it.

Why it lives in dashboard/static/: the Evidence CLI copies './static/' verbatim
into the SvelteKit template (node_modules/@evidence-dev/evidence/cli.js, the
sourceRelative './static/' entry), which lands it in dashboard/build/ — the
directory vercel.json publishes. Verified against the installed package.
"""

import re
from pathlib import Path

import pytest

from scripts.gen_v2_operation_docs import load_tiers

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "dashboard" / "static" / "signin.html"
SKILL = ROOT / "skill.md"


@pytest.fixture(scope="module")
def html() -> str:
    assert PAGE.exists(), (
        "dashboard/static/signin.html is the authenticated tier's only front door; "
        "without it, enabling the OAuth providers gives nobody a way to sign in"
    )
    return PAGE.read_text(encoding="utf-8")


def test_page_is_served_from_the_evidence_static_directory():
    # Evidence only copies ./static/ — a page one directory over is never built.
    assert PAGE.parent.name == "static"
    assert PAGE.parent.parent.name == "dashboard"


def test_publishable_key_matches_the_one_source_of_truth(html: str):
    """The page must authenticate with the key the docs actually publish.

    The key appears in skill.md, throughout api-docs/, and inside api.catalog().
    A rotation that misses this file would leave the sign-in page talking to a
    dead credential — and the failure would look like "OAuth is broken" rather
    than "the key changed", which is a bad afternoon.
    """
    published = re.findall(r"sb_publishable_[A-Za-z0-9_]+", SKILL.read_text(encoding="utf-8"))
    assert published, "skill.md no longer contains a publishable key"
    in_page = set(re.findall(r"sb_publishable_[A-Za-z0-9_]+", html))
    assert in_page == {published[0]}, (
        f"signin.html embeds {in_page or 'no key'} but skill.md publishes {published[0]}"
    )


def test_no_secret_key_is_ever_embedded(html: str):
    """A publishable key in a static page is fine. A secret one is a breach."""
    for forbidden in ("sb_secret_", "service_role", "SUPABASE_SERVICE", "eyJhbGciOi"):
        assert forbidden not in html, f"{forbidden!r} must never appear in a browser-served page"


def test_github_is_the_only_provider_wired(html: str):
    """Google was never enabled in Supabase Auth; a button that fails on click
    is worse than no button. GitHub is the one provider, and the page must
    not grow a second one silently."""
    assert "signInWithOAuth" in html
    assert 'signIn("github")' in html, "github sign-in is not wired to a button"
    assert "google" not in html.lower(), "a Google sign-in is offered but no provider is enabled"


def test_auth_library_is_pinned_to_an_exact_version(html: str):
    """A floating major would let a breaking release land on users unannounced.

    This page cannot be smoke-tested by CI (it needs a browser and a real OAuth
    round-trip), so the dependency has to be boring.
    """
    m = re.search(r"@supabase/supabase-js@(\d+\.\d+\.\d+)/", html)
    assert m, "supabase-js must be loaded from an exactly pinned version"
    assert "supabase-js@2/" not in html, "a bare major pin is not a pin"


def test_the_expiry_is_stated_not_buried(html: str):
    """Explain the v2 authorization failure and keep the live expiry countdown."""
    assert "expires" in html.lower()
    assert "HTTP 401" in html
    assert "renderExpiry" in html, "there must be a live countdown, not just prose"


def test_tier_numbers_match_the_contract(html: str):
    tiers = load_tiers()
    rows = {
        "Ids per panel call": "panel_ids",
        "Rows per page": "page_max",
        "Rows per call": "rows_per_call",
        "Months of daily data per request": "daily_window_months",
        "Requests per minute": "requests_per_minute",
    }
    rendered = {
        re.sub(r"<[^>]+>", "", label).strip(): (int(anonymous), int(signed_in))
        for label, anonymous, signed_in in re.findall(
            r"<tr>\s*<td>(.*?)</td>\s*<td[^>]*>\s*(\d+)\s*</td>"
            r"\s*<td[^>]*>\s*(\d+)\s*</td>\s*</tr>", html, re.S,
        )
    }
    for label, key in rows.items():
        assert rendered[label] == (tiers["anonymous"][key], tiers["signed_in"][key])


def test_copied_command_uses_the_v2_panel_with_the_user_token(html: str):
    command = html.split("function curlFor(token) {", 1)[1].split("function renderExpiry", 1)[0]
    assert "curl -sS --get" in command
    assert "/functions/v1/silo-api/v2/panel" in command
    assert "Authorization: Bearer " in command
    assert "apikey" not in command
    assert "/rest/v1/rpc/" not in html
    for query in ("id=PETR4,VALE3", "metric=close", "freq=month"):
        assert f'--data-urlencode "{query}"' in command


def test_redirect_target_is_stable(html: str):
    """redirectTo must be origin+pathname, with no query or hash carried over.

    Supabase matches redirects against an allow-list; a URL carrying a stale
    ?error= or #access_token= from a previous attempt will not match, and the
    user gets an opaque failure on their second try.
    """
    assert "window.location.origin + window.location.pathname" in html
