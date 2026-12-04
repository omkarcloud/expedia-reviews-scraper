"""Expedia reviews (expedia_reviews/fetch.py): the box only EARNS the Akamai
`bm_s` cookie of a browser session the site trusts; GKE replays it over
curl on www.expedia.com/graphql, where every review, hotel and activity
call lives.

Why a browser: /graphql answers HTTP 429 ("Provisioned request rate has
been exceeded", 108 bytes) to every session Akamai Bot Manager has not
validated. A page load gives the browser a first `bm_s` of 976 characters,
which is refused everywhere away from that browser; once Akamai accepts
the page's sensor data the cookie is replaced by one of 1,112 characters,
and that one passes (1,088 to 1,136 characters over eleven mints). Measured
from a laptop's Chrome, 2026-12-03 and 12-04: the long cookie arrived on 4
of 4 hotel pages on the laptop's own address and 5 of 6 through the clean
datacenter pool on home internet lines, on 1 of 7 through US and Canadian
residential exits (the others were shown the "Bot or Not?" page or kept the
short cookie), and never on an activity page.

The long cookie is not bound to the browser or to the address it was earned
on: `bm_s` alone, sent by curl from other addresses, was answered for more
than 20 hours (2026-12-03 to 12-04, sent unchanged every five minutes). The
site still weighs the address of each call (expedia_reviews/fetch.py).

The mint: one hotel page, scrolled a little while Akamai's script reports,
until `bm_s` is the long one. A page that turns out to be the "Bot or Not?"
page is given up at once (RecipeError) and GKE mints on the next address.
GKE proves the cookie with one call of its own before it is used.

Two launches (the variant picks one): "" loads the page without pictures,
fonts and media; "whole" loads everything in the browser's first tab with an
explicit window."""
import copy
import time

from browser_worker import types as bw_types
from browser_worker.types import CookieMint, RecipeError

SITE = "https://www.expedia.com"
SEED = SITE + "/Las-Vegas-Hotels-Caesars-Palace-Resort-Casino.h41245.Hotel-Information"
PASS_COOKIE = "bm_s"
# The first bm_s of a session is 976 characters, the validated one 1,088 to 1,136 (eleven mints, 2026-12-03 and 12-04).
VALIDATED_LENGTH = 1050
# Akamai's own cookies (the replay needs bm_s alone; the rest is returned for the record)
AKAMAI_COOKIES = ("bm_s", "bm_so", "bm_lso", "bm_sz", "bm_sv", "bm_sc", "bm_mi", "ak_bmsc", "_abck")
REFUSAL_TITLE = "Bot or Not?"         # the page a refused address is shown (HTTP 429)
GOTO_TIMEOUT_MS = 45_000
SCROLL_EVERY = 1.5                    # seconds between two small scrolls
SCROLL_PIXELS = 500

WINDOW = ("--window-position=0,0", "--window-size=1600,900")
# variant -> the recipe settings its browser is launched with (Recipe attributes)
LAUNCHES = {
    "": {"first_tab": False, "chrome_args": (), "block_resources": ("image", "font", "media")},
    "whole": {"first_tab": True, "chrome_args": WINDOW, "block_resources": None},
}


def is_validated(value):
    """Is this `bm_s` the one of a validated session (the long one)?"""
    return len(value or "") >= VALIDATED_LENGTH


def is_refusal(html):
    return REFUSAL_TITLE in (html or "")[:4000]


class ExpediaReviews(CookieMint):
    name = "expedia-reviews"
    box = "ubuntu"
    headless = False
    variants = {variant: SEED for variant in LAUNCHES}
    wait_for_cookie = PASS_COOKIE
    browserforge = False
    require_challenge = False         # handled here: the cookie's length decides
    poll = 0.5
    timeout = 45                      # seconds for the validated cookie to arrive after the page opened
    ttl_seconds = 12 * 3600           # a cookie sent unchanged was alive after 19 hours

    def market_country(self, variant, url=None):
        return None                   # www.expedia.com answers every country; the exit is GKE's choice

    def launched_as(self, variant):
        """A copy of this recipe with the variant's launch settings: the box
        shares one recipe object between concurrent mints."""
        setup = copy.copy(self)
        for name, value in LAUNCHES[variant or ""].items():
            setattr(setup, name, value)
        return setup

    def mint(self, proxy, variant: str = "") -> dict:
        self.seed_url(variant)            # an unknown variant -> RecipeError before any launch
        return self.launched_as(variant)._mint(proxy, variant or "")

    @staticmethod
    def _first_document(driver, url):
        """Open `url` -> the HTTP status of its document, read on the driver's own thread."""
        def go(page):
            resp = page.goto(url, referer="https://www.google.com/", wait_until="domcontentloaded",
                             timeout=GOTO_TIMEOUT_MS)
            return resp.status if resp is not None else None
        return driver.call(go)

    @staticmethod
    def _scroll(driver):
        try:
            driver.call(lambda page: page.mouse.wheel(0, SCROLL_PIXELS))
        except Exception:
            pass                          # the page is navigating: the next poll scrolls again

    def _mint(self, proxy, variant) -> dict:
        seed = self.seed_url(variant)
        label = (proxy or "").rsplit("@", 1)[-1] or "the box's own IP"
        tag = f"{self.name}[{variant or 'default'}]"
        started = time.monotonic()
        driver = self._launch_variant(proxy, variant)
        try:
            try:
                status = self._first_document(driver, seed)
            except Exception as e:
                raise RecipeError(f"{tag}: navigation failed on {label}: {type(e).__name__}: "
                                  f"{str(e).splitlines()[0][:120]}")
            deadline = time.monotonic() + self.timeout
            next_scroll = time.monotonic() + SCROLL_EVERY
            length = 0
            while True:
                try:
                    raw = driver.call(lambda page: page.context.cookies(SITE))
                except Exception:
                    raw = []
                jar = {c["name"]: c["value"] for c in raw}
                length = len(jar.get(PASS_COOKIE) or "")
                if is_validated(jar.get(PASS_COOKIE)):
                    break
                took = f"first document HTTP {status}, {time.monotonic() - started:.0f}s"
                try:
                    refused = status == 429 or is_refusal(driver.content())
                except Exception:
                    refused = False
                if refused:
                    raise RecipeError(f"{tag}: {label} was shown the {REFUSAL_TITLE!r} page ({took})")
                if time.monotonic() >= deadline:
                    raise RecipeError(f"{tag}: no validated {PASS_COOKIE} on {label}: the cookie is "
                                      f"{length} characters, the validated one is {VALIDATED_LENGTH} or more ({took})")
                if time.monotonic() >= next_scroll:
                    self._scroll(driver)
                    next_scroll = time.monotonic() + SCROLL_EVERY
                time.sleep(self.poll)
            ident = self.identity(driver, SITE)
            jar = {c["name"]: c["value"] for c in ident["cookies"]}
            if not is_validated(jar.get(PASS_COOKIE)):
                raise RecipeError(f"{tag}: the validated {PASS_COOKIE} was gone when the cookies were read on {label}")
            ident["tokens"] = {name: jar[name] for name in AKAMAI_COOKIES if name in jar}
            ident["exit_ip"] = bw_types._exit_ip(proxy)
            ident["expires_at"] = time.time() + self.ttl_seconds
            ident["proxy_port"] = bw_types._port(proxy)
            ident["variant"] = variant or ""
            ident["mint_seconds"] = round(time.monotonic() - started, 1)
            return ident
        finally:
            driver.close()

    @staticmethod
    def identity(driver, origin):
        # the hotel page keeps loading pieces after it shows: reading the
        # user-agent in the middle of a late navigation can fail once
        for attempt in range(4):
            try:
                return CookieMint.identity(driver, origin)
            except Exception:
                if attempt == 3:
                    raise
                time.sleep(0.5)


RECIPE = ExpediaReviews
