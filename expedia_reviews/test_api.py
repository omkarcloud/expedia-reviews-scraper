"""Offline tests for the /expedia-reviews/* endpoint functions: which of the
site's two review calls serves a page, how the two are merged, what the
pagination block says, and what an unknown hotel, activity or place answers.
Fake transport (the fixtures), in-memory cache.

    python -m pytest expedia_reviews/test_api.py -q
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from expedia_reviews import api, fetch, refs  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
URN = "urn:expe:taxo:review_category_values:"


def loaded(name):
    with open(os.path.join(FX, name), encoding="utf-8") as handle:
        return json.load(handle)


def part(name, index, field):
    return (loaded(name)[index].get("data") or {}).get(field)


class Site:
    """A fake Expedia: each surface answers the fixture named for it and
    records the call the endpoint made."""

    def __init__(self, monkeypatch):
        self.calls = []
        self.reviews = "hotel_reviews_41245.json"
        self.filtered = "hotel_reviews_41245_filtered.json"
        self.details = "hotel_details_41245.json"
        self.activity = "activity_details_533318.json"
        self.activity_list = "activity_reviews_533318.json"
        self.search = "search_las_vegas.json"
        self.suggestions = "suggestions_bellagio.json"
        self.regions = "regions_las_vegas.json"
        self.regions_fail = None               # an exception the place-name lookup raises
        self.drop = None                       # "info" / "dialog": that operation came back empty
        monkeypatch.setattr(api, "cached_call", lambda namespace, data, fn, ttl: fn(**data))
        for name in ("fetch_hotel_reviews", "fetch_hotel_reviews_filtered", "fetch_hotel_details",
                     "fetch_activity_details", "fetch_activity_reviews", "fetch_hotel_search", "fetch_suggestions",
                     "fetch_regions"):
            monkeypatch.setattr(api, name, getattr(self, name))

    def fetch_hotel_reviews(self, hotel_id, page_index, page_sort, dialog_sort, search=None):
        self.calls.append(("reviews", hotel_id, page_index, page_sort, dialog_sort, search))
        found = loaded(self.reviews)
        info = part(self.reviews, 0, "propertyInfo")
        dialog = part(self.reviews, 1, "productReviewDetails") if len(found) > 1 else None
        return (None if self.drop == "info" else info), (None if self.drop == "dialog" else dialog)

    def fetch_hotel_reviews_filtered(self, hotel_id, page_index, sort, traveler_type=None, ratings=(), with_photos=False):
        self.calls.append(("filtered", hotel_id, page_index, sort, traveler_type, list(ratings), with_photos))
        info = part(self.filtered, 1, "propertyInfo")
        return part(self.filtered, 0, "productReviewDetails"), (None if self.drop == "info" else info)

    def fetch_hotel_details(self, hotel_ids):
        self.calls.append(("details", list(hotel_ids)))
        found = loaded(self.details)
        return [tuple(found[index:index + 3]) for index in range(0, len(found), 3)]

    def fetch_activity_details(self, activity_id):
        self.calls.append(("activity", activity_id))
        return tuple(loaded(self.activity))

    def fetch_activity_reviews(self, activity_id, page_index, sort, traveler_type=None, ratings=()):
        self.calls.append(("activity_reviews", activity_id, page_index, sort, traveler_type, list(ratings)))
        found = loaded(self.activity_list)
        dialog = fetch.field(found[0], "productReviewDetails", f"activity {activity_id}")
        return dialog, fetch.field(found[1], "productHeadline", f"activity {activity_id}", optional=True)

    def fetch_hotel_search(self, location, start, sort, guest_rating=None, stars=(), property_types=()):
        self.calls.append(("search", location, start, sort, guest_rating, list(stars), list(property_types)))
        return part(self.search, 0, "propertySearch")

    def fetch_suggestions(self, query, limit):
        self.calls.append(("suggestions", query, limit))
        return loaded(self.suggestions)

    def fetch_regions(self, query):
        self.calls.append(("regions", query))
        if self.regions_fail:
            raise self.regions_fail
        return loaded(self.regions)


@pytest.fixture
def site(monkeypatch):
    return Site(monkeypatch)


def reviews(**params):
    data = {"hotel": "41245", "page": 1, "sort": "recent", "search": None, "traveler_type": None, "rating": None,
            "with_photos": None}
    return api.hotel_reviews(**dict(data, **params))


def activity_reviews(**params):
    data = {"activity": "533318", "page": 1, "sort": "recent", "traveler_type": None, "rating": None}
    return api.activity_reviews(**dict(data, **params))


def search(**params):
    data = {"location": "2008", "page": 1, "sort": "recommended", "min_guest_rating": None, "stars": None,
            "property_type": None}
    return api.hotel_search(**dict(data, **params))


# ---- hotels/suggestions ----------------------------------------------------------------

def test_suggestions(site):
    answer = api.hotel_suggestions(query="bellagio", limit=3)
    assert list(answer) == ["query", "hotels"] and answer["query"] == "bellagio"
    assert [hotel["id"] for hotel in answer["hotels"]][:1] == ["140596"] and len(answer["hotels"]) == 3
    assert site.calls == [("suggestions", "bellagio", 3)]
    site.suggestions = "suggestions_none.json"
    assert api.hotel_suggestions(query="zzqqxx", limit=10) == {"query": "zzqqxx", "hotels": []}


# ---- hotels/search ---------------------------------------------------------------------

def test_a_search_page(site):
    answer = search(page=2, sort="guest_rating", min_guest_rating="45", stars=["40", "50"], property_type=["HOTEL"])
    assert site.calls == [("search", "2008", 50, "REVIEW", "45", ["40", "50"], ["HOTEL"])]
    assert list(answer) == ["location", "hotels", "is_truncated", "pagination"]
    assert answer["location"] == {"id": "2008", "name": "Las Vegas, Nevada, United States of America"}
    assert len(answer["hotels"]) == 50 and answer["is_truncated"] is False
    assert answer["pagination"] == {"page": 2, "items_per_page": 50, "total_pages": 10, "total_count": 476}


def test_the_sites_last_page_settles_the_total(site):
    site.search = "search_las_vegas_filtered.json"
    answer = search(min_guest_rating="45")
    assert len(answer["hotels"]) == 22                    # the site's own count says 21
    assert answer["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 1, "total_count": 22}


def test_a_count_short_of_the_list_is_no_total(site):
    site.search = "search_las_vegas_villa.json"           # 7 counted, 50 listed, and a second page of 50 behind them
    answer = search(property_type=["VILLA"])
    assert len(answer["hotels"]) == 50 and answer["hotels"][0]["rental"]["type"] == "Entire home"
    assert answer["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": None, "total_count": None,
                                    "has_next": True}
    assert answer["is_truncated"] is False


def test_a_filter_nothing_matches_is_an_empty_list(site):
    site.search = "search_las_vegas_no_match.json"        # the whole destination's count over an empty list
    answer = search(property_type=["CHALET"])
    assert answer["hotels"] == [] and answer["location"]["id"] == "2008"
    assert answer["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 0, "total_count": 0}


def test_a_search_past_the_end_is_an_empty_page(site):
    site.search = "search_las_vegas_past_end.json"
    answer = search(page=10)
    assert answer["hotels"] == [] and answer["location"]["id"] == "2008"
    assert answer["pagination"] == {"page": 10, "items_per_page": 50, "total_pages": 10, "total_count": 476}


def test_the_search_pagination_block():
    block = api._search_pagination
    assert block(1, 476, 50, True) == {"page": 1, "items_per_page": 50, "total_pages": 10, "total_count": 476}
    assert block(10, 476, 26, None)["total_count"] == 476
    assert block(10, 900, 50, True) == {"page": 10, "items_per_page": 50, "total_pages": 10, "total_count": 900}
    assert block(10, 7, 50, None)["has_next"] is False                    # the site serves ten pages
    assert block(2, 7, 50, None) == {"page": 2, "items_per_page": 50, "total_pages": None, "total_count": None, "has_next": True}
    assert block(3, 7, 12, None)["total_count"] == 112
    assert block(1, 3, 13, None)["total_count"] == 13
    assert block(1, 0, 0, None)["total_count"] == 0


@pytest.mark.parametrize("fixture, location", [("search_unknown_place.json", "zzqqxxyyww"),
                                               ("search_unknown_region.json", "999999999999")])
def test_an_unknown_place_is_not_found(site, fixture, location):
    site.search = fixture
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="no destination found for"):
        search(location=location)


# ---- hotels/details, hotels/bulk -------------------------------------------------------

def test_hotel_details(site):
    hotel = api.hotel_details(hotel="41245")
    assert site.calls == [("details", ["41245"])]
    assert hotel["id"] == "41245" and hotel["name"].startswith("Caesars Palace")
    assert hotel["reviews"]["total_count"] > 17000 and hotel["ai_summary"]


def test_an_unknown_hotel_is_not_found(monkeypatch, site):
    found = loaded("hotel_details_bulk.json")[3:6]         # the unknown id of the bulk capture: an empty name
    monkeypatch.setattr(api, "fetch_hotel_details", lambda hotel_ids: [tuple(found)])
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="hotel 999999999 not found"):
        api.hotel_details(hotel="999999999")


def test_an_id_the_site_cannot_read_is_not_found(monkeypatch, site):
    bad = {"errors": [{"message": "Invalid parameter [parameterName=propertyId, parameterValue=0]"}], "data": None}
    monkeypatch.setattr(api, "fetch_hotel_details", lambda hotel_ids: [(bad, {"data": None}, {"data": None})])
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="hotel 0 not found"):
        api.hotel_details(hotel="0")


def test_several_hotels_in_one_call(site):
    site.details = "hotel_details_bulk.json"
    answer = api.hotels_bulk(hotels=["137301848", "999999999", "108504866"])
    assert site.calls == [("details", ["137301848", "999999999", "108504866"])]
    assert [hotel["id"] for hotel in answer["hotels"]] == ["137301848", "108504866"]
    assert answer["not_found"] == ["999999999"]
    assert answer["hotels"][1]["reviews"]["total_count"] == 0


# ---- hotels/reviews --------------------------------------------------------------------

def test_a_plain_page_is_the_hotel_pages_list_completed_from_the_dialog(site):
    answer = reviews(page=1, sort="recent")
    assert site.calls == [("reviews", "41245", 0, refs.HOTEL_PAGE_SORTS["recent"], refs.DIALOG_SORTS["recent"], None)]
    assert list(answer) == ["hotel", "summary", "reviews", "is_truncated", "pagination"]
    assert answer["hotel"] == {"id": "41245", "name": "Caesars Palace Hotel & Casino - A Caesars Rewards Destination",
                               "link": "https://www.expedia.com/h41245.Hotel-Information"}
    assert len(answer["reviews"]) == 50
    assert answer["reviews"][0]["language"] == "en-US" and answer["reviews"][0]["helpful_votes"] == 0
    assert sum(1 for review in answer["reviews"] if review["traveler_types"]) == 14
    total = answer["summary"]["total_count"]
    assert answer["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 200, "total_count": total}
    assert answer["is_truncated"] is True            # 17,000 reviews, the site serves 10,000 of one sort


def test_every_sort_has_a_token_on_both_lists(site):
    for sort in refs.SORTS:
        reviews(sort=sort)
        assert site.calls[-1][3:5] == (refs.HOTEL_PAGE_SORTS[sort], refs.DIALOG_SORTS[sort])


def test_a_searched_page_counts_its_matches_and_keeps_the_hotels_summary(site):
    site.reviews = "hotel_reviews_41245_search.json"
    answer = reviews(search="pool")
    assert site.calls[0][-1] == "pool"
    assert answer["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 8, "total_count": 393}
    assert answer["summary"]["total_count"] > 17000 and answer["is_truncated"] is False
    assert answer["summary"]["total_count"] == sum(row["count"] for row in answer["summary"]["rating_distribution"])


def test_a_search_nothing_matches_keeps_the_hotels_score(monkeypatch, site):
    info = part("hotel_reviews_41245_search.json", 0, "propertyInfo")
    info["reviewInfo"]["summary"]["totalCount"] = {"raw": 0.0, "formatted": "0"}       # the count of matches
    info["reviewInfo"]["reviews"] = []
    monkeypatch.setattr(api, "fetch_hotel_reviews", lambda *args, **kwargs: (info, None))
    answer = reviews(search="zzqqxx")
    assert answer["reviews"] == [] and answer["pagination"]["total_count"] == 0
    assert answer["summary"]["rating"] == 8.2 and answer["summary"]["rating_label"] == "Very Good"
    assert answer["summary"]["total_count"] > 17000


def test_a_page_past_the_end_is_empty(site):
    site.reviews = "hotel_reviews_137301848_past_end.json"
    answer = reviews(hotel="137301848", page=3)
    assert answer["reviews"] == [] and answer["hotel"]["name"]
    assert answer["pagination"] == {"page": 3, "items_per_page": 50, "total_pages": 1, "total_count": 3}


def test_a_hotel_nobody_reviewed(site):
    site.reviews = "hotel_reviews_108504866_no_reviews.json"
    answer = reviews(hotel="108504866")
    assert answer["reviews"] == [] and answer["hotel"]["name"] == "Apartment in Lazise With Parking Space"
    assert answer["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 0, "total_count": 0}
    assert answer["summary"]["rating"] is None and answer["is_truncated"] is False


def test_reviews_of_an_unknown_hotel_are_not_found(site):
    site.reviews = "hotel_reviews_unknown.json"
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="hotel 999999999 not found"):
        reviews(hotel="999999999")


def test_a_nameless_record_is_not_found_whatever_rows_it_carries(monkeypatch, site):
    site.reviews = "hotel_reviews_999999999_nameless.json"         # no name, 932 test reviews in both lists
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="hotel 999999999 not found"):
        reviews(hotel="999999999")
    answers = loaded("hotel_reviews_999999999_nameless.json")
    info, dialog = answers[0]["data"]["propertyInfo"], answers[1]["data"]["productReviewDetails"]
    monkeypatch.setattr(api, "fetch_hotel_reviews_filtered", lambda *args, **kwargs: (dialog, info))
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="hotel 999999999 not found"):
        reviews(hotel="999999999", with_photos=True)


def test_the_dialog_serves_when_the_pages_list_did_not_answer(site):
    site.drop = "info"
    answer = reviews()
    assert len(answer["reviews"]) == 50 and answer["hotel"]["name"] is None
    assert answer["reviews"][0]["language"] is None             # the dialog names no language
    assert answer["summary"]["rating"] == 8.2 and answer["summary"]["rating_distribution"] == []
    assert answer["pagination"]["total_count"] > 17000


def test_the_dialog_alone_without_rows_is_asked_again(site):
    site.drop = "info"
    site.reviews = "hotel_reviews_unknown.json"         # an unknown id answers the dialog like a hotel nobody reviewed
    with pytest.raises(fetch.ExpediaReviewsUpstreamError, match="came back empty"):
        reviews(hotel="999999999")                      # no rows and no word on the hotel: not an empty page, not a 404


def test_the_pages_list_serves_alone(site):
    site.drop = "dialog"
    answer = reviews()
    assert len(answer["reviews"]) == 50 and answer["hotel"]["name"].startswith("Caesars Palace")
    assert answer["reviews"][0]["language"] == "en-US"


def test_a_filtered_page_is_the_dialogs(site):
    answer = reviews(sort="lowest", traveler_type="couples", rating=[URN + "disappointing", URN + "terrible"], with_photos=True)
    assert site.calls == [("filtered", "41245", 0, refs.DIALOG_SORTS["lowest"], refs.HOTEL_TRAVELER_TYPES["couples"],
                           [URN + "disappointing", URN + "terrible"], True)]
    assert answer["hotel"]["name"].startswith("Caesars Palace")
    assert len(answer["reviews"]) == 17 and {review["rating"] for review in answer["reviews"]} <= {2, 4}
    assert answer["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 1, "total_count": 17}
    assert answer["summary"]["total_count"] > 17000 and len(answer["summary"]["rating_distribution"]) == 5
    assert answer["is_truncated"] is False


@pytest.mark.parametrize("params", [{"traveler_type": "solo"}, {"rating": [URN + "ok"]}, {"with_photos": True}])
def test_any_filter_takes_the_dialog(site, params):
    reviews(**params)
    assert site.calls[0][0] == "filtered"


def test_a_filtered_page_past_the_end(site):
    site.filtered = "hotel_reviews_41245_filtered_past_end.json"
    answer = reviews(page=4, with_photos=True)
    assert answer["reviews"] == [] and answer["pagination"]["total_count"] == 17


def test_filtered_reviews_of_an_unknown_hotel_are_not_found(site):
    site.filtered = "hotel_reviews_unknown_filtered.json"
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="hotel 999999999 not found"):
        reviews(hotel="999999999", with_photos=True)


def test_a_filtered_page_without_the_hotels_own_answer(site):
    site.drop = "info"
    answer = reviews(with_photos=True)                  # rows came: they are returned, the summary is the dialog's
    assert len(answer["reviews"]) == 17 and answer["hotel"]["name"] is None
    site.filtered = "hotel_reviews_unknown_filtered.json"
    with pytest.raises(fetch.ExpediaReviewsUpstreamError, match="came back empty"):
        reviews(hotel="999999999", with_photos=True)    # no rows and no word on the hotel: asked again, not a 404


def test_the_pagination_block():
    assert api._review_pagination(1, 0) == {"page": 1, "items_per_page": 50, "total_pages": 0, "total_count": 0}
    assert api._review_pagination(2, 51)["total_pages"] == 2
    assert api._review_pagination(1, 47788)["total_pages"] == 200
    assert api._review_pagination(3, None, True) == {"page": 3, "items_per_page": 50, "total_pages": None,
                                                    "total_count": None, "has_next": True}
    assert api._review_pagination(200, None, True)["has_next"] is False
    assert api._review_pagination(1, None, None)["has_next"] is False


# ---- activities ------------------------------------------------------------------------

def test_activity_details(site):
    activity = api.activity_details(activity="533318")
    assert site.calls == [("activity", "533318")]
    assert activity["name"] == "Fly LINQ Zipline" and activity["reviews"]["total_count"] == 577


def test_an_unknown_activity_is_not_found(site):
    site.activity = "activity_details_unknown.json"
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="activity 987654321 not found"):
        api.activity_details(activity="987654321")
    site.activity_list = "activity_reviews_unknown.json"
    with pytest.raises(fetch.ExpediaReviewsNotFound, match="activity 987654321 not found"):
        activity_reviews(activity="987654321")


def test_activity_reviews(site):
    answer = activity_reviews(page=1, sort="highest")
    assert site.calls == [("activity_reviews", "533318", 0, refs.DIALOG_SORTS["highest"], None, [])]
    assert list(answer) == ["activity", "summary", "reviews", "pagination"]
    assert answer["activity"] == {"id": "533318", "name": "Fly LINQ Zipline",
                                  "link": "https://www.expedia.com/things-to-do/activity.a533318.activity-details"}
    assert len(answer["reviews"]) == 50 and answer["summary"]["total_count"] == 577
    assert answer["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 12, "total_count": 577}


def test_filtered_activity_reviews_say_whether_more_follow(site):
    site.activity_list = "activity_reviews_533318_terrible.json"
    answer = activity_reviews(traveler_type="couples", rating=[URN + "terrible"])
    assert site.calls[0][4:] == (refs.ACTIVITY_TRAVELER_TYPES["couples"], [URN + "terrible"])
    assert answer["reviews"] and {review["rating"] for review in answer["reviews"]} == {2}
    pagination = answer["pagination"]
    assert pagination["total_count"] is None and pagination["total_pages"] is None
    assert isinstance(pagination["has_next"], bool)
    assert answer["summary"]["total_count"] == 577          # the activity's own count, whatever the filter


def test_activity_reviews_past_the_end(site):
    site.activity_list = "activity_reviews_533318_past_end.json"
    answer = activity_reviews(page=40)
    assert answer["reviews"] == [] and answer["activity"]["name"] == "Fly LINQ Zipline"
    assert answer["pagination"]["total_count"] == 577


def test_a_place_name_is_searched_as_the_place_a_person_means(site):
    def searched(location):
        site.calls.clear()
        api.hotel_search(location=location, page=1, sort=None, min_guest_rating=None, stars=None, property_type=None)
        return [call[1] for call in site.calls if call[0] == "search"][0], [call for call in site.calls if call[0] == "regions"]

    assert searched("Las Vegas") == ("2008", [("regions", "Las Vegas")])     # the city, where the search took the airport
    assert searched("2008") == ("2008", [])                                   # a region id needs no lookup
    assert searched("Vegas")[0] == "Vegas"                                     # no place is named so: the search reads it
    site.regions_fail = fetch.ExpediaReviewsBlocked("refused")
    assert searched("Las Vegas")[0] == "Las Vegas"                             # no lookup: the search still runs
    site.regions_fail = fetch.ExpediaReviewsUpstreamError("HTTP 500")
    assert searched("Las Vegas")[0] == "Las Vegas"


def test_every_endpoint_caches_under_its_own_name(monkeypatch):
    seen = []
    monkeypatch.setattr(api, "cached_call", lambda namespace, data, fn, ttl: seen.append((namespace, ttl)) or {})
    api.hotel_suggestions(query="x", limit=1), api.hotel_search(location="x"), api.hotel_details(hotel="1")
    api.hotels_bulk(hotels=["1"]), api.hotel_reviews(hotel="1"), api.activity_details(activity="1")
    api.activity_reviews(activity="1")
    names = [name for name, ttl in seen]
    assert len(set(names)) == 7 and all(name.startswith("expedia_reviews.") for name in names)
    assert all(ttl.total_seconds() > 0 for name, ttl in seen)
