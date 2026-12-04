"""Configuration for the Expedia Reviews Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT                    port the API listens on (default 8000)
    EXPEDIA_REVIEWS_PROXY   proxy URL for every request, e.g. http://user:pass@host:port
                            (default: none, requests go out from your own connection).
                            From a home connection the scraper runs as is. On a server, set a
                            datacenter proxy: an ISP proxy (a datacenter address on a home internet
                            line) works best, because Expedia turns away most cloud server
                            addresses. A rotating one keeps you going past Expedia's limit of about
                            650 calls in ten minutes per address.
    CACHE                   0 fetches anew on every call (default 1: an answer is kept in memory for
                            a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

EXPEDIA_REVIEWS_PROXY = os.environ.get("EXPEDIA_REVIEWS_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
EXPEDIA_REVIEWS_COOKIE_MAX_AGE = 12 * 3600
EXPEDIA_REVIEWS_COOKIE_REFRESH_AGE = 10 * 3600
EXPEDIA_REVIEWS_COOKIE_REFUSALS = 3
EXPEDIA_REVIEWS_EXIT = EXPEDIA_REVIEWS_PROXY      # the exit every session leaves through: your proxy, or direct
EXPEDIA_REVIEWS_FALLBACK_EXIT = None
EXPEDIA_REVIEWS_MAX_RETRIES = 4
EXPEDIA_REVIEWS_MINTS_PER_MINUTE = 4
EXPEDIA_REVIEWS_MINT_EXIT = EXPEDIA_REVIEWS_PROXY      # the exit the code gives Chrome: your proxy, or direct
EXPEDIA_REVIEWS_MINT_TRIES = 4
EXPEDIA_REVIEWS_MINT_VARIANT = ''
EXPEDIA_REVIEWS_RETRY_BACKOFF = 0.5
EXPEDIA_REVIEWS_SESSION_CALLS = 300
MAX_RETRIES = 3
RETRY_BACKOFF = 2
def burst_slots(share):
    return share


def exit_geo(proxy, timeout=12):
    """Geo of a proxy's exit IP, looked up THROUGH the proxy (ip-api.com, free
    tier, keyed per exit IP so the quota is never shared). Returns the dict
    {countryCode, regionName, city, lat, lon, timezone, query, proxy, hosting}
    or None on any failure — callers keep their configured/system timezone then.
    `proxy` / `hosting` are ip-api's flags for a known proxy address and for
    a server network (exit_pools.py reads them); lat/lon are camoufox's
    geolocation when its own GeoIP database does not know the exit
    (camoufox_driver.geo_fallback)."""
    try:
        import requests
        r = requests.get(
            "http://ip-api.com/json/?fields=status,countryCode,regionName,city,lat,lon,timezone,query,proxy,hosting",
            proxies={"http": proxy, "https": proxy}, timeout=timeout)
        d = r.json()
        if d.get("status") == "success" and d.get("timezone"):
            return d
    except Exception:
        pass
    return None

