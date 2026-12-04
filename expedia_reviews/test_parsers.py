"""Offline tests for the Expedia reviews parsers and reference resolvers:
every parser against every fixture (happy path, sparse record, past-the-end
and not-found answers).

    python -m pytest expedia_reviews/test_parsers.py -q
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from expedia_reviews import parsers, refs  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def loaded(name):
    with open(os.path.join(FX, name), encoding="utf-8") as handle:
        return json.load(handle)


def data(name, index, field):
    return (loaded(name)[index].get("data") or {}).get(field)


def hotel_reviews(name):
    answers = loaded(name)
    dialog = answers[1]["data"]["productReviewDetails"] if len(answers) > 1 else None
    return parsers.parse_hotel_reviews(answers[0]["data"]["propertyInfo"], dialog)


REVIEW_KEYS = ["id", "title", "text", "rating", "rating_label", "date", "author_name", "traveler_types", "stay_nights",
               "stay_month", "liked", "disliked", "photos", "owner_response", "helpful_votes", "language", "source",
               "is_verified"]


# ---- value helpers ---------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("10/10 Excellent", (10, "Excellent")),
    ("8.2/10 Very Good", (8.2, "Very Good")),
    ("8.0/10 Very Good", (8, "Very Good")),
    ("10/10 ", (10, None)),
    ("0/0", (None, None)),
    (None, (None, None)),
])
def test_a_score_is_a_number_and_a_word(text, expected):
    assert parsers._score(text) == expected


def test_counts_stays_and_lists():
    assert parsers._count("47,788 reviews") == 47788
    assert parsers._count("Showing 425 reviews") == 425
    assert parsers._count("no number") is None
    assert parsers._stay("Stayed 2 nights in Nov 2026") == (2, "2026-11")
    assert parsers._stay("Stayed 1 night in Apr 2025") == (1, "2025-04")
    assert parsers._stay(None) == (None, None)
    assert parsers._sentiments([{"label": "Liked: Cleanliness, staff & service"}, {"label": "Disliked: amenities"}]) == (
        ["Cleanliness", "Staff & service"], ["Amenities"])
    assert parsers._traveler_types(["Business traveler, traveled with family"]) == ["Business traveler", "Traveled with family"]
    assert parsers._picture("https://images.trvl-media.com/lodging/1/a.jpg?impolicy=resizecrop&rw=455") == (
        "https://images.trvl-media.com/lodging/1/a.jpg")
    assert parsers._picture(None) is None


@pytest.mark.parametrize("text, expected", [
    ("Great stay.\nWould come again", "Great stay.\nWould come again"), ("N/A", None), ("n/a", None), (" . ", None),
    ("none", None), ("-", None), ("", None), (None, None), ("No written review provided", None), ("No", "No"),
    ("None of the lifts worked", "None of the lifts worked"),
])
def test_a_box_filled_with_nothing_is_no_text(text, expected):
    assert parsers._said(text) == expected


def test_an_owner_response_names_who_and_when():
    assert parsers._owner_response("Response from Caesars Palace on Oct 3, 2026", " Thank you. ", "abc") == {
        "id": "abc", "responder": "Caesars Palace", "date": "2026-10-03", "text": "Thank you."}
    assert parsers._owner_response("A reply", "Thanks")["responder"] is None
    assert parsers._owner_response(None, None) is None


# ---- hotel reviews ---------------------------------------------------------------------

def test_hotel_reviews_of_a_large_hotel():
    parsed = hotel_reviews("hotel_reviews_41245.json")
    assert parsed["hotel"] == {"id": "41245", "name": "Caesars Palace Hotel & Casino - A Caesars Rewards Destination"}
    assert parsed["total_count"] == parsed["summary"]["total_count"] > 17000
    assert len(parsed["reviews"]) == 50
    assert all(list(review) == REVIEW_KEYS for review in parsed["reviews"])
    first = parsed["reviews"][0]
    assert first["id"] == "6af7fbb983165013e83b095e"
    assert first["rating"] == 8 and first["rating_label"] == "Good"
    assert first["date"] == "2026-12-04"
    assert first["author_name"] == "Wendi"
    assert (first["stay_nights"], first["stay_month"]) == (2, "2026-11")
    assert first["helpful_votes"] == 0 and first["language"] == "en-US" and first["is_verified"] is True
    assert first["owner_response"]["responder"].startswith("Caesars Palace")
    assert first["owner_response"]["date"] == "2026-12-04" and first["owner_response"]["id"]
    assert first["text"] is None and first["title"] is None      # a rating left without a text
    assert all(isinstance(review["rating"], int) and review["rating"] in (2, 4, 6, 8, 10) for review in parsed["reviews"])
    assert all(len(review["date"]) == 10 for review in parsed["reviews"])
    assert any(review["liked"] for review in parsed["reviews"])
    assert any(review["text"] for review in parsed["reviews"])


def test_the_dialog_completes_who_the_guest_traveled_with():
    answers = loaded("hotel_reviews_41245.json")
    alone = parsers.parse_hotel_reviews(answers[0]["data"]["propertyInfo"])
    both = parsers.parse_hotel_reviews(answers[0]["data"]["propertyInfo"], answers[1]["data"]["productReviewDetails"])
    assert sum(1 for review in alone["reviews"] if review["traveler_types"]) == 0
    assert sum(1 for review in both["reviews"] if review["traveler_types"]) == 14
    assert [review["id"] for review in alone["reviews"]] == [review["id"] for review in both["reviews"]]
    assert {kind for review in both["reviews"] for kind in review["traveler_types"]} <= {
        "Traveled with partner", "Traveled with family", "Traveled with group", "Business traveler", "Solo traveler",
        "Traveled with family and young children", "Traveled with pets"}


def test_review_pictures_are_the_full_ones():
    parsed = hotel_reviews("hotel_reviews_41245.json")
    photos = [photo for review in parsed["reviews"] for photo in review["photos"]]
    assert photos and all(photo["link"].startswith("https://a.travel-assets.com/ugc/") and "?" not in photo["link"]
                          for photo in photos)


def test_the_review_summary():
    summary = hotel_reviews("hotel_reviews_41245.json")["summary"]
    assert summary["rating"] == 8.2 and summary["rating_label"] == "Very Good"
    assert summary["categories"] == [{"name": "Cleanliness", "rating": 8.8}, {"name": "Amenities", "rating": 8.4},
                                     {"name": "Staff & service", "rating": 8.2},
                                     {"name": "Property conditions & facilities", "rating": 8.4}]
    assert [row["rating"] for row in summary["rating_distribution"]] == [10, 8, 6, 4, 2]
    assert [row["label"] for row in summary["rating_distribution"]] == ["Excellent", "Good", "Okay", "Poor", "Terrible"]
    assert sum(row["count"] for row in summary["rating_distribution"]) == summary["total_count"]
    assert sum(row["percent"] for row in summary["rating_distribution"]) == 100


def test_a_searched_list_counts_its_matches():
    parsed = hotel_reviews("hotel_reviews_41245_search.json")
    assert parsed["total_count"] == 393
    assert parsed["reviews"] and all("pool" in review["text"].lower() for review in parsed["reviews"])


def test_a_search_without_matches_keeps_the_hotels_score():
    info = data("hotel_reviews_41245_search.json", 0, "propertyInfo")
    info["reviewInfo"]["summary"]["totalCount"] = {"raw": 0.0, "formatted": "0"}       # no review has the word
    info["reviewInfo"]["reviews"] = []
    parsed = parsers.parse_hotel_reviews(info)
    assert parsed["total_count"] == 0 and parsed["reviews"] == []
    assert parsed["summary"]["rating"] == 8.2 and parsed["summary"]["rating_label"] == "Very Good"


def test_a_sparse_hotel_and_its_page_past_the_end():
    parsed = hotel_reviews("hotel_reviews_137301848_sparse.json")
    assert parsed["hotel"]["name"] == "Fairfield by Marriott Inn & Suites Las Vegas North"
    assert parsed["total_count"] == 3 and len(parsed["reviews"]) == 3
    assert parsed["summary"]["rating"] == 10 and isinstance(parsed["summary"]["rating"], int)
    assert all(review["traveler_types"] for review in parsed["reviews"])
    past = hotel_reviews("hotel_reviews_137301848_past_end.json")
    assert past["reviews"] == [] and past["total_count"] == 3


def test_a_hotel_nobody_reviewed():
    parsed = hotel_reviews("hotel_reviews_108504866_no_reviews.json")
    assert parsed["hotel"]["name"] == "Apartment in Lazise With Parking Space"
    assert parsed["reviews"] == [] and parsed["total_count"] == 0
    assert parsed["summary"]["rating"] is None and parsed["summary"]["rating_label"] is None
    assert parsed["summary"]["categories"] == []


def test_an_unknown_hotel_is_none():
    assert hotel_reviews("hotel_reviews_unknown.json") is None
    assert parsers.parse_hotel_reviews(None) is None
    assert parsers.parse_hotel_reviews({}) is None


def test_a_nameless_record_with_rows_is_no_hotel():
    answers = loaded("hotel_reviews_999999999_nameless.json")      # the site's own test record: 932 reviews, no name
    info, dialog = answers[0]["data"]["propertyInfo"], answers[1]["data"]["productReviewDetails"]
    assert info["summary"]["name"] == "" and len(parsers.parse_hotel_dialog(dialog)["reviews"]) == 50
    assert parsers.parse_hotel_reviews(info, dialog) is None
    assert parsers.parse_hotel_details(info) is None


def test_filtered_reviews_come_from_the_dialog():
    dialog = data("hotel_reviews_41245_filtered.json", 0, "productReviewDetails")
    parsed = parsers.parse_hotel_dialog(dialog)
    assert parsed["total_count"] == 17 and len(parsed["reviews"]) == 17 and parsed["has_next"] is False
    assert all(list(review) == REVIEW_KEYS for review in parsed["reviews"])
    assert {review["rating"] for review in parsed["reviews"]} <= {2, 4}
    assert {review["rating_label"] for review in parsed["reviews"]} <= {"Terrible", "Poor"}
    assert all(review["photos"] and "?" not in review["photos"][0]["link"] for review in parsed["reviews"])
    assert all("Traveled with partner" in review["traveler_types"] for review in parsed["reviews"])
    assert all(review["is_verified"] and review["date"] and review["stay_month"] for review in parsed["reviews"])
    assert all(review["helpful_votes"] is None and review["language"] is None for review in parsed["reviews"])
    response = next(review["owner_response"] for review in parsed["reviews"] if review["owner_response"])
    assert response["responder"] and response["date"] and response["text"] and response["id"] is None
    known = parsers.parse_hotel_details(data("hotel_reviews_41245_filtered.json", 1, "propertyInfo"))
    assert known["name"].startswith("Caesars Palace") and known["reviews"]["total_count"] > 17000


def test_a_dialog_page_past_the_end_and_an_unknown_hotel():
    past = parsers.parse_hotel_dialog(data("hotel_reviews_41245_filtered_past_end.json", 0, "productReviewDetails"))
    assert past["reviews"] == [] and past["has_next"] is False and past["total_count"] == 17
    unknown = parsers.parse_hotel_dialog(data("hotel_reviews_unknown_filtered.json", 0, "productReviewDetails"))
    assert unknown == {"reviews": [], "total_count": None, "has_next": False}
    assert parsers.parse_hotel_details(data("hotel_reviews_unknown_filtered.json", 1, "propertyInfo")) is None
    assert parsers.parse_hotel_dialog(None) == {"reviews": [], "total_count": None, "has_next": False}


def test_the_dialogs_own_header():
    summary = parsers.parse_dialog_summary(data("hotel_reviews_41245.json", 1, "productReviewDetails"))
    assert summary["rating"] == 8.2 and summary["total_count"] > 17000
    assert [row["name"] for row in summary["categories"]][:1] == ["Cleanliness"]
    assert parsers.parse_dialog_summary(None) == {"rating": None, "rating_label": None, "total_count": 0, "categories": []}


# ---- hotel details ---------------------------------------------------------------------

def details(name, index=0):
    answers = loaded(name)[index * 3:index * 3 + 3]
    return parsers.parse_hotel_details((answers[0].get("data") or {}).get("propertyInfo"),
                                       (answers[1].get("data") or {}).get("productHeadline"),
                                       (answers[2].get("data") or {}).get("productReviewSummary"))


def test_hotel_details():
    hotel = details("hotel_details_41245.json")
    assert list(hotel) == ["id", "name", "link", "property_type", "star_rating", "address", "coordinates", "reviews",
                           "ai_summary"]
    assert hotel["id"] == "41245" and hotel["link"] == "https://www.expedia.com/h41245.Hotel-Information"
    assert hotel["property_type"] == "Resort" and hotel["star_rating"] == 4.5
    assert hotel["address"] == {"full": "3570 Las Vegas Boulevard South, Las Vegas, NV, 89109",
                                "street": "3570 Las Vegas Boulevard South", "city": "Las Vegas", "region": "NV",
                                "postal_code": "89109", "country_code": "USA"}
    assert hotel["coordinates"] == {"latitude": 36.117197, "longitude": -115.173186}
    assert hotel["reviews"]["rating"] == 8.2 and len(hotel["reviews"]["rating_distribution"]) == 5
    block = hotel["ai_summary"][0]
    assert block["title"] == "What guests liked" and len(block["points"]) == 3
    assert block["points"][0]["review_count"] == 388 and "(388" not in block["points"][0]["text"]


def test_details_of_a_sparse_hotel_an_unknown_id_and_an_unreviewed_one():
    sparse = details("hotel_details_bulk.json", 0)
    assert sparse["name"] == "Fairfield by Marriott Inn & Suites Las Vegas North"
    assert sparse["star_rating"] == 2.5 and sparse["reviews"]["total_count"] == 3
    assert details("hotel_details_bulk.json", 1) is None
    none = details("hotel_details_bulk.json", 2)
    assert none["property_type"] == "Apartment" and none["star_rating"] is None
    assert none["address"]["street"] is None and none["address"]["country_code"] == "ITA"
    assert none["reviews"]["total_count"] == 0 and none["reviews"]["rating"] is None
    assert parsers.parse_hotel_details(None) is None


def test_the_ai_summary_may_be_missing():
    assert parsers.parse_ai_summary(None) == []
    assert parsers.parse_ai_summary({"summary": [{"content": {"title": {"text": "x"}, "list": {"listItems": []}}}]}) == []


# ---- activities ------------------------------------------------------------------------

def test_activity_details():
    answers = loaded("activity_details_533318.json")
    activity = parsers.parse_activity_details("533318", answers[0]["data"]["productHeadline"],
                                              answers[1]["data"]["productReviewDetails"],
                                              answers[2]["data"]["productReviewSummary"])
    assert activity["id"] == "533318" and activity["name"] == "Fly LINQ Zipline"
    assert activity["link"] == "https://www.expedia.com/things-to-do/activity.a533318.activity-details"
    assert activity["supplier"] == "Caesars Entertainment Las Vegas"
    assert activity["reviews"] == {"rating": 8, "rating_label": "Very Good", "total_count": 577,
                                   "categories": [{"name": "Ease of entry", "rating": 7.8}]}
    assert activity["ai_summary"][0]["title"] == "What people liked"
    assert activity["ai_summary"][0]["points"][0]["review_count"] == 3


def test_an_unknown_activity_has_no_headline():
    answers = loaded("activity_details_unknown.json")
    assert (answers[0].get("data") or {}).get("productHeadline") is None
    assert parsers.parse_activity_details("987654321", None, answers[1]["data"]["productReviewDetails"]) is None
    answers = loaded("activity_reviews_unknown.json")
    assert parsers.parse_activity_reviews(answers[0]["data"]["productReviewDetails"])["reviews"] == []


def test_activity_reviews():
    parsed = parsers.parse_activity_reviews(data("activity_reviews_533318.json", 0, "productReviewDetails"))
    assert parsed["summary"]["total_count"] == 577 and parsed["has_next"] is True
    assert len(parsed["reviews"]) == 50
    first = parsed["reviews"][0]
    assert list(first) == ["id", "title", "text", "rating", "date", "author_name", "author_country", "recommended_for",
                           "attended_month", "liked", "disliked", "photos", "owner_response", "source"]
    assert first["rating"] == 10 and first["date"] == "2026-11-28" and first["author_name"] == "Detriece D"
    assert first["author_country"] == "United States" and first["source"] == "Expedia"
    assert first["recommended_for"] == ["Groups", "Solo travelers"] and first["attended_month"] == "2026-11"
    assert first["liked"] == ["Ease of entry"] and first["text"] is None
    assert any(review["text"] for review in parsed["reviews"])
    assert all(review["date"] and review["author_name"] for review in parsed["reviews"])


def test_activity_reviews_of_one_rating_and_past_the_end():
    terrible = parsers.parse_activity_reviews(data("activity_reviews_533318_terrible.json", 0, "productReviewDetails"))
    assert {review["rating"] for review in terrible["reviews"]} == {2}
    past = parsers.parse_activity_reviews(data("activity_reviews_533318_past_end.json", 0, "productReviewDetails"))
    assert past["reviews"] == [] and past["has_next"] is False and past["summary"]["total_count"] == 577


# ---- the destination search ------------------------------------------------------------

def search(name):
    return parsers.parse_hotel_search(data(name, 0, "propertySearch"))


def test_hotel_search():
    parsed = search("search_las_vegas.json")
    assert parsed["location"] == {"id": "2008", "name": "Las Vegas, Nevada, United States of America"}
    assert len(parsed["hotels"]) == 50 and parsed["total_count"] == 476 and parsed["has_next"] is True
    assert len({hotel["id"] for hotel in parsed["hotels"]}) == 50          # adverts and banners are left out
    first = parsed["hotels"][0]
    assert list(first) == ["id", "name", "link", "neighborhood", "star_rating", "rating", "rating_label",
                           "review_count", "coordinates", "rental", "images"]
    assert first["rental"] is None
    assert first["link"].startswith("https://www.expedia.com/") and first["link"].endswith(f".h{first['id']}.Hotel-Information")
    assert first["neighborhood"] and isinstance(first["rating"], (int, float)) and first["review_count"] > 100
    assert first["coordinates"]["latitude"] and first["coordinates"]["longitude"]
    assert first["images"] and all("?" not in image["link"] for image in first["images"])
    assert all(hotel["coordinates"] for hotel in parsed["hotels"])


def test_a_star_sorted_search_carries_the_star_class():
    parsed = search("search_las_vegas_stars.json")
    stars = [hotel["star_rating"] for hotel in parsed["hotels"] if hotel["star_rating"]]
    assert stars[0] == 5 and stars == sorted(stars, reverse=True)


def test_a_filtered_search():
    parsed = search("search_las_vegas_filtered.json")
    assert len(parsed["hotels"]) == 22 and parsed["total_count"] == 21     # the site's count runs short of its list
    assert parsed["has_next"] is None                                       # a last page carries no paging block
    assert all(hotel["rating"] >= 9 for hotel in parsed["hotels"])
    assert all(hotel["star_rating"] in (4, 4.5, 5) for hotel in parsed["hotels"])


def test_a_search_past_the_end_and_unknown_places():
    past = search("search_las_vegas_past_end.json")
    assert past["hotels"] == [] and past["has_next"] is None and past["location"]["id"] == "2008"
    assert search("search_unknown_place.json")["location"] == {"id": None, "name": "zzqqxxyyww"}
    assert search("search_unknown_region.json")["location"] == {"id": "999999999999", "name": None}
    assert parsers.parse_hotel_search(None) == {"location": {"id": None, "name": None}, "hotels": [],
                                                "total_count": 0, "has_next": None}


def test_vacation_rentals_say_what_they_are_before_their_area():
    parsed = search("search_las_vegas_villa.json")
    assert len(parsed["hotels"]) == 50 and parsed["total_count"] == 7 and parsed["has_next"] is None
    first = parsed["hotels"][0]
    assert first["name"] == "Marriott's Grand Chateau (3BR)" and first["neighborhood"] == "Paradise"
    assert first["rental"] == {"type": "Entire home", "listed_by": "Vrbo", "sleeps": 12, "bedrooms": 3, "bathrooms": 3}
    assert all(hotel["rental"] and hotel["rental"]["sleeps"] for hotel in parsed["hotels"])
    assert all(hotel["neighborhood"] and not hotel["neighborhood"].startswith(("Sleeps", "Entire")) for hotel in parsed["hotels"])
    assert any(hotel["rental"]["listed_by"] is None for hotel in parsed["hotels"])
    assert parsers._rental(["Sleeps\xa010 ·\xa04\xa0bedrooms ·\xa02.5\xa0bathrooms"]) == {
        "type": None, "listed_by": None, "sleeps": 10, "bedrooms": 4, "bathrooms": 2.5}
    assert parsers._rental(["Entire apartment", "Sleeps 5 · 1 bedroom"]) == {
        "type": "Entire apartment", "listed_by": None, "sleeps": 5, "bedrooms": 1, "bathrooms": None}
    assert parsers._rental([]) is None


def test_a_card_name_is_plain_text():
    card = {"__typename": "LodgingCard", "id": "7", "headingSection": {"heading": "All The Comfort Of Home <br> Permit Number 0498"}}
    parsed = parsers.parse_hotel_search({"propertySearchListings": [card]})
    assert parsed["hotels"][0]["name"] == "All The Comfort Of Home Permit Number 0498"


def test_a_filter_nothing_matches_lists_nothing():
    parsed = search("search_las_vegas_no_match.json")
    assert parsed["hotels"] == [] and parsed["total_count"] == 476 and parsed["location"]["id"] == "2008"


# ---- suggestions -----------------------------------------------------------------------

def test_suggestions():
    hotels = parsers.parse_suggestions(loaded("suggestions_bellagio.json"))
    assert len(hotels) == 10
    assert hotels[0] == {
        "id": "140596", "name": "Bellagio by MGM",
        "full_name": "Bellagio by MGM, Las Vegas, Nevada, United States of America",
        "link": "https://www.expedia.com/h140596.Hotel-Information",
        "address": {"street": "3600 Las Vegas Blvd S", "city": "Las Vegas", "region": "NV", "country_code": "USA"},
        "coordinates": {"latitude": 36.112488, "longitude": -115.17673},
        "city_region_id": "2008", "airport_code": "LAS"}
    assert len(parsers.parse_suggestions(loaded("suggestions_bellagio.json"), 3)) == 3
    assert parsers.parse_suggestions(loaded("suggestions_none.json")) == []
    assert parsers.parse_suggestions(None) == []


def test_a_place_name_is_the_place_a_person_means():
    las_vegas, london = loaded("regions_las_vegas.json"), loaded("regions_london.json")
    assert [row["type"] for row in las_vegas["sr"][:3]] == ["NEIGHBORHOOD", "AIRPORT", "CITY"]   # the city is not first
    assert parsers.pick_region("Las Vegas", las_vegas) == "2008"            # the city, not the Strip or the airport
    assert parsers.pick_region("  las   VEGAS ", las_vegas) == "2008"
    assert parsers.pick_region("Las Vegas, NV", las_vegas) == "2008"        # NV is in the airport's name, not the city's
    assert parsers.pick_region("Las Vegas, New Mexico", las_vegas) == "8605"
    assert parsers.pick_region("Las Vegas Strip", loaded("regions_las_vegas_strip.json")) == "800045"
    assert parsers.pick_region("London", london) == "2114"
    assert parsers.pick_region("London, Ontario", london) == "6057873"
    assert parsers.pick_region("London, UK", london) == "2114"
    assert parsers.pick_region("Vegas", las_vegas) is None                  # no row is named so: the search reads it
    assert parsers.pick_region("zzqqxxyyww", loaded("regions_unknown.json")) is None
    assert parsers.pick_region("", las_vegas) is None and parsers.pick_region("Las Vegas", None) is None


# ---- reference resolvers ---------------------------------------------------------------

@pytest.mark.parametrize("value", [
    "41245", " 41245 ", "https://www.expedia.com/Las-Vegas-Hotels-Caesars-Palace-Resort-Casino.h41245.Hotel-Information",
    "https://www.expedia.com/Las-Vegas-Hotels-Caesars-Palace.h41245.Hotel-Information?chkin=2027-01-12&x=a,b",
    "www.expedia.com/h41245.Hotel-Information", "https://www.expedia.co.uk/Las-Vegas-Hotels-Caesars.h41245.Hotel-Information",
    "https://www.expedia.com/Hotel-Search?destination=Las+Vegas&selected=41245",
])
def test_a_hotel_is_an_id_or_a_link(value):
    assert refs.resolve_hotel(value) == "41245"


@pytest.mark.parametrize("value", ["", "abc", "0", "caesars palace", "https://www.booking.com/hotel/us/x.h41245.Hotel-Information",
                                   "https://www.expedia.com/things-to-do/fly-linq-zipline.a533318.activity-details",
                                   "https://www.expedia.com/Hotel-Search?destination=Las+Vegas"])
def test_what_is_no_hotel(value):
    with pytest.raises(ValueError):
        refs.resolve_hotel(value)


def test_a_list_of_hotels():
    link = "https://www.expedia.com/Las-Vegas-Hotels-Bellagio.h140596.Hotel-Information?rm1=a2,c5"
    assert refs.resolve_hotels(f"41245, {link},15237,41245") == ["41245", "140596", "15237"]
    assert refs.resolve_hotels("41245") == ["41245"]
    with pytest.raises(ValueError, match="At most 20"):
        refs.resolve_hotels(",".join(str(n) for n in range(1, 22)))
    with pytest.raises(ValueError):
        refs.resolve_hotels("41245,abc")
    with pytest.raises(ValueError):
        refs.resolve_hotels(" , ")


def test_an_activity_is_an_id_or_a_link():
    link = "https://www.expedia.com/things-to-do/fly-linq-zipline.a533318.activity-details?location=Las%20Vegas"
    assert refs.resolve_activity("533318") == refs.resolve_activity(link) == "533318"
    for value in ("", "0", "zipline", "https://www.viator.com/tours/x.a533318.activity-details",
                  "https://www.expedia.com/Las-Vegas-Hotels-Bellagio.h140596.Hotel-Information"):
        with pytest.raises(ValueError):
            refs.resolve_activity(value)


def test_a_location_is_a_name_an_id_or_a_search_link():
    assert refs.resolve_location("2008") == "2008"
    assert refs.resolve_location(" Paris, France ") == "Paris, France"
    assert refs.resolve_location("https://www.expedia.com/Hotel-Search?destination=Paris%2C+France&regionId=2734") == "2734"
    assert refs.resolve_location("https://www.expedia.com/Hotel-Search?destination=Paris%2C+France") == "Paris, France"
    assert refs.is_region_id("2008") and not refs.is_region_id("Paris")
    for value in ("", "https://www.booking.com/searchresults?destination=Paris", "https://www.expedia.com/Hotel-Search?x=1",
                  "x" * 121):
        with pytest.raises(ValueError):
            refs.resolve_location(value)


def test_the_option_tables_hold_the_sites_tokens():
    assert set(refs.HOTEL_PAGE_SORTS) == set(refs.DIALOG_SORTS) == set(refs.SORTS)
    assert refs.DEFAULT_SORT in refs.SORTS and refs.DEFAULT_SEARCH_SORT in refs.SEARCH_SORTS
    assert all(token.startswith("urn:expediagroup:taxonomies:core:#") for token in refs.DIALOG_SORTS.values())
    assert set(refs.ACTIVITY_TRAVELER_TYPES) < set(refs.HOTEL_TRAVELER_TYPES)
    assert refs.RATINGS["poor"].endswith(":disappointing") and refs.RATINGS["okay"].endswith(":ok")
    assert refs.MIN_GUEST_RATINGS == {"7": "35", "8": "40", "9": "45"}
