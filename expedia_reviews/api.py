"""The /expedia-reviews/* endpoint functions (route_glue's route_table calls
them with the schema's loaded kwargs). Every endpoint caches through
cache.cached_call keyed on the validated params.

A hotel's reviews come from two calls of the site, sent together in one
POST:
  * the hotel page's own list carries each review's language, vote count
    and source, and has the text search;
  * the reviews dialog carries who the guest traveled with on far more
    rows, and has the traveler-type, rating and photo filters.
So a plain or searched page is the first list, its rows completed from the
dialog by review id; a filtered page is the dialog's (no language, votes or
source there). When the site answers only one of the two, that one serves.

The site serves the first 10,000 reviews of a sort or filter and about 500
hotels of a destination, whatever the total: `total_pages` is capped there
and `is_truncated` says when the total is larger than what the pages reach.
Where the site names no usable total (activity reviews under a filter, a
list of vacation rentals), `total_count` and `total_pages` are null and the
pagination block carries `has_next` instead.
"""
from cache import cached_call
from expedia_reviews import cache_config as ttl
from expedia_reviews import parsers, refs
from expedia_reviews.fetch import (MAX_REVIEW_ROWS, MAX_SEARCH_ROWS, REVIEW_PAGE_SIZE, SEARCH_PAGE_SIZE,
                                   ExpediaReviewsBlocked, ExpediaReviewsNotFound, ExpediaReviewsUpstreamError,
                                   fetch_activity_details, fetch_activity_reviews, fetch_hotel_details,
                                   fetch_hotel_reviews, fetch_hotel_reviews_filtered, fetch_hotel_search, fetch_regions,
                                   fetch_suggestions, field)


def _pages(total, page_size, cap):
    return min(-(-total // page_size) if total else 0, cap // page_size)


def _hotel_block(hotel_id, name):
    return {"id": hotel_id, "name": name, "link": refs.hotel_link(hotel_id)}


# ---- hotels/suggestions --------------------------------------------------------------------

def _hotel_suggestions(query, limit):
    hotels = parsers.parse_suggestions(fetch_suggestions(query, limit), limit)
    return {"query": query, "hotels": hotels}


def hotel_suggestions(**data):
    """Hotels whose name matches a text, best match first: id, name,
    address and coordinates of each."""
    return cached_call("expedia_reviews.hotel_suggestions", data, _hotel_suggestions, ttl.SUGGESTIONS_CACHE)


# ---- hotels/search -------------------------------------------------------------------------

def _search_pagination(page, count, listed, has_next):
    """The pagination block of a search page. The site's count is not the
    whole story (2026-12-04): it covers part of the vacation rentals it
    lists (7 villas counted, 50 listed on each of two pages), and a filter
    nothing matches comes back as the whole destination's count over an
    empty list. So: a last page settles the total by what was listed, a
    count short of the rows listed is no total at all (`has_next` instead),
    and an empty first page is zero."""
    last_page = MAX_SEARCH_ROWS // SEARCH_PAGE_SIZE
    seen = (page - 1) * SEARCH_PAGE_SIZE + listed
    if has_next is None:                 # no paging block: a full page may have another behind it
        has_next = listed >= SEARCH_PAGE_SIZE
    if page == 1 and not listed:
        total = 0
    elif listed and not has_next:
        total = seen
    elif count > seen or (count == seen and not has_next):
        total = count
    else:
        total = None
    if total is None:
        return {"page": page, "items_per_page": SEARCH_PAGE_SIZE, "total_pages": None, "total_count": None,
                "has_next": has_next and page < last_page}
    return {"page": page, "items_per_page": SEARCH_PAGE_SIZE,
            "total_pages": _pages(total, SEARCH_PAGE_SIZE, MAX_SEARCH_ROWS), "total_count": total}


def _region(location):
    """A place name -> the region id of the place a person means by it
    (parsers.pick_region on the search form's completion), "" when no row of
    the completion is named so."""
    return parsers.pick_region(location, fetch_regions(location)) or ""


def _destination(location):
    """What the search is sent: a region id as it is; a place name as the
    region id of the place a person means, or as the name itself when the
    completion names no such place or does not answer (the search then reads
    the name, as it did before 2026-12-04, when it read Las Vegas as its
    airport and London, Chicago and Orlando as their airports)."""
    if refs.is_region_id(location):
        return location
    try:
        return cached_call("expedia_reviews.region", {"location": location}, _region, ttl.REGION_CACHE) or location
    except (ExpediaReviewsUpstreamError, ExpediaReviewsBlocked):
        return location


def _hotel_search(location, page, sort, min_guest_rating, stars, property_type):
    token = refs.SEARCH_SORTS[sort or refs.DEFAULT_SEARCH_SORT]
    parsed = parsers.parse_hotel_search(fetch_hotel_search(
        _destination(location), (page - 1) * SEARCH_PAGE_SIZE, token, min_guest_rating, stars or (), property_type or ()))
    place = parsed["location"]
    if not (place["id"] and place["name"]):
        raise ExpediaReviewsNotFound(f"no destination found for {location!r}: use a place name such as 'Paris, France', "
                                     "or the id of a region")
    pagination = _search_pagination(page, parsed["total_count"], len(parsed["hotels"]), parsed["has_next"])
    return {
        "location": place,
        "hotels": parsed["hotels"],
        "is_truncated": bool(pagination["total_count"] and pagination["total_count"] > MAX_SEARCH_ROWS),
        "pagination": pagination,
    }


def hotel_search(**data):
    """The hotels of a destination, 50 per page, each with its guest
    rating, review count, area, coordinates and pictures."""
    return cached_call("expedia_reviews.hotel_search", data, _hotel_search, ttl.SEARCH_CACHE)


# ---- hotels/details, hotels/bulk ---------------------------------------------------------------

def _parse_hotel(hotel_id, answers):
    """One hotel's three answers -> its record, or None for an unknown id."""
    details, headline, summary = answers
    try:
        info = field(details, "propertyInfo", f"hotel {hotel_id}")
    except ExpediaReviewsNotFound:
        return None
    return parsers.parse_hotel_details(info, field(headline, "productHeadline", f"hotel {hotel_id}", optional=True),
                                       field(summary, "productReviewSummary", f"hotel {hotel_id}", optional=True))


def _hotel_details(hotel):
    record = _parse_hotel(hotel, fetch_hotel_details([hotel])[0])
    if record is None:
        raise ExpediaReviewsNotFound(f"hotel {hotel} not found")
    return record


def hotel_details(**data):
    """One hotel: name, address, coordinates, star class, its guest rating
    with the category scores and the count of reviews per rating, and the
    site's AI summary of what guests liked."""
    return cached_call("expedia_reviews.hotel_details", data, _hotel_details, ttl.DETAILS_CACHE)


def _hotels_bulk(hotels):
    found, missing = [], []
    for hotel_id, answers in zip(hotels, fetch_hotel_details(hotels)):
        record = _parse_hotel(hotel_id, answers)
        if record is None:
            missing.append(hotel_id)
        else:
            found.append(record)
    return {"hotels": found, "not_found": missing}


def hotels_bulk(**data):
    """hotels/details for up to 20 hotels in one call (one upstream
    request); ids the site does not know are listed in `not_found`."""
    return cached_call("expedia_reviews.hotels_bulk", data, _hotels_bulk, ttl.DETAILS_CACHE)


# ---- hotels/reviews ------------------------------------------------------------------------

def _review_pagination(page, total, has_next=None):
    """The pagination block of a review page. `total` None (the site did
    not say how many reviews the filters leave): `has_next` instead."""
    if total is None:
        return {"page": page, "items_per_page": REVIEW_PAGE_SIZE, "total_pages": None, "total_count": None,
                "has_next": bool(has_next) and page < MAX_REVIEW_ROWS // REVIEW_PAGE_SIZE}
    return {"page": page, "items_per_page": REVIEW_PAGE_SIZE,
            "total_pages": _pages(total, REVIEW_PAGE_SIZE, MAX_REVIEW_ROWS), "total_count": total}


def _summary_of_dialog(dialog):
    return dict(parsers.parse_dialog_summary(dialog), rating_distribution=[])


def _hotel_reviews_plain(hotel, page, sort, search):
    info, dialog = fetch_hotel_reviews(hotel, page - 1, refs.HOTEL_PAGE_SORTS[sort], refs.DIALOG_SORTS[sort], search)
    parsed = parsers.parse_hotel_reviews(info, dialog) if info is not None else None
    if parsed is not None:
        reviews, total, summary = parsed["reviews"], parsed["total_count"], parsed["summary"]
        if (page - 1) * REVIEW_PAGE_SIZE >= total:
            reviews = []                 # a page past the end
        if search:
            # the site counts the matches there: the summary keeps the hotel's own count
            summary = dict(summary, total_count=sum(row["count"] or 0 for row in summary["rating_distribution"]))
        return parsed["hotel"]["name"], summary, reviews, total, None
    if info is not None or dialog is None:
        # The site answered for the hotel and has no name for it: not a hotel. (Such an id may
        # still carry rows: 999999999 is a nameless record with 932 test reviews, 2026-12-04.)
        raise ExpediaReviewsNotFound(f"hotel {hotel} not found")
    # the page's own list did not answer: the dialog's rows serve
    listed = parsers.parse_hotel_dialog(dialog)
    if not listed["reviews"]:
        # no rows and no word on the hotel (an unknown id answers the dialog the same way): asked again
        raise ExpediaReviewsUpstreamError(f"reviews of hotel {hotel}: the hotel's own answer came back empty")
    return None, _summary_of_dialog(dialog), listed["reviews"], listed["total_count"], listed["has_next"]


def _hotel_reviews_filtered(hotel, page, sort, traveler_type, rating, with_photos):
    dialog, info = fetch_hotel_reviews_filtered(
        hotel, page - 1, refs.DIALOG_SORTS[sort], refs.HOTEL_TRAVELER_TYPES.get(traveler_type), rating or (),
        bool(with_photos))
    listed = parsers.parse_hotel_dialog(dialog)
    known = parsers.parse_hotel_details(info) if info is not None else None
    if info is not None and known is None:
        raise ExpediaReviewsNotFound(f"hotel {hotel} not found")       # no name: not a hotel, whatever rows it carries
    if known is None and not listed["reviews"]:
        raise ExpediaReviewsUpstreamError(f"reviews of hotel {hotel}: the hotel's own answer came back empty")
    summary = known["reviews"] if known else _summary_of_dialog(dialog)
    total = listed["total_count"]
    if total is None and page == 1 and not listed["has_next"]:
        total = len(listed["reviews"])   # the dialog names no count when the filters leave nothing
    return (known or {}).get("name"), summary, listed["reviews"], total, listed["has_next"]


def _hotel_reviews(hotel, page, sort, search, traveler_type, rating, with_photos):
    sort = sort or refs.DEFAULT_SORT
    if traveler_type or rating or with_photos:
        name, summary, reviews, total, has_next = _hotel_reviews_filtered(hotel, page, sort, traveler_type, rating, with_photos)
    else:
        name, summary, reviews, total, has_next = _hotel_reviews_plain(hotel, page, sort, search)
    return {
        "hotel": _hotel_block(hotel, name),
        "summary": summary,
        "reviews": reviews,
        "is_truncated": bool(total and total > MAX_REVIEW_ROWS),
        "pagination": _review_pagination(page, total, has_next),
    }


def hotel_reviews(**data):
    """A hotel's guest reviews, 50 per page, with the hotel's rating
    summary: sorted, searched by text, or filtered by traveler type, rating
    and photos."""
    return cached_call("expedia_reviews.hotel_reviews", data, _hotel_reviews, ttl.REVIEWS_CACHE)


# ---- activities ------------------------------------------------------------------------------

def _activity_details(activity):
    headline, reviews, summary = fetch_activity_details(activity)
    thing = f"activity {activity}"
    record = parsers.parse_activity_details(
        activity, field(headline, "productHeadline", thing, optional=True),
        field(reviews, "productReviewDetails", thing), field(summary, "productReviewSummary", thing, optional=True))
    if record is None:
        raise ExpediaReviewsNotFound(f"{thing} not found")
    return record


def activity_details(**data):
    """One activity (a tour, a ticket, an attraction): name, supplier, its
    rating with the category scores and review count, and the site's AI
    summary of what people liked."""
    return cached_call("expedia_reviews.activity_details", data, _activity_details, ttl.DETAILS_CACHE)


def _activity_reviews(activity, page, sort, traveler_type, rating):
    sort = sort or refs.DEFAULT_SORT
    dialog, headline = fetch_activity_reviews(activity, page - 1, refs.DIALOG_SORTS[sort],
                                              refs.ACTIVITY_TRAVELER_TYPES.get(traveler_type), rating or ())
    listed = parsers.parse_activity_reviews(dialog)
    name = parsers.clean((headline or {}).get("primary"))
    if not name and not listed["reviews"]:
        raise ExpediaReviewsNotFound(f"activity {activity} not found")
    filtered = bool(traveler_type or rating)
    total = None if filtered else listed["summary"]["total_count"]
    reviews = listed["reviews"]
    if total is not None and (page - 1) * REVIEW_PAGE_SIZE >= total:
        reviews = []                     # a page past the end
    return {
        "activity": {"id": activity, "name": name, "link": refs.activity_link(activity)},
        "summary": listed["summary"],
        "reviews": reviews,
        "pagination": _review_pagination(page, total, listed["has_next"]),
    }


def activity_reviews(**data):
    """An activity's reviews, 50 per page, with its rating summary: sorted,
    or filtered by who it is recommended for and by rating."""
    return cached_call("expedia_reviews.activity_reviews", data, _activity_reviews, ttl.REVIEWS_CACHE)
