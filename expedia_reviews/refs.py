"""Reference resolvers and the site's own option tokens for /expedia-reviews/*.

ONE param per input: `hotel` accepts a bare Expedia hotel id (41245) OR any
expedia.com hotel link (…/Las-Vegas-Hotels-Caesars-Palace.h41245.Hotel-Information);
`activity` an activity id (533318) OR a things-to-do link
(…/fly-linq-zipline.a533318.activity-details); `location` a place name
("Paris, France"), a region id (2008) OR an expedia.com Hotel-Search link.
Resolvers raise ValueError with a user-facing message (RefField turns it
into a 400).

The option tables hold what the site's own filters send (the reviews dialog
and the search page, read 2026-11-28 and 2026-12-03); each public value was
seen to change the answer.
"""
import re
from urllib.parse import parse_qs, unquote, urlparse

SITE = "https://www.expedia.com"

_ID_RE = re.compile(r"^[0-9]{1,12}$")
_HOTEL_LINK_RE = re.compile(r"(?:^|[/.])h([0-9]{1,12})\.Hotel-Information", re.I)
_ACTIVITY_LINK_RE = re.compile(r"\.a([0-9]{1,12})\.activity-details", re.I)
_LINK_START = ("http://", "https://", "//", "www.", "expedia.")
# Where one hotel of a comma-separated list ends: the comma before an id or a link (a link's own query may hold commas).
_LIST_SPLIT_RE = re.compile(r"\s*,\s*(?=(?:https?://|//|www\.|expedia\.)|[0-9]{1,12}\s*(?:,|$))", re.I)

MAX_BULK_HOTELS = 20


def _as_url(value):
    if value.startswith("//"):
        return "https:" + value
    if value.startswith(("http://", "https://")):
        return value
    return "https://" + value


def _is_link(value):
    return value.lower().startswith(_LINK_START)


def _host_is_expedia(url):
    """www.expedia.com and the country sites (expedia.co.uk, expedia.de): an id is the same on all of them."""
    host = (urlparse(url).hostname or "").lower()
    labels = host.split(".")
    return "expedia" in labels[:-1] if len(labels) > 1 else False


def resolve_hotel(value):
    """A hotel id or an Expedia hotel link -> the id, as text."""
    value = (value or "").strip()
    if _ID_RE.match(value):
        return str(int(value)) if int(value) else _refuse_hotel()
    if _is_link(value):
        url = _as_url(value)
        if not _host_is_expedia(url):
            raise ValueError("Must be an expedia.com link.")
        parsed = urlparse(url)
        match = _HOTEL_LINK_RE.search(unquote(parsed.path))
        if match:
            return str(int(match.group(1)))
        query = parse_qs(parsed.query)
        for name in ("hotelId", "selected", "pinnedPropertyId"):
            candidate = (query.get(name) or [""])[0]
            if _ID_RE.match(candidate) and int(candidate):
                return str(int(candidate))
        raise ValueError("Must be an Expedia hotel link "
                         "(https://www.expedia.com/<name>.h41245.Hotel-Information).")
    _refuse_hotel()


def _refuse_hotel():
    raise ValueError("Must be an Expedia hotel id (41245) or a hotel link "
                     "(https://www.expedia.com/<name>.h41245.Hotel-Information).")


def resolve_hotels(value):
    """A comma-separated list of hotel ids and links -> the ids, in the
    order given, each once. At most MAX_BULK_HOTELS."""
    parts = [part for part in _LIST_SPLIT_RE.split((value or "").strip()) if part.strip()]
    if not parts:
        _refuse_hotel()
    ids = []
    for part in parts:
        hotel = resolve_hotel(part)
        if hotel not in ids:
            ids.append(hotel)
    if len(ids) > MAX_BULK_HOTELS:
        raise ValueError(f"At most {MAX_BULK_HOTELS} hotels per call.")
    return ids


def resolve_activity(value):
    """An activity id or an Expedia things-to-do link -> the id, as text."""
    value = (value or "").strip()
    message = ("Must be an Expedia activity id (533318) or an activity link "
               "(https://www.expedia.com/things-to-do/<name>.a533318.activity-details).")
    if _ID_RE.match(value):
        if int(value):
            return str(int(value))
        raise ValueError(message)
    if _is_link(value):
        url = _as_url(value)
        if not _host_is_expedia(url):
            raise ValueError("Must be an expedia.com link.")
        match = _ACTIVITY_LINK_RE.search(unquote(urlparse(url).path))
        if match:
            return str(int(match.group(1)))
    raise ValueError(message)


def resolve_location(value):
    """A place name, a region id or an Expedia Hotel-Search link -> the region
    id (digits) or the place name. The site resolves a name by itself."""
    value = (value or "").strip()
    if not value:
        raise ValueError("Must be a place name (Paris, France), a region id (2008) or an Expedia Hotel-Search link.")
    if _ID_RE.match(value):
        return str(int(value))
    if _is_link(value) and ("/" in value or "?" in value):
        url = _as_url(value)
        if not _host_is_expedia(url):
            raise ValueError("Must be an expedia.com link.")
        query = parse_qs(urlparse(url).query)
        region = (query.get("regionId") or [""])[0]
        if _ID_RE.match(region):
            return str(int(region))
        name = " ".join(((query.get("destination") or [""])[0]).split())
        if name:
            return name[:120]
        raise ValueError("The link names no destination: use a Hotel-Search link "
                         "(https://www.expedia.com/Hotel-Search?destination=Paris&regionId=2734).")
    if len(value) > 120:
        raise ValueError("Longer than 120 characters.")
    return value


def is_region_id(location):
    return bool(_ID_RE.match(location or ""))


def hotel_link(hotel_id):
    """The link of a hotel's page that needs no name (the site redirects it to the named one)."""
    return f"{SITE}/h{hotel_id}.Hotel-Information"


def activity_link(activity_id):
    return f"{SITE}/things-to-do/activity.a{activity_id}.activity-details"


# ---- reviews: what the two review calls send -----------------------------------------

# sort -> the token of the hotel page's own review list (propertyInfo.reviewInfo) ...
HOTEL_PAGE_SORTS = {
    "recent": "NEWEST_TO_OLDEST",
    "relevant": "NEWEST_TO_OLDEST_BY_LANGUAGE",
    "highest": "HIGHEST_TO_LOWEST_RATED",
    "lowest": "LOWEST_TO_HIGHEST_RATED",
}
# ... and of the reviews dialog (productReviewDetails), hotels and activities alike.
_CORE = "urn:expediagroup:taxonomies:core:#"
DIALOG_SORTS = {
    "recent": _CORE + "e9f32feb-5946-4b19-a6f2-8206edc7a130",
    "relevant": _CORE + "bdb0015d-63cc-4f9f-be86-3f973867ba30",
    "highest": _CORE + "ca5a18bf-0d90-42b9-b81a-6f652de32ed0",
    "lowest": _CORE + "aa534828-5906-4b30-a16f-633958713d55",
}
SORTS = tuple(DIALOG_SORTS)
DEFAULT_SORT = "recent"

_TRIP = "urn:expediagroup:review_categories:trip_type:"
HOTEL_TRAVELER_TYPES = {
    "business": _TRIP + "business_travelers",
    "couples": _TRIP + "couples",
    "families": _TRIP + "families",
    "families_with_young_children": _TRIP + "families_with_young_children",
    "groups": _TRIP + "groups",
    "solo": _TRIP + "solo_travelers",
    "pet_owners": _TRIP + "travelers_with_pets",
}
_RECOMMENDED = "urn:expediagroup:review_categories:recommended_traveler_type:"
ACTIVITY_TRAVELER_TYPES = {
    "business": _RECOMMENDED + "business_travelers",
    "couples": _RECOMMENDED + "couples",
    "families": _RECOMMENDED + "families",
    "groups": _RECOMMENDED + "groups",
    "solo": _RECOMMENDED + "solo_travelers",
}
_VALUE = "urn:expe:taxo:review_category_values:"
RATINGS = {
    "excellent": _VALUE + "excellent",       # 10
    "good": _VALUE + "good",                 # 8
    "okay": _VALUE + "ok",                   # 6
    "poor": _VALUE + "disappointing",        # 4
    "terrible": _VALUE + "terrible",         # 2
}

# ---- hotels/search --------------------------------------------------------------------

SEARCH_SORTS = {
    "recommended": "RECOMMENDED",
    "guest_rating": "REVIEW",
    "stars": "PROPERTY_CLASS",
    "price_low": "PRICE_LOW_TO_HIGH",
    "price_high": "PRICE_HIGH_TO_LOW",
}
DEFAULT_SEARCH_SORT = "recommended"
MIN_GUEST_RATINGS = {"7": "35", "8": "40", "9": "45"}     # the page's "Good 7+", "Very good 8+", "Wonderful 9+"
STARS = {"1": "10", "2": "20", "3": "30", "4": "40", "5": "50"}
# The search's `lodging` tokens. Each was seen to narrow a destination to that kind (Las Vegas and
# Lake Tahoe, 2026-12-04; samples/own_property_types_*.json). A token the site does not know is
# ignored (the whole destination comes back), so only proven ones are offered.
PROPERTY_TYPES = {
    "hotel": "HOTEL",
    "resort": "HOTEL_RESORT",
    "motel": "MOTEL",
    "apart_hotel": "APART_HOTEL",
    "bed_and_breakfast": "BED_AND_BREAKFAST",
    "guest_house": "GUEST_HOUSE",
    "hostel": "HOSTEL",
    "lodge": "LODGE",
    "vacation_home": "VACATION_HOME",
    "villa": "VILLA",
    "cottage": "COTTAGE",
    "cabin": "CABIN",
    "chalet": "CHALET",
    "condo": "CONDO",
    "apartment": "APARTMENT",
}
