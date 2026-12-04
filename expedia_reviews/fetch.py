"""Expedia reviews transport: plain curl_cffi (chrome TLS) on www.expedia.com.
Every review, hotel and activity call is a POST to /graphql that carries a
cookie a real browser earned; the hotel suggestions are a plain GET.

The site (behind Akamai Bot Manager) answers /graphql with HTTP 429
("Provisioned request rate has been exceeded", 108 bytes) to every session
it has not validated. What passes is one cookie, `bm_s`, of a browser
session whose page reported to Akamai: the box mints it on a hotel page
(recipes/expedia_reviews.py), it is kept in an identity_pool.Pool shared by
every thread, and it is replayed here as the ONLY cookie of each call. It is
not bound to the browser or to the address it was earned on, and one sent
unchanged was alive after 20 hours (2026-12-03 to 12-04).

The cookie is needed and is not all: the site also weighs the address a
call comes from (pod probes, notes/config/expedia_reviews.md):
  * 2026-12-04 the server's own IP was refused with every new cookie (six
    of them, minted four ways), although it had answered every call the day
    before, and still answered one cookie it had seen then;
  * through config.EXPEDIA_REVIEWS_EXIT, a new address per session, the
    same cookies passed on most addresses and were refused on a few (1 of
    30 fresh exits; French, Italian and Polish exits of other pools were
    all refused).
So a refusal is read as the address's first: the session is dropped and the
call asked again on a new address, EXPEDIA_REVIEWS_MAX_RETRIES tries in
all. Only EXPEDIA_REVIEWS_COOKIE_REFUSALS refusals in a row, each on another
address, retire the cookie; the next try then waits for a new one.
  * the site refuses ONE address after about 650 calls in ten minutes and
    keeps it out for more than 43 minutes, so a session is replaced after
    EXPEDIA_REVIEWS_SESSION_CALLS calls.
  * config.EXPEDIA_REVIEWS_FALLBACK_EXIT, when one is named, takes a call's
    retries; none is: no second pool did better (same probes).

Traps of the site, each measured (2026-11-28, 2026-12-03):
  * a second `bm_s` (the one a session's jar picked up from an answer) next
    to ours is refused, so the jar is emptied before every call;
  * the `client-info` header is required (403 without it);
  * one POST takes a list of operations, about 90 of them (120 is answered
    413); 10 review pages in one POST come back whole, 20 come back empty;
  * an unknown hotel is HTTP 200 with an empty name, an id that is no number
    is a GraphQL error ("Invalid parameter [parameterName=propertyId").

Surfaces (one function each):
  REVIEWS        ReviewsQuery + ProductReviews, one POST: a hotel's review list, the hotel
                 page's own, with the same page of the reviews dialog
  DIALOG         ProductReviews (the reviews dialog with its filters) + the hotel's
                 PropertyDetailsQuery or the activity's ProductHeadline, one POST
  DETAILS        PropertyDetailsQuery + ProductHeadline + ReviewSummary, per hotel, one POST
  ACTIVITY       ProductHeadline + ProductReviews + ReviewSummary, one POST
  SEARCH         PropertySearchQuery   the hotels of a destination
  SUGGESTIONS    GET /api/v4/typeahead/<text>   hotels by name (no cookie)
  REGIONS        the same GET for a place name: cities, areas, landmarks and airports (no cookie)

Errors:
  ExpediaReviewsUpstreamError   transport failure, 5xx, an answer that is not what the call returns   retryable
  ExpediaReviewsBlocked         403 / 429, the "Bot or Not?" page, a cookie the box could not mint     retryable
  ExpediaReviewsBadRequest      the site rejected the parameters                                      final
  ExpediaReviewsNotFound        the hotel / activity does not exist                                   final
"""
import json
import secrets
import threading
import time
import uuid
from types import SimpleNamespace
from urllib.parse import quote, urlencode

import browser_client
import config
import egress
import identity_pool
from browser_client import BoxRefused, BoxUnavailable
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from scraper_utils import retry, sessions
from expedia_reviews import queries
from expedia_reviews.refs import SITE, activity_link, hotel_link, is_region_id

BOX_SITE = "expedia-reviews"
IMPERSONATE = "chrome"
PASS_COOKIE = "bm_s"
VALIDATED_LENGTH = 1050       # the first bm_s of a session is 976 characters and refused; the validated one is 1,088 to 1,136
GRAPHQL = SITE + "/graphql"
TYPEAHEAD = SITE + "/api/v4/typeahead/"
TIMEOUT = 40                  # 30 hotels' details in one POST answered in under 3 s; a 50-review page in about 1 s
REFUSAL_TITLE = "Bot or Not?"
MAX_OPERATIONS = 90           # operations one POST takes (30 hotels x 3 passed, 40 x 3 was answered 413)
MAX_SUGGESTIONS = 25          # the site returns 25 at most, whatever is asked
MAX_REGIONS = 10              # rows read for a place name: the city sat in the first three for Las Vegas, London, Chicago, Orlando and Paris (2026-12-04)

# What the hotel page sends with a /graphql call (samples/calls/p27-21-www_graphql.request.json,
# 2026-12-03). The trace headers are new per call (_trace); the session adds its own user-agent,
# client hints, accept-language and accept-encoding.
HOTEL_HEADERS = {
    "accept": "application/json, multipart/mixed",
    "client-info": "shopping-pwa,d74e451eee4171437eba821b9ca523160d98f58e,us-east-1",
    "content-type": "application/json",
    "origin": SITE,
    "priority": "u=1, i",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "tracestate": "dd=s:0;o:rum",
    "x-apollo-operation-type": "query",
    "x-datadog-origin": "rum",
    "x-datadog-sampling-priority": "0",
    "x-hcom-origin-id": "page.Hotels.Infosite.Information,H,30",
    "x-page-id": "page.Hotels.Infosite.Information,H,30",
    "x-parent-brand-id": "expedia",
    "x-product-line": "lodging",
    "x-shopping-product-line": "lodging",
}
# ... the activity page (samples/calls/p24-*-www_graphql.request.json) ...
ACTIVITY_HEADERS = {
    "accept": "*/*",
    "client-info": "lx-nimble,674b9ed3a67bdb02b3fff9f9beb43c6577a6be0d,us-west-2",
    "content-type": "application/json",
    "origin": SITE,
    "priority": "u=1, i",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "x-hcom-origin-id": "page.LX.Infosite.Information,A,30",
    "x-page-id": "page.LX.Infosite.Information,A,30",
}
# ... and the search form's suggestion call.
SUGGESTION_HEADERS = {
    "accept": "application/json, text/plain, */*",
    "priority": "u=1, i",
    "referer": SITE + "/",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}

# What the site says in a GraphQL error for an id it cannot be: "abc", 0.
_BAD_ID_MARKERS = ("Invalid parameter [parameterName=propertyId", "Invalid PropertyId", "getProductEntitiesById")


class ExpediaReviewsUpstreamError(UpstreamError):
    """Transport failure, 5xx or an answer that is not what the call returns — retryable."""


class ExpediaReviewsBlocked(ExpediaReviewsUpstreamError, Blocked):
    """403 / 429, the "Bot or Not?" page, or a cookie the box could not mint —
    retryable on another exit or with the next cookie."""


class ExpediaReviewsBadRequest(BadRequest):
    """The site rejected the parameters — never retried."""


class ExpediaReviewsNotFound(NotFound):
    """The hotel or activity does not exist — never retried."""


# ---- exits and sessions ----------------------------------------------------------------
# The thread-local holds the thread's sessions (one per lane) and the try count of the
# call in flight.
_local = threading.local()

FIRST, FALLBACK = "first", "fallback"


def _fallback_exit():
    return config.EXPEDIA_REVIEWS_FALLBACK_EXIT or None


def _lane():
    """The lane of this try: the first exit for a call's first try, the
    fallback (when one is configured) for its retries."""
    if _fallback_exit() and getattr(_local, "tries", 0) > 0:
        return FALLBACK
    return FIRST


def _build_session(lane):
    sess = egress.exit_session(config.EXPEDIA_REVIEWS_EXIT if lane == FIRST else _fallback_exit(),
                               impersonate=IMPERSONATE)
    sess.expedia_calls = 0
    return sess


def _session(lane):
    """The thread's session of a lane. A session is one address: it is
    replaced after EXPEDIA_REVIEWS_SESSION_CALLS calls, well under what gets
    an address refused."""
    store = sessions.thread_store(_local)
    sess = store.get(lane)
    if sess is not None and sess.expedia_calls >= config.EXPEDIA_REVIEWS_SESSION_CALLS:
        sessions.drop_keyed(store, lane)
    sess = sessions.keyed(store, lane, lambda: _build_session(lane), 2)
    sess.expedia_calls += 1
    return sess


def _drop_session(lane=None):
    """Close the thread's session of a lane (every lane when none is named),
    so the retry rides a new address."""
    store = sessions.thread_store(_local)
    for name in ([lane] if lane else list(store)):
        sessions.drop_keyed(store, name)


def _retrying(fn):
    """Run fn() under the site's retry policy (ExpediaReviewsUpstreamError
    only; NotFound / BadRequest surface at once), EXPEDIA_REVIEWS_MAX_RETRIES
    tries. A failed try drops the session it rode: the next one rides a new
    address."""
    _local.tries = 0

    def failed(error):
        _local.tries = getattr(_local, "tries", 0) + 1
        _drop_session(getattr(_local, "lane", None))

    policy = SimpleNamespace(MAX_RETRIES=max(1, int(config.EXPEDIA_REVIEWS_MAX_RETRIES)),
                             RETRY_BACKOFF=config.EXPEDIA_REVIEWS_RETRY_BACKOFF)
    try:
        return retry.run(fn, policy, ExpediaReviewsUpstreamError, failed)
    finally:
        _local.tries = 0


def is_refusal_page(text):
    return REFUSAL_TITLE in (text or "")[:4000]


def _send(method, url, headers, label, body=None, cookie=None):
    """One request on the lane of this try. The transport's failures, a
    refusal and a 5xx are raised here; every other answer goes back to the
    surface that asked."""
    lane = _local.lane = _lane()
    sess = _session(lane)
    try:
        sess.cookies.clear()        # every call goes out with the cookie its headers name, nothing else
    except Exception:
        pass
    try:
        resp = sess.request(method, url, headers=headers, data=body, timeout=TIMEOUT)
    except Exception as e:
        raise ExpediaReviewsUpstreamError(f"request failed on {label}: {type(e).__name__}: {e}")
    status = resp.status_code
    html = "html" in (resp.headers.get("content-type") or "").lower()
    if status in (401, 403, 429) or (html and is_refusal_page(resp.text)):
        _refused(cookie)
        raise ExpediaReviewsBlocked(f"HTTP {status} on {label}")
    if status >= 500:
        raise ExpediaReviewsUpstreamError(f"HTTP {status} on {label}")
    return resp


# ---- the cookie: earned by a browser on the box, replayed here --------------------------------

class Cookie(identity_pool.Identity):
    """One minted `bm_s` (`value`) with the refusals it met in a row."""

    def __init__(self, value, exit=None, expires_at=None):
        super().__init__(value, exit=exit, expires_at=expires_at)
        self.refusals = 0
        self.refreshing = False     # a background re-mint was started for it


def is_validated(value):
    """Is this `bm_s` the one of a validated session (the long one)?"""
    return len(value or "") >= VALIDATED_LENGTH


def _cookie_of(ident):
    value = (ident.get("tokens") or {}).get(PASS_COOKIE)
    if not value:
        value = next((c.get("value") for c in ident.get("cookies") or [] if c.get("name") == PASS_COOKIE), None)
    return value or None


def _trace():
    """The trace headers the page's script writes on every call: two ids of
    its own, the same two in the tracer's forms."""
    trace, parent = secrets.token_hex(8), secrets.token_hex(8)
    return {"ctx-view-id": str(uuid.uuid4()), "trace-id": str(uuid.uuid4()),
            "traceparent": f"00-{'0' * 16}{trace}-{parent}-00",
            "x-datadog-trace-id": str(int(trace, 16)), "x-datadog-parent-id": str(int(parent, 16))}


def _graphql_headers(base, referer, value):
    headers = dict(base, referer=referer, cookie=f"{PASS_COOKIE}={value}")
    if "tracestate" in base:
        headers.update(_trace())
    else:
        headers["ctx-view-id"] = str(uuid.uuid4())
    return headers


PROOF_HOTEL = "41245"


PROOF_ADDRESSES = 3


def _proves(value):
    """Does a minted cookie pass away from its browser? One small call (a
    hotel's headline) on a new session of the scraper's exit. An address
    may refuse a good cookie, so only PROOF_ADDRESSES refusals, each on
    another address, say no; a transport failure says nothing and leaves
    the cookie to its first real call."""
    body = json.dumps([queries.headline(queries.HOTEL, PROOF_HOTEL)])
    headers = _graphql_headers(HOTEL_HEADERS, hotel_link(PROOF_HOTEL), value)
    refused = 0
    for _ in range(PROOF_ADDRESSES):
        sess = egress.exit_session(config.EXPEDIA_REVIEWS_EXIT, impersonate=IMPERSONATE)
        try:
            resp = sess.post(GRAPHQL, headers=headers, data=body, timeout=TIMEOUT)
        except Exception:
            continue
        finally:
            sessions.close_quietly(sess)
        if resp.status_code == 200 and "productHeadline" in resp.text:
            return True
        if resp.status_code in (401, 403, 429):
            refused += 1
    return refused < PROOF_ADDRESSES


def _mint(key, hint):
    """The pool's mint: a hotel page opened on the box through an address of
    EXPEDIA_REVIEWS_MINT_EXIT. Akamai validates a session on some addresses
    only, so a refused mint, a cookie that is not the validated one and a
    cookie its first calls refuse are tried again on the next address, up to
    EXPEDIA_REVIEWS_MINT_TRIES. Box errors of the last try propagate."""
    last = None
    for attempt in range(max(1, int(config.EXPEDIA_REVIEWS_MINT_TRIES))):
        proxy = egress.exit_proxy(config.EXPEDIA_REVIEWS_MINT_EXIT)
        started = time.monotonic()
        try:
            ident = browser_client.mint(BOX_SITE, proxy=proxy, variant=config.EXPEDIA_REVIEWS_MINT_VARIANT)
        except BoxRefused as e:
            last = e
            continue
        value = _cookie_of(ident)
        if not is_validated(value):
            last = BoxRefused(f"the browser box answered without a validated {PASS_COOKIE} cookie "
                              f"({len(value or '')} characters)")
            continue
        if not _proves(value):
            last = BoxRefused(f"the minted {PASS_COOKIE} cookie was refused on {PROOF_ADDRESSES} addresses")
            continue
        print(f"expedia-reviews: {PASS_COOKIE} minted in {time.monotonic() - started:.1f}s (try {attempt + 1})")
        expires_at = min(float(ident.get("expires_at") or float("inf")),
                         time.time() + config.EXPEDIA_REVIEWS_COOKIE_MAX_AGE)
        return Cookie(value, exit=proxy, expires_at=expires_at)
    raise last


MINT_WAIT = 180       # seconds a caller waits for a mint in flight (a mint is 15-45 s, up to EXPEDIA_REVIEWS_MINT_TRIES of them)
_cookies = identity_pool.Pool(BOX_SITE, lambda key, hint: _mint(key, hint),
                              max_age=lambda: config.EXPEDIA_REVIEWS_COOKIE_MAX_AGE, mint_wait=MINT_WAIT,
                              mints_per_minute=lambda: config.EXPEDIA_REVIEWS_MINTS_PER_MINUTE)
_cookie_lock = threading.Lock()     # the refusal count and the refresh flag of a cookie


def _refresh(cookie):
    try:
        _cookies.get(replace=cookie)        # the old cookie serves until the new one lands
    except Exception as e:
        print(f"expedia-reviews: background cookie refresh failed: {type(e).__name__}: {e}")


def _cookie():
    """The shared cookie, minted when there is none; ONE background re-mint
    is started for a cookie past EXPEDIA_REVIEWS_COOKIE_REFRESH_AGE, so the
    request that finds it expired is not the one that waits."""
    try:
        cookie = _cookies.get()
    except identity_pool.MintBudgetExceeded as e:
        raise ExpediaReviewsBlocked(f"expedia-reviews: {e}")
    except (BoxUnavailable, BoxRefused) as e:
        raise ExpediaReviewsBlocked(f"cookie mint failed: {type(e).__name__}: {e}")
    if time.monotonic() - cookie.minted_at >= config.EXPEDIA_REVIEWS_COOKIE_REFRESH_AGE:
        with _cookie_lock:
            start, cookie.refreshing = not cookie.refreshing, True
        if start:
            threading.Thread(target=_refresh, args=(cookie,), name="expedia-reviews-cookie-refresh",
                             daemon=True).start()
    return cookie


def _refused(cookie):
    """A call was refused. The address may be the reason (the try's session
    is dropped by the retry), so the cookie is retired only after
    EXPEDIA_REVIEWS_COOKIE_REFUSALS refusals in a row, each on another
    address."""
    if cookie is None:
        return
    with _cookie_lock:
        cookie.refusals += 1
        spent = cookie.refusals >= config.EXPEDIA_REVIEWS_COOKIE_REFUSALS
    if spent:
        _cookies.retire(cookie)


def _passed(cookie):
    with _cookie_lock:
        cookie.refusals = 0


# ---- /graphql -----------------------------------------------------------------------------

def _graphql(operations, base_headers, referer, label):
    """POST a list of operations -> the list of their answers, in the same
    order (each {"data": …} and, for a failed one, {"errors": […]})."""
    if len(operations) > MAX_OPERATIONS:
        raise ExpediaReviewsBadRequest(f"{label}: {len(operations)} operations in one call, the site takes {MAX_OPERATIONS}")
    body = json.dumps(operations)

    def once():
        cookie = _cookie()
        resp = _send("POST", GRAPHQL, _graphql_headers(base_headers, referer, cookie.value), label,
                     body=body, cookie=cookie)
        if resp.status_code == 413:
            raise ExpediaReviewsBadRequest(f"{label}: the site answered that the request is too large")
        try:
            answers = resp.json()
        except Exception:
            raise ExpediaReviewsUpstreamError(f"non-JSON answer on {label} (HTTP {resp.status_code}): "
                                              f"{(resp.text or '')[:120]!r}")
        if isinstance(answers, dict):
            answers = [answers]
        if resp.status_code != 200 or not isinstance(answers, list) or len(answers) != len(operations):
            raise ExpediaReviewsUpstreamError(f"HTTP {resp.status_code} on {label}: {_first_error(answers) or 'not the answers asked for'}")
        _passed(cookie)
        return answers
    return _retrying(once)


def _first_error(answers):
    for answer in answers if isinstance(answers, list) else [answers]:
        for error in (answer.get("errors") if isinstance(answer, dict) else None) or []:
            message = error.get("message") if isinstance(error, dict) else None
            if message:
                return str(message)[:300]
    return ""


def is_bad_id(answer):
    """Is this answer the site's error for an id it cannot be?"""
    message = _first_error(answer)
    return any(marker in message for marker in _BAD_ID_MARKERS)


def field(answer, name, label, optional=False):
    """answer["data"][name]. A missing one is the site's bad-id error
    (ExpediaReviewsNotFound), nothing at all for an optional field (None),
    or an answer that is not what the call returns (retryable)."""
    data = (answer.get("data") or {}).get(name) if isinstance(answer, dict) else None
    if data is not None:
        return data
    if is_bad_id(answer):
        raise ExpediaReviewsNotFound(f"{label} not found")
    if optional:
        return None
    raise ExpediaReviewsUpstreamError(f"{label}: {_first_error(answer) or 'the answer came back empty'}")


def _checked(fetch_answers, check):
    """fetch_answers() -> its answers once check(answers) does not raise; an
    answer that is not what the call returns is asked again (the site
    answers a POST with every operation empty now and then)."""
    def once():
        answers = fetch_answers()
        check(answers)
        return answers
    policy = SimpleNamespace(MAX_RETRIES=2, RETRY_BACKOFF=config.EXPEDIA_REVIEWS_RETRY_BACKOFF)
    return retry.run(once, policy, ExpediaReviewsUpstreamError, None)


# ---- surfaces -----------------------------------------------------------------------------

REVIEW_PAGE_SIZE = 50     # the most one call returns, for both review calls (100 and 500 are answered with 50)
MAX_REVIEW_ROWS = 10_000  # how deep one sort reaches: a start past it repeats the last window
SEARCH_PAGE_SIZE = 50     # the search page's own size
MAX_SEARCH_ROWS = 500     # a destination lists about 500 hotels at most (a start of 500 is empty)


def _any_of(found, names, label):
    """Raises unless one of the answers carries its field (or the site's bad-id error)."""
    for answer, name in zip(found, names):
        if (answer.get("data") or {}).get(name) or is_bad_id(answer):
            return
    raise ExpediaReviewsUpstreamError(f"{label}: {_first_error(found) or 'the answers came back empty'}")


def fetch_hotel_reviews(hotel_id, page_index, page_sort, dialog_sort, search=None):
    """REVIEWS + DIALOG, one POST -> (propertyInfo, productReviewDetails):
    page `page_index` (50 reviews) of the hotel page's own list in its
    `page_sort` token, and the same page of the reviews dialog in its
    `dialog_sort` token (not sent with `search`: the dialog's text search
    answers "No results" for common words). Either is None when the site
    did not answer that operation; an unknown hotel has an empty name."""
    label = f"reviews of hotel {hotel_id}"
    operations = [queries.hotel_reviews(hotel_id, page_index * REVIEW_PAGE_SIZE, REVIEW_PAGE_SIZE, page_sort, search)]
    names = ["propertyInfo"]
    if not search:
        operations.append(queries.product_reviews(queries.HOTEL, hotel_id, page_index, REVIEW_PAGE_SIZE, dialog_sort))
        names.append("productReviewDetails")
    answers = _checked(lambda: _graphql(operations, HOTEL_HEADERS, hotel_link(hotel_id), label),
                       lambda found: _any_of(found, names, label))
    info = field(answers[0], "propertyInfo", f"hotel {hotel_id}", optional=True)
    dialog = field(answers[1], "productReviewDetails", f"hotel {hotel_id}", optional=True) if len(answers) > 1 else None
    return info, dialog


def fetch_hotel_reviews_filtered(hotel_id, page_index, sort, traveler_type=None, ratings=(), with_photos=False):
    """DIALOG + the hotel's name and review summary, one POST ->
    (productReviewDetails, propertyInfo or None): page `page_index` of the
    reviews dialog with its filters (the site's own tokens)."""
    thing = f"hotel {hotel_id}"
    operations = [queries.product_reviews(queries.HOTEL, hotel_id, page_index, REVIEW_PAGE_SIZE, sort, traveler_type,
                                          ratings, with_photos),
                  queries.hotel_details(hotel_id)]
    answers = _checked(lambda: _graphql(operations, HOTEL_HEADERS, hotel_link(hotel_id), f"reviews of {thing}"),
                       lambda found: field(found[0], "productReviewDetails", thing))
    return field(answers[0], "productReviewDetails", thing), field(answers[1], "propertyInfo", thing, optional=True)


def fetch_activity_reviews(activity_id, page_index, sort, traveler_type=None, ratings=()):
    """DIALOG + the activity's headline, one POST -> (productReviewDetails,
    productHeadline or None). An unknown activity has an empty headline."""
    thing = f"activity {activity_id}"
    operations = [queries.product_reviews(queries.ACTIVITY, activity_id, page_index, REVIEW_PAGE_SIZE, sort,
                                          traveler_type, ratings),
                  queries.headline(queries.ACTIVITY, activity_id)]
    answers = _checked(lambda: _graphql(operations, ACTIVITY_HEADERS, activity_link(activity_id), f"reviews of {thing}"),
                       lambda found: field(found[0], "productReviewDetails", thing))
    return field(answers[0], "productReviewDetails", thing), field(answers[1], "productHeadline", thing, optional=True)


def fetch_hotel_details(hotel_ids):
    """DETAILS -> one (details answer, headline answer, AI summary answer)
    per hotel, in the order given: three operations per hotel, all in one
    POST. The answers are raw: field() reads them."""
    operations = []
    for hotel_id in hotel_ids:
        operations += [queries.hotel_details(hotel_id), queries.headline(queries.HOTEL, hotel_id),
                       queries.ai_summary(queries.HOTEL, hotel_id)]
    label = f"details of hotel {hotel_ids[0]}" if len(hotel_ids) == 1 else f"details of {len(hotel_ids)} hotels"

    def check(found):
        if not any((answer.get("data") or {}).get("propertyInfo") or is_bad_id(answer) for answer in found[0::3]):
            raise ExpediaReviewsUpstreamError(f"{label}: every answer came back empty")
    answers = _checked(lambda: _graphql(operations, HOTEL_HEADERS, hotel_link(hotel_ids[0]), label), check)
    return [tuple(answers[index:index + 3]) for index in range(0, len(answers), 3)]


def fetch_activity_details(activity_id):
    """ACTIVITY -> (headline answer, reviews answer, AI summary answer) of
    an activity, one POST. The reviews answer carries the score, the review
    count and the category scores."""
    operations = [queries.headline(queries.ACTIVITY, activity_id),
                  queries.product_reviews(queries.ACTIVITY, activity_id, 0, 1),
                  queries.ai_summary(queries.ACTIVITY, activity_id)]
    thing = f"activity {activity_id}"
    answers = _checked(lambda: _graphql(operations, ACTIVITY_HEADERS, activity_link(activity_id), f"details of {thing}"),
                       lambda found: field(found[1], "productReviewDetails", thing))
    return tuple(answers)


def fetch_hotel_search(location, start, sort, guest_rating=None, stars=(), property_types=()):
    """SEARCH -> propertySearch: 50 hotels of a destination from row
    `start`. An unknown place comes back with no region id (a name) or no
    region name (an id) and no hotels."""
    label = f"hotel search in {location!r}"
    operation = queries.hotel_search(location, start, SEARCH_PAGE_SIZE, sort, guest_rating, stars, property_types)
    referer = f"{SITE}/Hotel-Search?" + urlencode({"regionId" if is_region_id(location) else "destination": location})
    answers = _checked(lambda: _graphql([operation], HOTEL_HEADERS, referer, label),
                       lambda found: field(found[0], "propertySearch", label))
    return field(answers[0], "propertySearch", label)


def _typeahead(query, params, label):
    """The search form's own completion for a text (GET, no cookie) -> its
    JSON (`sr`: the rows; an unknown text has none)."""
    url = f"{TYPEAHEAD}{quote(query, safe='')}?{urlencode(params)}"

    def once():
        resp = _send("GET", url, SUGGESTION_HEADERS, label)
        if resp.status_code != 200:
            raise ExpediaReviewsUpstreamError(f"HTTP {resp.status_code} on {label}")
        try:
            data = resp.json()
        except Exception:
            raise ExpediaReviewsUpstreamError(f"non-JSON answer on {label}: {(resp.text or '')[:120]!r}")
        if not isinstance(data, dict):
            raise ExpediaReviewsUpstreamError(f"unexpected answer on {label}: {(resp.text or '')[:120]!r}")
        return data
    return _retrying(once)


def fetch_suggestions(query, limit):
    """SUGGESTIONS -> the JSON of the search form's own completion, hotels
    only (`sr`: the rows; an unknown text has none). No cookie."""
    return _typeahead(query, {"client": "SearchForm", "lob": "HOTELS", "locale": "en_US", "siteid": 1,
                              "maxresults": min(int(limit), MAX_SUGGESTIONS), "format": "json", "regiontype": 128},
                      f"suggestions for {query!r}")


def fetch_regions(query):
    """REGIONS -> the same completion for a place name: the cities, areas,
    landmarks and airports it may mean (regiontype 95), each with its region
    id (`gaiaId`). parsers.pick_region reads the one a person means. No cookie."""
    return _typeahead(query, {"client": "SearchForm", "lob": "HOTELS", "locale": "en_US", "siteid": 1,
                              "maxresults": MAX_REGIONS, "format": "json", "regiontype": 95},
                      f"places named {query!r}")
