"""Offline tests for the /expedia-reviews/* request schemas: the accepted
forms, the rejected forms and the message a caller reads.

    python -m pytest expedia_reviews/test_schemas.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from expedia_reviews import refs, schemas  # noqa: E402
from schema_fields import load_query  # noqa: E402

HOTEL_LINK = "https://www.expedia.com/Las-Vegas-Hotels-Caesars-Palace-Resort-Casino.h41245.Hotel-Information"
ACTIVITY_LINK = "https://www.expedia.com/things-to-do/fly-linq-zipline.a533318.activity-details"
URN = "urn:expe:taxo:review_category_values:"


def ok(schema, query):
    data, error = load_query(schema, query)
    assert error is None, error
    return data


def bad(schema, query, field):
    data, error = load_query(schema, query)
    assert data is None and field in error["errors"], error
    return error["errors"][field][0]


# ---- one param per input, id or link ---------------------------------------------------

@pytest.mark.parametrize("schema", [schemas.HotelSchema, schemas.HotelReviewsSchema])
def test_a_hotel_as_id_or_link(schema):
    assert ok(schema, {"hotel": "41245"})["hotel"] == "41245"
    assert ok(schema, {"hotel": HOTEL_LINK})["hotel"] == "41245"
    assert ok(schema, {"hotel": HOTEL_LINK + "?chkin=2027-01-12&chkout=2027-01-14"})["hotel"] == "41245"
    assert bad(schema, {}, "hotel") == "Missing data for required field."
    assert bad(schema, {"hotel": "caesars palace"}, "hotel") == (
        "Must be an Expedia hotel id (41245) or a hotel link (https://www.expedia.com/<name>.h41245.Hotel-Information).")
    assert bad(schema, {"hotel": ACTIVITY_LINK}, "hotel") == (
        "Must be an Expedia hotel link (https://www.expedia.com/<name>.h41245.Hotel-Information).")


@pytest.mark.parametrize("schema", [schemas.ActivitySchema, schemas.ActivityReviewsSchema])
def test_an_activity_as_id_or_link(schema):
    assert ok(schema, {"activity": "533318"})["activity"] == "533318"
    assert ok(schema, {"activity": ACTIVITY_LINK})["activity"] == "533318"
    assert bad(schema, {}, "activity") == "Missing data for required field."
    assert bad(schema, {"activity": "zipline"}, "activity") == (
        "Must be an Expedia activity id (533318) or an activity link "
        "(https://www.expedia.com/things-to-do/<name>.a533318.activity-details).")
    assert "activity id" in bad(schema, {"activity": HOTEL_LINK}, "activity")


def test_only_the_named_params_are_taken():
    assert bad(schemas.HotelSchema, {"hotel": "41245", "url": HOTEL_LINK}, "url") == "Unknown field."
    assert bad(schemas.ActivityReviewsSchema, {"activity": "533318", "with_photos": "true"}, "with_photos") == "Unknown field."


# ---- hotels/suggestions ----------------------------------------------------------------

def test_suggestions():
    assert ok(schemas.HotelSuggestionsSchema, {"query": " bellagio "}) == {"query": "bellagio", "limit": 10}
    assert ok(schemas.HotelSuggestionsSchema, {"query": "bellagio", "limit": "25"})["limit"] == 25
    assert bad(schemas.HotelSuggestionsSchema, {}, "query") == "Missing data for required field."
    assert bad(schemas.HotelSuggestionsSchema, {"query": "bellagio", "limit": "26"}, "limit") == (
        "Must be greater than or equal to 1 and less than or equal to 25.")
    bad(schemas.HotelSuggestionsSchema, {"query": "bellagio", "limit": "0"}, "limit")
    bad(schemas.HotelSuggestionsSchema, {"query": "x" * 101}, "query")


# ---- hotels/search ---------------------------------------------------------------------

def test_a_search_by_name_id_or_link():
    assert ok(schemas.HotelSearchSchema, {"location": "Paris, France"}) == {
        "location": "Paris, France", "page": 1, "sort": "recommended", "min_guest_rating": None, "stars": None,
        "property_type": None}
    assert ok(schemas.HotelSearchSchema, {"location": "2008"})["location"] == "2008"
    link = "https://www.expedia.com/Hotel-Search?destination=Las+Vegas&regionId=2008"
    assert ok(schemas.HotelSearchSchema, {"location": link})["location"] == "2008"
    assert bad(schemas.HotelSearchSchema, {}, "location") == "Missing data for required field."
    assert bad(schemas.HotelSearchSchema, {"location": "https://www.booking.com/city/fr/paris.html"}, "location") == (
        "Must be an expedia.com link.")


def test_the_search_options_become_the_sites_tokens():
    data = ok(schemas.HotelSearchSchema, {"location": "2008", "page": "10", "sort": "stars", "min_guest_rating": "9",
                                          "stars": "4, 5", "property_type": "hotel,resort"})
    assert data == {"location": "2008", "page": 10, "sort": "stars", "min_guest_rating": "45", "stars": ["40", "50"],
                    "property_type": ["HOTEL", "HOTEL_RESORT"]}
    for name in refs.PROPERTY_TYPES:
        assert ok(schemas.HotelSearchSchema, {"location": "2008", "property_type": name})["property_type"] == [
            refs.PROPERTY_TYPES[name]]


def test_what_a_search_refuses():
    assert bad(schemas.HotelSearchSchema, {"location": "2008", "page": "11"}, "page") == (
        "Must be greater than or equal to 1 and less than or equal to 10.")
    assert bad(schemas.HotelSearchSchema, {"location": "2008", "sort": "cheapest"}, "sort") == (
        "Must be one of: recommended, guest_rating, stars, price_low, price_high.")
    assert bad(schemas.HotelSearchSchema, {"location": "2008", "min_guest_rating": "6"}, "min_guest_rating") == (
        "Must be one of: 7, 8, 9.")
    assert bad(schemas.HotelSearchSchema, {"location": "2008", "stars": "4,6"}, "stars") == "'6' is not one of: 1, 2, 3, 4, 5."
    assert bad(schemas.HotelSearchSchema, {"location": "2008", "property_type": "tent"}, "property_type").startswith(
        "'tent' is not one of: hotel, ")


# ---- hotels/bulk -----------------------------------------------------------------------

def test_a_list_of_hotels():
    assert ok(schemas.HotelsBulkSchema, {"hotels": f"41245, {HOTEL_LINK},140596"}) == {"hotels": ["41245", "140596"]}
    assert bad(schemas.HotelsBulkSchema, {}, "hotels") == "Missing data for required field."
    assert bad(schemas.HotelsBulkSchema, {"hotels": ",".join(str(n) for n in range(1, 22))}, "hotels") == (
        "At most 20 hotels per call.")
    assert "hotel id" in bad(schemas.HotelsBulkSchema, {"hotels": "41245,caesars"}, "hotels")


# ---- hotels/reviews --------------------------------------------------------------------

def test_hotel_reviews_defaults():
    assert ok(schemas.HotelReviewsSchema, {"hotel": "41245"}) == {
        "hotel": "41245", "page": 1, "sort": "recent", "search": None, "traveler_type": None, "rating": None,
        "with_photos": None}


def test_hotel_reviews_options():
    data = ok(schemas.HotelReviewsSchema, {"hotel": "41245", "page": "200", "sort": "lowest", "traveler_type": "couples",
                                           "rating": "poor, terrible", "with_photos": "true"})
    assert data == {"hotel": "41245", "page": 200, "sort": "lowest", "search": None, "traveler_type": "couples",
                    "rating": [URN + "disappointing", URN + "terrible"], "with_photos": True}
    assert ok(schemas.HotelReviewsSchema, {"hotel": "41245", "search": " pool "})["search"] == "pool"
    assert ok(schemas.HotelReviewsSchema, {"hotel": "41245", "search": "pool", "sort": "highest"})["sort"] == "highest"
    assert not ok(schemas.HotelReviewsSchema, {"hotel": "41245", "with_photos": "false"})["with_photos"]
    for name in refs.HOTEL_TRAVELER_TYPES:
        assert ok(schemas.HotelReviewsSchema, {"hotel": "41245", "traveler_type": name})["traveler_type"] == name


def test_what_hotel_reviews_refuse():
    assert bad(schemas.HotelReviewsSchema, {"hotel": "41245", "page": "201"}, "page") == (
        "Must be greater than or equal to 1 and less than or equal to 200.")
    assert bad(schemas.HotelReviewsSchema, {"hotel": "41245", "page": "0"}, "page")
    assert bad(schemas.HotelReviewsSchema, {"hotel": "41245", "sort": "newest"}, "sort") == (
        "Must be one of: recent, relevant, highest, lowest.")
    assert bad(schemas.HotelReviewsSchema, {"hotel": "41245", "traveler_type": "aliens"}, "traveler_type") == (
        "Must be one of: business, couples, families, families_with_young_children, groups, solo, pet_owners.")
    assert bad(schemas.HotelReviewsSchema, {"hotel": "41245", "rating": "good,bad"}, "rating") == (
        "'bad' is not one of: excellent, good, okay, poor, terrible.")
    assert bad(schemas.HotelReviewsSchema, {"hotel": "41245", "with_photos": "maybe"}, "with_photos") == "Must be true or false."
    bad(schemas.HotelReviewsSchema, {"hotel": "41245", "search": "x" * 101}, "search")


@pytest.mark.parametrize("extra", [{"traveler_type": "couples"}, {"rating": "poor"}, {"with_photos": "true"}])
def test_a_text_search_takes_no_filter(extra):
    message = bad(schemas.HotelReviewsSchema, dict({"hotel": "41245", "search": "pool"}, **extra), "search")
    assert message == ("search cannot be combined with traveler_type, rating or with_photos: "
                       "the site's text search has no such filters.")


# ---- activities/reviews ----------------------------------------------------------------

def test_activity_reviews():
    assert ok(schemas.ActivityReviewsSchema, {"activity": "533318"}) == {
        "activity": "533318", "page": 1, "sort": "recent", "traveler_type": None, "rating": None}
    data = ok(schemas.ActivityReviewsSchema, {"activity": ACTIVITY_LINK, "page": "3", "sort": "relevant",
                                              "traveler_type": "solo", "rating": "excellent"})
    assert data == {"activity": "533318", "page": 3, "sort": "relevant", "traveler_type": "solo",
                    "rating": [URN + "excellent"]}
    assert bad(schemas.ActivityReviewsSchema, {"activity": "533318", "traveler_type": "pet_owners"}, "traveler_type") == (
        "Must be one of: business, couples, families, groups, solo.")
    bad(schemas.ActivityReviewsSchema, {"activity": "533318", "page": "201"}, "page")


def test_every_param_is_described():
    for name in dir(schemas):
        schema = getattr(schemas, name)
        if isinstance(schema, type) and issubclass(schema, schemas.BaseSchema) and schema is not schemas.BaseSchema:
            for field_name, field in schema().fields.items():
                assert field.metadata.get("description"), f"{name}.{field_name} has no description"
