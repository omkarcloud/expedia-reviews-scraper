"""Offline tests for the Expedia reviews transport: what goes out (the
cookie alone, the page's headers, a list of operations in one POST), which
address a call rides (a session replaced after its calls, a failed try on
a new address, the fallback exit for retries when one is named), the cookie
pool (one mint shared by every call, a mint tried on the next address, a
cookie retired only after refusals in a row) and the error taxonomy. Fake
box, fake sessions, no network.

    python -m pytest expedia_reviews/test_fetch.py -q
"""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from browser_client import BoxRefused, BoxUnavailable  # noqa: E402
from expedia_reviews import fetch, queries, refs  # noqa: E402

LONG = "v" * 1112                    # a validated bm_s
REFUSED = '{"message":"Provisioned request rate has been exceeded","error":"Too Many Requests","statusCode":429}'
BOT_PAGE = "<!DOCTYPE html><html><head><title>Bot or Not?</title></head><body></body></html>"
BAD_ID = {"errors": [{"message": "Exception while fetching data (/propertyInfo) : Invalid parameter "
                                 "[parameterName=propertyId, parameterValue=0]"}], "data": None}


class _Resp:
    def __init__(self, status=200, body=None, content_type="application/json"):
        self.status_code = status
        self.text = body if isinstance(body, str) else json.dumps(body if body is not None else {})
        self.headers = {"content-type": content_type}

    def json(self):
        return json.loads(self.text)


def answers(*fields):
    """A /graphql answer: one {"data": {field: …}} per operation."""
    return _Resp(200, [{"data": {name: value}} for name, value in fields])


class _Jar:
    def __init__(self):
        self.cleared = 0

    def clear(self):
        self.cleared += 1


class _Session:
    def __init__(self, net, exit_name):
        self.net, self.exit, self.cookies, self.closed = net, exit_name, _Jar(), False

    def request(self, method, url, headers=None, data=None, timeout=None):
        return self.net.answer(self, method, url, headers, data)

    def post(self, url, headers=None, data=None, timeout=None):
        return self.net.answer(self, "POST", url, headers, data)

    def close(self):
        self.closed = True


class _Net:
    """The fake site: answers from a queue (the last answer repeats), or by
    exit name through `by_exit`; records every call and every session."""

    def __init__(self):
        self.queue, self.by_exit, self.calls, self.sessions = [answers(("x", 1))], None, [], []

    def say(self, *queue):
        self.queue = list(queue)

    def session(self, exit_name, impersonate=None):
        assert impersonate == "chrome"
        sess = _Session(self, exit_name)
        self.sessions.append(sess)
        return sess

    def answer(self, sess, method, url, headers, data):
        self.calls.append({"exit": sess.exit, "session": sess, "method": method, "url": url, "headers": headers,
                           "body": data})
        if self.by_exit is not None:
            answer = self.by_exit(sess.exit)
        else:
            answer = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def exits(self):
        return [call["exit"] for call in self.calls]


@pytest.fixture(autouse=True)
def net(monkeypatch):
    site = _Net()
    monkeypatch.setattr(fetch.egress, "exit_session", site.session)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_EXIT", "datacenter:isp")
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_FALLBACK_EXIT", None)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_SESSION_CALLS", 300)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_MAX_RETRIES", 4)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_RETRY_BACKOFF", 0)

    def clean():
        fetch._drop_session()
        fetch._local.tries = 0
    clean()
    yield site
    clean()


@pytest.fixture(autouse=True)
def box(monkeypatch):
    """A fake browser box: every mint is a new validated cookie; `box.mints`
    lists the proxies it was sent, `box.proofs` the cookies proven."""
    class Box:
        mints, proofs, fail, refuse_first, short_first, unproven_first = [], [], None, 0, 0, 0

    def mint(site, proxy=None, variant=""):
        assert site == "expedia-reviews"
        Box.mints.append(proxy)
        if Box.fail is not None:
            raise Box.fail
        if len(Box.mints) <= Box.refuse_first:
            raise BoxRefused("expedia-reviews[default]: the hotel page was refused")
        value = f"cookie-{len(Box.mints)}-"
        value += "s" * (976 - len(value)) if len(Box.mints) <= Box.short_first else "v" * (1112 - len(value))
        return {"tokens": {"bm_s": value, "ak_bmsc": "x"}, "expires_at": time.time() + 12 * 3600}

    def proves(value):
        Box.proofs.append(value)
        return len(Box.proofs) > Box.unproven_first

    exits = iter(f"http://exit-{n}" for n in range(1, 100))
    monkeypatch.setattr(fetch.browser_client, "mint", mint)
    monkeypatch.setattr(fetch.egress, "exit_proxy", lambda name: next(exits))
    monkeypatch.setattr(fetch, "_proves", proves)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_MINT_TRIES", 3)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_MINTS_PER_MINUTE", 100)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_COOKIE_REFUSALS", 3)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_COOKIE_MAX_AGE", 12 * 3600)
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_COOKIE_REFRESH_AGE", 10 * 3600)
    fetch._cookies.reset()
    yield Box
    fetch._cookies.reset()


def call(operations=1, headers=fetch.HOTEL_HEADERS):
    return fetch._graphql([{"operationName": f"Op{n}"} for n in range(operations)], headers, "https://www.expedia.com/x", "test")


# ---- what goes out ---------------------------------------------------------------------

def test_a_review_call_goes_out_as_the_hotel_page_sends_it(net):
    net.say(answers(("propertyInfo", {"id": "41245"}), ("productReviewDetails", {"reviews": {}})))
    info, dialog = fetch.fetch_hotel_reviews("41245", 2, "NEWEST_TO_OLDEST", "urn:sort", None)
    assert (info, dialog) == ({"id": "41245"}, {"reviews": {}})
    sent = net.calls[0]
    assert (sent["method"], sent["url"], sent["exit"]) == ("POST", "https://www.expedia.com/graphql", "datacenter:isp")
    headers = sent["headers"]
    assert headers["cookie"].startswith("bm_s=cookie-1-") and ";" not in headers["cookie"]      # the pass cookie alone
    assert headers["client-info"].startswith("shopping-pwa,") and headers["content-type"] == "application/json"
    assert headers["referer"] == "https://www.expedia.com/h41245.Hotel-Information"
    assert headers["origin"] == "https://www.expedia.com" and headers["x-page-id"] == "page.Hotels.Infosite.Information,H,30"
    assert headers["traceparent"].startswith("00-0000000000000000") and headers["x-datadog-trace-id"].isdigit()
    assert not {"user-agent", "accept-language"} & set(headers)      # the session writes its own
    assert sent["session"].cookies.cleared == 1                      # a cookie the jar picked up never rides along
    first, second = json.loads(sent["body"])
    assert first["operationName"] == "ReviewsQuery" and first["variables"]["propertyId"] == "41245"
    counts = {row["id"]: row["value"] for row in first["variables"]["searchCriteria"]["secondary"]["counts"]}
    assert counts == {"startIndex": 100, "size": 50}
    assert second["operationName"] == "ProductReviews" and second["variables"]["productIdentifier"]["id"] == "41245"
    dialog_counts = second["variables"]["productIdentifier"]["travelSearchCriteria"]["property"]["secondary"]["counts"]
    assert {row["id"]: row["value"] for row in dialog_counts} == {"pageIndex": 2, "size": 50}


def test_every_call_has_trace_ids_of_its_own(net):
    call(), call()
    one, two = (sent["headers"] for sent in net.calls)
    assert one["trace-id"] != two["trace-id"] and one["traceparent"] != two["traceparent"]
    assert one["cookie"] == two["cookie"]


def test_a_searched_page_asks_the_hotel_pages_list_alone(net):
    net.say(answers(("propertyInfo", {"id": "41245"})))
    info, dialog = fetch.fetch_hotel_reviews("41245", 0, "NEWEST_TO_OLDEST", "urn:sort", "pool")
    assert dialog is None and info == {"id": "41245"}
    (operation,) = json.loads(net.calls[0]["body"])
    selections = {row["id"]: row["value"] for row in operation["variables"]["searchCriteria"]["secondary"]["selections"]}
    assert selections == {"sortBy": "NEWEST_TO_OLDEST", "searchTerm": "pool"}


def test_a_filtered_page_asks_the_dialog_and_the_hotel(net):
    net.say(answers(("productReviewDetails", {"reviews": {}}), ("propertyInfo", {"id": "41245"})))
    dialog, info = fetch.fetch_hotel_reviews_filtered("41245", 1, "urn:sort", "urn:couples", ["urn:poor", "urn:terrible"], True)
    assert (dialog, info) == ({"reviews": {}}, {"id": "41245"})
    reviews, details = json.loads(net.calls[0]["body"])
    assert (reviews["operationName"], details["operationName"]) == ("ProductReviews", "PropertyDetailsQuery")
    secondary = reviews["variables"]["productIdentifier"]["travelSearchCriteria"]["property"]["secondary"]
    chosen = [(row["id"], row["value"]) for row in secondary["selections"]]
    assert ("sortBy", "urn:sort") in chosen and ("travelerType", "urn:couples") in chosen
    assert [value for name, value in chosen if name == "guestRating"] == ["urn:poor", "urn:terrible"]
    assert ("reviewsWithPhotos", "true") in chosen


def test_an_activity_call_goes_out_as_the_activity_page_sends_it(net):
    net.say(answers(("productReviewDetails", {"reviews": {}}), ("productHeadline", {"primary": "Fly LINQ Zipline"})))
    dialog, headline = fetch.fetch_activity_reviews("533318", 0, "urn:sort", "urn:solo", ["urn:terrible"])
    assert headline == {"primary": "Fly LINQ Zipline"}
    headers = net.calls[0]["headers"]
    assert headers["client-info"].startswith("lx-nimble,") and headers["x-page-id"] == "page.LX.Infosite.Information,A,30"
    assert headers["referer"] == "https://www.expedia.com/things-to-do/activity.a533318.activity-details"
    assert "traceparent" not in headers and headers["ctx-view-id"]
    reviews, name = json.loads(net.calls[0]["body"])
    product = reviews["variables"]["productIdentifier"]
    assert product["type"] == "ACTIVITY_ID" and product["id"] == "533318"
    criteria = product["travelSearchCriteria"]["activity"]
    assert criteria["primary"]["dateRange"]["startDate"]["year"] >= 2026      # the activity call needs a date range
    assert ("reviewsWithPhotos", "true") not in [(row["id"], row["value"]) for row in criteria["secondary"]["selections"]]
    assert name["operationName"] == "ProductHeadline"


def test_details_of_several_hotels_are_one_post(net):
    net.say(_Resp(200, [{"data": {"propertyInfo": {"id": "1"}}}, {"data": {"productHeadline": {}}}, {"data": {}},
                        {"data": {"propertyInfo": None}}, {"data": {}}, {"data": {}}]))
    found = fetch.fetch_hotel_details(["1", "2"])
    assert len(net.calls) == 1 and len(found) == 2 and len(found[0]) == 3
    names = [operation["operationName"] for operation in json.loads(net.calls[0]["body"])]
    assert names == ["PropertyDetailsQuery", "ProductHeadline", "ReviewSummary"] * 2


def test_an_activitys_details_are_one_post(net):
    net.say(_Resp(200, [{"data": {"productHeadline": {"primary": "x"}}}, {"data": {"productReviewDetails": {"summary": {}}}},
                        {"data": {"productReviewSummary": None}}]))
    headline, reviews, summary = fetch.fetch_activity_details("533318")
    assert headline["data"]["productHeadline"] == {"primary": "x"}
    names = [operation["operationName"] for operation in json.loads(net.calls[0]["body"])]
    assert names == ["ProductHeadline", "ProductReviews", "ReviewSummary"]


def test_a_search_names_a_region_id_or_a_place(net):
    net.say(answers(("propertySearch", {"summary": {}})))
    fetch.fetch_hotel_search("2008", 50, "RECOMMENDED", "45", ["40", "50"], ["HOTEL"])
    fetch.fetch_hotel_search("Paris, France", 0, "REVIEW")
    by_id, by_name = (json.loads(sent["body"])[0]["variables"]["criteria"] for sent in net.calls)
    assert by_id["primary"]["destination"] == {"regionId": "2008"}
    assert {row["id"]: row["value"] for row in by_id["secondary"]["counts"]} == {"resultsStartingIndex": 50, "resultsSize": 50}
    assert [(row["id"], row["value"]) for row in by_id["secondary"]["selections"]] == [
        ("sort", "RECOMMENDED"), ("guestRating", "45"), ("star", "40"), ("star", "50"), ("lodging", "HOTEL")]
    assert by_name["primary"]["destination"] == {"regionName": "Paris, France"}
    assert net.calls[0]["headers"]["referer"] == "https://www.expedia.com/Hotel-Search?regionId=2008"
    assert net.calls[1]["headers"]["referer"] == "https://www.expedia.com/Hotel-Search?destination=Paris%2C+France"
    # what the resolver took for a place name is sent as one: digits of another script, a number too long for an id
    for name in ("\u0662\u0660\u0660\u0668", "1234567890123"):
        assert not refs.is_region_id(name)
        fetch.fetch_hotel_search(name, 0, "RECOMMENDED")
        assert json.loads(net.calls[-1]["body"])[0]["variables"]["criteria"]["primary"]["destination"] == {"regionName": name}
        assert "/Hotel-Search?destination=" in net.calls[-1]["headers"]["referer"]


def test_suggestions_need_no_cookie(net, box):
    net.say(_Resp(200, {"q": "bellagio", "sr": []}))
    assert fetch.fetch_suggestions("bellagio las/vegas", 40) == {"q": "bellagio", "sr": []}
    sent = net.calls[0]
    assert sent["method"] == "GET" and sent["url"] == (
        "https://www.expedia.com/api/v4/typeahead/bellagio%20las%2Fvegas?client=SearchForm&lob=HOTELS&locale=en_US"
        "&siteid=1&maxresults=25&format=json&regiontype=128")
    assert "cookie" not in sent["headers"] and sent["headers"]["referer"] == "https://www.expedia.com/"
    assert box.mints == []


def test_a_place_name_is_looked_up_without_a_cookie(net, box):
    net.say(_Resp(200, {"q": "las vegas", "sr": []}))
    assert fetch.fetch_regions("Las Vegas, NV") == {"q": "las vegas", "sr": []}
    sent = net.calls[0]
    assert sent["method"] == "GET" and sent["url"] == (
        "https://www.expedia.com/api/v4/typeahead/Las%20Vegas%2C%20NV?client=SearchForm&lob=HOTELS&locale=en_US"
        "&siteid=1&maxresults=10&format=json&regiontype=95")
    assert "cookie" not in sent["headers"] and box.mints == []


def test_too_many_operations_are_not_sent(net):
    with pytest.raises(fetch.ExpediaReviewsBadRequest, match="91 operations"):
        call(91)
    assert net.calls == []


# ---- which address a call rides --------------------------------------------------------

def session_of(net, index):
    return net.sessions.index(net.calls[index]["session"])


def test_calls_share_one_address_until_it_made_its_calls(net, monkeypatch):
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_SESSION_CALLS", 2)
    for _ in range(5):
        call()
    assert net.exits() == ["datacenter:isp"] * 5
    assert [session_of(net, index) for index in range(5)] == [0, 0, 1, 1, 2]
    assert net.sessions[0].closed and net.sessions[1].closed and not net.sessions[2].closed


def test_a_failed_try_rides_a_new_address(net):
    net.say(_Resp(503, "busy"), ConnectionError("reset"), answers(("x", 1)))
    assert call() == [{"data": {"x": 1}}]
    assert net.exits() == ["datacenter:isp"] * 3
    assert [session_of(net, index) for index in range(3)] == [0, 1, 2]
    assert net.sessions[0].closed and net.sessions[1].closed
    call()
    assert session_of(net, 3) == 2                 # the address that answered is kept


def test_retries_ride_the_fallback_exit_when_one_is_named(net, monkeypatch):
    monkeypatch.setattr(config, "EXPEDIA_REVIEWS_FALLBACK_EXIT", "us")
    net.say(_Resp(429, REFUSED), _Resp(502, "bad gateway"), answers(("x", 1)))
    assert call() == [{"data": {"x": 1}}]
    assert net.exits() == ["datacenter:isp", "us", "us"]
    call()
    assert net.exits()[-1] == "datacenter:isp"     # the next call starts on the first exit again


# ---- the cookie ------------------------------------------------------------------------

def test_one_mint_serves_every_call(net, box):
    for _ in range(4):
        call()
    assert box.mints == ["http://exit-1"] and len(box.proofs) == 1
    assert len({sent["headers"]["cookie"] for sent in net.calls}) == 1


def test_a_refusal_is_the_addresss_first(net, box):
    net.say(_Resp(429, REFUSED), _Resp(429, REFUSED), answers(("x", 1)))
    assert call() == [{"data": {"x": 1}}]
    assert [session_of(net, index) for index in range(3)] == [0, 1, 2]       # a new address each time
    assert len(box.mints) == 1                                               # and the same cookie
    assert fetch._cookie().refusals == 0                                     # a pass clears the count


def test_a_cookie_refused_on_three_addresses_in_a_row_is_retired(net, box):
    net.say(_Resp(429, REFUSED), _Resp(429, REFUSED), _Resp(429, REFUSED), answers(("x", 1)))
    assert call() == [{"data": {"x": 1}}]
    assert len(box.mints) == 2
    cookies = [sent["headers"]["cookie"][:14] for sent in net.calls]
    assert cookies == ["bm_s=cookie-1-"] * 3 + ["bm_s=cookie-2-"]


def test_refusals_count_across_calls(net, box):
    cookie = fetch._cookie()
    net.say(_Resp(429, REFUSED), _Resp(429, REFUSED), answers(("x", 1)), _Resp(429, REFUSED), answers(("x", 1)))
    call()
    assert cookie.refusals == 0 and len(box.mints) == 1
    call()
    assert len(box.mints) == 1 and fetch._cookie() is cookie


def test_the_bot_page_is_a_refusal(net, box):
    net.say(_Resp(200, BOT_PAGE, "text/html; charset=utf-8"), answers(("x", 1)))
    cookie = fetch._cookie()
    seen = []
    real = fetch._refused
    fetch._refused = lambda found: seen.append(found) or real(found)
    try:
        assert call() == [{"data": {"x": 1}}]
    finally:
        fetch._refused = real
    assert seen == [cookie] and session_of(net, 1) == 1


def test_a_refused_mint_moves_to_the_next_address(net, box):
    box.refuse_first = 2
    call()
    assert box.mints == ["http://exit-1", "http://exit-2", "http://exit-3"]
    assert net.calls[0]["headers"]["cookie"].startswith("bm_s=cookie-3-")


def test_a_session_akamai_did_not_validate_is_minted_again(net, box):
    box.short_first = 1                         # the 976-character cookie of a session that was not validated
    call()
    assert len(box.mints) == 2 and box.proofs and all(len(value) == 1112 for value in box.proofs)


def test_a_cookie_its_first_call_refuses_is_minted_again(net, box):
    box.unproven_first = 1
    call()
    assert len(box.mints) == 2 and len(box.proofs) == 2
    assert net.calls[0]["headers"]["cookie"].startswith("bm_s=cookie-2-")


def test_a_mint_that_never_passes_is_a_blocked_call(net, box):
    box.refuse_first = 99
    with pytest.raises(fetch.ExpediaReviewsBlocked, match="cookie mint failed: BoxRefused"):
        call()
    assert net.calls == []
    assert len(box.mints) == 3 * 4             # EXPEDIA_REVIEWS_MINT_TRIES addresses on each of the call's tries


def test_a_box_that_is_away_is_a_blocked_call(net, box):
    box.fail = BoxUnavailable("the browser box did not answer")
    with pytest.raises(fetch.ExpediaReviewsBlocked, match="BoxUnavailable"):
        call()
    assert net.calls == []


def test_the_cookie_is_read_from_tokens_or_the_cookie_list():
    assert fetch._cookie_of({"tokens": {"bm_s": "a"}}) == "a"
    assert fetch._cookie_of({"cookies": [{"name": "ak_bmsc", "value": "x"}, {"name": "bm_s", "value": "b"}]}) == "b"
    assert fetch._cookie_of({"tokens": {"ak_bmsc": "x"}}) is None
    assert fetch.is_validated(LONG) and not fetch.is_validated("s" * 976) and not fetch.is_validated(None)


def test_an_old_cookie_is_refreshed_in_the_background(net, box, monkeypatch):
    started = []

    class Thread:
        def __init__(self, target, args, name, daemon):
            started.append((target, args))

        def start(self):
            pass

    monkeypatch.setattr(fetch.threading, "Thread", Thread)
    cookie = fetch._cookie()
    assert started == []
    cookie.minted_at -= 10 * 3600 + 1
    assert fetch._cookie() is cookie and fetch._cookie() is cookie      # the old one serves meanwhile
    assert len(started) == 1 and started[0][1] == (cookie,)             # one re-mint, whatever the calls
    started[0][0](cookie)
    assert len(box.mints) == 2 and fetch._cookie() is not cookie


class _ProofSession:
    def __init__(self, answer, log):
        self.answer, self.log = answer, log

    def post(self, url, headers=None, data=None, timeout=None):
        self.log.append((url, headers, data))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def close(self):
        pass


@pytest.mark.parametrize("replies, expected, calls", [
    ([_Resp(200, [{"data": {"productHeadline": {"primary": "x"}}}])], True, 1),
    ([_Resp(429, REFUSED), _Resp(200, [{"data": {"productHeadline": {}}}])], True, 2),      # an address may refuse a good cookie
    ([_Resp(429, REFUSED), _Resp(429, REFUSED), _Resp(200, [{"data": {"productHeadline": {}}}])], True, 3),
    ([_Resp(429, REFUSED), _Resp(429, REFUSED), _Resp(429, REFUSED)], False, 3),
    ([ConnectionError("reset"), _Resp(429, REFUSED), _Resp(429, REFUSED)], True, 3),        # no word from the site: the first real call decides
    ([ConnectionError("reset")] * 3, True, 3),
])
def test_a_minted_cookie_is_proven_with_one_small_call(monkeypatch, replies, expected, calls):
    monkeypatch.undo()                           # the real _proves
    log, queue, exits = [], list(replies), []

    def session(name, impersonate=None):
        exits.append(name)
        return _ProofSession(queue.pop(0), log)
    monkeypatch.setattr(fetch.egress, "exit_session", session)
    assert fetch._proves(LONG) is expected
    assert len(log) == calls and set(exits) == {config.EXPEDIA_REVIEWS_EXIT}       # a new address per try
    url, headers, body = log[0]
    assert url == "https://www.expedia.com/graphql" and headers["cookie"] == "bm_s=" + LONG
    assert json.loads(body)[0]["operationName"] == "ProductHeadline"


# ---- the error taxonomy ----------------------------------------------------------------

def test_a_request_too_large_is_final(net):
    net.say(_Resp(413, "<html>Request Entity Too Large</html>", "text/html"))
    with pytest.raises(fetch.ExpediaReviewsBadRequest, match="too large"):
        call()
    assert len(net.calls) == 1


@pytest.mark.parametrize("reply, message", [
    (_Resp(200, "<html>maintenance</html>", "text/html"), "non-JSON answer"),
    (_Resp(502, "bad gateway"), "HTTP 502"),
    (_Resp(200, [{"data": {}}, {"data": {}}]), "not the answers asked for"),
    (_Resp(400, {"errors": [{"message": "Variable 'context' has an invalid value"}]}), "Variable 'context'"),
    (TimeoutError("timed out"), "request failed on test: TimeoutError"),
])
def test_what_is_tried_again_and_then_surfaces(net, reply, message):
    net.say(reply)
    with pytest.raises(fetch.ExpediaReviewsUpstreamError, match=message):
        call()
    assert len(net.calls) == 4 and len(net.sessions) == 4


def test_a_refusal_everywhere_is_a_blocked_call(net, box):
    net.say(_Resp(429, REFUSED))
    with pytest.raises(fetch.ExpediaReviewsBlocked, match="HTTP 429"):
        call()
    assert len(net.calls) == 4 and len(box.mints) == 2      # three refusals retired the first cookie


def test_one_answer_is_a_list_of_one(net):
    net.say(_Resp(200, {"data": {"x": 1}}))
    assert call() == [{"data": {"x": 1}}]


def test_reading_a_field():
    assert fetch.field({"data": {"propertyInfo": {"id": "1"}}}, "propertyInfo", "hotel 1") == {"id": "1"}
    assert fetch.is_bad_id(BAD_ID)
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="hotel 0 not found"):
        fetch.field(BAD_ID, "propertyInfo", "hotel 0")
    with pytest.raises(fetch.ExpediaReviewsNotFound):
        fetch.field(BAD_ID, "propertyInfo", "hotel 0", optional=True)
    assert fetch.field({"data": {"propertyInfo": None}}, "propertyInfo", "hotel 1", optional=True) is None
    with pytest.raises(fetch.ExpediaReviewsUpstreamError, match="came back empty"):
        fetch.field({"data": None}, "propertyInfo", "hotel 1")
    with pytest.raises(fetch.ExpediaReviewsUpstreamError, match="Internal server error"):
        fetch.field({"errors": [{"message": "Internal server error"}]}, "propertyInfo", "hotel 1")
    unknown_activity = {"errors": [{"message": "Exception while fetching data (/productHeadline) : getProductEntitiesById"}]}
    with pytest.raises(fetch.ExpediaReviewsNotFound):
        fetch.field(unknown_activity, "productHeadline", "activity 9", optional=True)


def test_a_post_answered_empty_is_asked_once_more(net):
    net.say(_Resp(200, [{"data": {"propertySearch": None}}]), answers(("propertySearch", {"summary": {}})))
    assert fetch.fetch_hotel_search("2008", 0, "RECOMMENDED") == {"summary": {}}
    assert len(net.calls) == 2
    net.calls.clear()
    net.say(_Resp(200, [{"data": {"propertySearch": None}}]))
    with pytest.raises(fetch.ExpediaReviewsUpstreamError, match="came back empty"):
        fetch.fetch_hotel_search("2008", 0, "RECOMMENDED")
    assert len(net.calls) == 2


def test_one_of_the_two_review_lists_is_enough(net):
    net.say(_Resp(200, [{"data": {"propertyInfo": None}}, {"data": {"productReviewDetails": {"reviews": {}}}}]))
    assert fetch.fetch_hotel_reviews("41245", 0, "NEWEST_TO_OLDEST", "urn:sort") == (None, {"reviews": {}})
    assert len(net.calls) == 1
    net.say(_Resp(200, [{"data": None}, {"data": None}]))
    with pytest.raises(fetch.ExpediaReviewsUpstreamError):
        fetch.fetch_hotel_reviews("41245", 0, "NEWEST_TO_OLDEST", "urn:sort")


def test_an_id_the_site_cannot_read_is_not_found(net):
    net.say(_Resp(200, [BAD_ID, {"data": {"productReviewDetails": None}}]))
    with pytest.raises(fetch.ExpediaReviewsNotFound):
        fetch.fetch_hotel_reviews("0", 0, "NEWEST_TO_OLDEST", "urn:sort")
    assert len(net.calls) == 1


def test_suggestions_that_are_not_the_answer(net):
    net.say(_Resp(404, "{}"))
    with pytest.raises(fetch.ExpediaReviewsUpstreamError, match="HTTP 404"):
        fetch.fetch_suggestions("x", 5)
    net.say(_Resp(200, "[]"))
    with pytest.raises(fetch.ExpediaReviewsUpstreamError, match="unexpected answer"):
        fetch.fetch_suggestions("x", 5)


def test_the_operation_builders_carry_a_visitor_of_their_own():
    one, two = queries.context(), queries.context()
    assert one["identity"]["duaid"] != two["identity"]["duaid"] and one["siteId"] == 1 and one["locale"] == "en_US"
    assert refs.SITE == "https://www.expedia.com"


def test_the_hosted_cookie_is_minted_on_the_windows_box_through_korean_exits():
    """The hosted mint (2026-12-04): Chrome on the Ubuntu box was shown the refusal page on every exit,
    Korean ones included, and the Windows box passed through Korean datacenter exits. The registry row
    names the box (what a recipe class declares is only the default behind it) and
    config.EXPEDIA_REVIEWS_MINT_EXIT the exit."""
    from recipes.registry import box_for
    assert box_for(fetch.BOX_SITE) == "windows" and config.EXPEDIA_REVIEWS_MINT_EXIT == "datacenter:kr"
