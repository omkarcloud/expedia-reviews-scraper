"""Marshmallow request schemas for every /expedia-reviews/* route.

ONE param per input (never a sibling `url` / `id` pair):

    hotel      an Expedia hotel id (41245) OR any expedia.com hotel link
    hotels     up to 20 of those, comma-separated (hotels/bulk)
    activity   an activity id (533318) OR an expedia.com things-to-do link
    location   a place name ("Paris, France"), a region id (2008) OR an
               expedia.com Hotel-Search link

The choice params take public names; api.py turns them into the site's own
tokens (refs.py tables). The list params (`rating`, `stars`,
`property_type`) take several values, comma-separated, and hand api.py the
tokens themselves.

A hotel's reviews come from two calls of the site (api.py): the text search
exists on one, the traveler-type, rating and photo filters on the other, so
`search` cannot be combined with them.
"""
from marshmallow import ValidationError, validates_schema

from schema_fields import (BaseSchema, ChoiceField, CommaListField, Flag, LimitField, PageField, QueryField,
                           RefField, StrippedString)
from scraper_utils.schema import max_length
from expedia_reviews import refs
from expedia_reviews.fetch import (MAX_REVIEW_ROWS, MAX_SEARCH_ROWS, MAX_SUGGESTIONS, REVIEW_PAGE_SIZE,
                                   SEARCH_PAGE_SIZE)

MAX_REVIEW_PAGE = MAX_REVIEW_ROWS // REVIEW_PAGE_SIZE      # 200: one sort reaches 10,000 reviews
MAX_SEARCH_PAGE = MAX_SEARCH_ROWS // SEARCH_PAGE_SIZE      # 10: a destination lists about 500 hotels
SEARCH_MAX = 100


class HotelRefField(RefField):
    resolver = staticmethod(refs.resolve_hotel)


class HotelListField(RefField):
    resolver = staticmethod(refs.resolve_hotels)


class ActivityRefField(RefField):
    resolver = staticmethod(refs.resolve_activity)


class LocationRefField(RefField):
    resolver = staticmethod(refs.resolve_location)


def _sort_field():
    return ChoiceField(list(refs.SORTS), load_default=refs.DEFAULT_SORT, metadata={
        "description": "order of the reviews: recent (default), relevant (the site's own order), highest or lowest rating first"})


def _rating_field():
    return CommaListField(value_map=refs.RATINGS, upper=False, max_items=len(refs.RATINGS), metadata={
        "description": "only reviews with these ratings, comma-separated: excellent (10), good (8), okay (6), poor (4), terrible (2)"})


class HotelSuggestionsSchema(BaseSchema):
    query = QueryField(max_length=100, metadata={"description": "a hotel's name, or its start, to look up"})
    limit = LimitField(default=10, max_size=MAX_SUGGESTIONS, metadata={
        "description": f"how many hotels to return (default 10, at most {MAX_SUGGESTIONS})"})


class HotelSearchSchema(BaseSchema):
    location = LocationRefField(metadata={
        "description": "a place name (Paris, France), an Expedia region id (2008), or an expedia.com Hotel-Search link"})
    page = PageField(max_page=MAX_SEARCH_PAGE, metadata={
        "description": f"page of {SEARCH_PAGE_SIZE} hotels (a destination lists about {MAX_SEARCH_ROWS} at most)"})
    sort = ChoiceField(list(refs.SEARCH_SORTS), load_default=refs.DEFAULT_SEARCH_SORT, metadata={
        "description": "recommended (default), guest_rating (highest first), stars (highest class first), price_low or price_high"})
    min_guest_rating = ChoiceField(refs.MIN_GUEST_RATINGS, metadata={
        "description": "only hotels with at least this guest rating out of 10: 7, 8 or 9"})
    stars = CommaListField(value_map=refs.STARS, upper=False, max_items=len(refs.STARS), metadata={
        "description": "only hotels of these star classes, comma-separated: 1 to 5"})
    property_type = CommaListField(value_map=refs.PROPERTY_TYPES, upper=False, max_items=len(refs.PROPERTY_TYPES), metadata={
        "description": "only these kinds of property, comma-separated: " + ", ".join(refs.PROPERTY_TYPES)})


class HotelSchema(BaseSchema):
    hotel = HotelRefField(metadata={"description": "an Expedia hotel id (41245), or an expedia.com hotel link"})


class HotelsBulkSchema(BaseSchema):
    hotels = HotelListField(metadata={
        "description": f"up to {refs.MAX_BULK_HOTELS} Expedia hotel ids or hotel links, comma-separated"})


class HotelReviewsSchema(BaseSchema):
    hotel = HotelRefField(metadata={"description": "an Expedia hotel id (41245), or an expedia.com hotel link"})
    page = PageField(max_page=MAX_REVIEW_PAGE, metadata={
        "description": f"page of {REVIEW_PAGE_SIZE} reviews (the site serves the first {MAX_REVIEW_ROWS:,} of a sort or filter)"})
    sort = _sort_field()
    search = StrippedString(validate=max_length(SEARCH_MAX), load_default=None, metadata={
        "description": "only reviews whose text has these words (not together with traveler_type, rating or with_photos)"})
    traveler_type = ChoiceField(list(refs.HOTEL_TRAVELER_TYPES), metadata={
        "description": "only reviews by this kind of traveler: " + ", ".join(refs.HOTEL_TRAVELER_TYPES)})
    rating = _rating_field()
    with_photos = Flag(metadata={"description": "true returns only reviews that carry photos"})

    @validates_schema
    def _search_alone(self, data, **kwargs):
        if data.get("search") and (data.get("traveler_type") or data.get("rating") or data.get("with_photos")):
            raise ValidationError("search cannot be combined with traveler_type, rating or with_photos: "
                                  "the site's text search has no such filters.", "search")


class ActivitySchema(BaseSchema):
    activity = ActivityRefField(metadata={
        "description": "an Expedia activity id (533318), or an expedia.com things-to-do link"})


class ActivityReviewsSchema(BaseSchema):
    activity = ActivityRefField(metadata={
        "description": "an Expedia activity id (533318), or an expedia.com things-to-do link"})
    page = PageField(max_page=MAX_REVIEW_PAGE, metadata={"description": f"page of {REVIEW_PAGE_SIZE} reviews"})
    sort = _sort_field()
    traveler_type = ChoiceField(list(refs.ACTIVITY_TRAVELER_TYPES), metadata={
        "description": "only reviews that recommend the activity for: " + ", ".join(refs.ACTIVITY_TRAVELER_TYPES)})
    rating = _rating_field()
