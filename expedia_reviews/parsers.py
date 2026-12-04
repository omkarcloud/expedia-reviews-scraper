"""GraphQL / JSON answers of www.expedia.com -> clean dicts for every
/expedia-reviews/* endpoint. Pure functions, no I/O.

Fixtures (expedia_reviews/fixtures/, raw answers of the package's own
requests, captured 2026-12-04 through a proxy exit; each is the list of
answers one POST returned; the exit's address in the site's tracking block
is blanked to 192.0.2.***):

  hotel_reviews_41245.json                 ReviewsQuery + ProductReviews, the 50 newest of a large hotel
  hotel_reviews_41245_search.json          ReviewsQuery with searchTerm "pool"
  hotel_reviews_137301848_sparse.json      the two for a hotel with three reviews
  hotel_reviews_137301848_past_end.json    its second page (no rows)
  hotel_reviews_108504866_no_reviews.json  an apartment nobody reviewed
  hotel_reviews_unknown.json               an id the site does not know (empty name, no rows)
  hotel_reviews_999999999_nameless.json    the same id later that day: still no name, now with 932 test reviews
  hotel_reviews_41245_filtered.json        ProductReviews (couples, poor + terrible, photos only) + PropertyDetailsQuery
  hotel_reviews_41245_filtered_past_end.json   a page past the last one
  hotel_reviews_unknown_filtered.json      the two for an unknown id
  hotel_details_41245.json                 PropertyDetailsQuery + ProductHeadline + ReviewSummary
  hotel_details_bulk.json                  the three for a three-review hotel, an unknown id and an unreviewed apartment
  activity_details_533318.json             ProductHeadline + ProductReviews + ReviewSummary of an activity
  activity_details_unknown.json            the three for an unknown activity id (the headline is the site's error)
  activity_reviews_533318.json             ProductReviews + ProductHeadline of an activity, the 50 newest
  activity_reviews_533318_terrible.json    with the "terrible" rating
  activity_reviews_533318_past_end.json    a page past the last one
  activity_reviews_unknown.json            the two for an unknown activity id
  search_las_vegas.json                    PropertySearchQuery, region 2008, the first 50
  search_las_vegas_stars.json              sorted by star class (the cards then carry it)
  search_las_vegas_filtered.json           guest rating 9+, 4 and 5 stars, resorts, best rated first
  search_las_vegas_past_end.json           row 500, past the last hotel
  search_las_vegas_villa.json              villas: vacation rentals, 7 counted and 50 listed, no paging block
  search_las_vegas_no_match.json           a kind the destination has none of (chalets)
  search_unknown_place.json                a name the site cannot place
  search_unknown_region.json               a region id the site does not know
  suggestions_bellagio.json                the search form's completion, hotels only
  suggestions_none.json                    a text with no suggestion
  regions_las_vegas.json                   the completion for a place name (regiontype 95): the Strip, the airport, the city …
  regions_las_vegas_strip.json             … for an area's name
  regions_london.json                      … for a name three cities carry (England, Ontario, Kentucky)
  regions_unknown.json                     … for a text that names no place

What the site writes and what comes out:
  * a score is text ("10/10 Excellent", "8.2/10 Very Good"): `rating` is the
    number, `rating_label` the word;
  * a date is "Dec 3, 2026" (the en_US site): ISO out;
  * "Stayed 2 nights in Nov 2026" -> stay_nights 2, stay_month "2026-11";
  * "Liked: Cleanliness, staff & service" -> liked ["Cleanliness", "Staff & service"];
  * a picture's link loses its resize query: the full picture;
  * a search card's lines end with its area; a vacation rental's start with
    what it is ("Entire home by Vrbo", "Sleeps 12 · 3 bedrooms · 3 bathrooms")
    -> `rental`, null on a hotel;
  * a rating left without a text has text null (the dialog writes "No
    written review provided" there), and so has a box a guest filled with
    nothing ("N/A", ".", "none").
"""
import json
import re
import unicodedata

from scraper_utils.dates import iso_date, year_month
from scraper_utils.text import clean, multiline, plain
from scraper_utils.values import as_dict, as_list, g, num, number, to_int_round as to_int
from expedia_reviews.refs import activity_link, hotel_link

NO_TEXT = "No written review provided"
# What a guest types into a text box to get past it: no review text.
_NOTHING_SAID = {"", "n/a", "na", "none", "null", "nil"}

_SCORE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*10\s*(.*)$")
_DATE_RE = re.compile(r"^[A-Z][a-z]{2}\.? [0-9]{1,2}, [0-9]{4}$")
_RESPONSE_RE = re.compile(r"^Response from (.*?) on ([A-Z][a-z]{2}\.? [0-9]{1,2}, [0-9]{4})$", re.S)
_STAY_RE = re.compile(r"^Stayed ([0-9]+) nights? in (.+)$")
_ATTENDED_RE = re.compile(r"^(?:Attended|Visited|Experienced) in (.+)$", re.I)
_COUNT_RE = re.compile(r"([0-9][0-9,]*)")
_AI_COUNT_RE = re.compile(r"\s*\(([0-9][0-9,]*) reviews?\)\s*$")
_HOTEL_PATH_RE = re.compile(r"^(https://[^/?#]+/[^?#]*\.h[0-9]+\.Hotel-Information)")


def _score(value):
    """'10/10 Excellent' -> (10, 'Excellent'); '8.2/10 Very Good' -> (8.2, 'Very Good'); '0/0' -> (None, None)."""
    match = _SCORE_RE.match(value or "")
    if not match:
        return None, None
    return number(match.group(1)), clean(match.group(2))


def _count(value):
    """'47,788 reviews' / 'Showing 425 reviews' -> 47788 / 425; None without a number."""
    match = _COUNT_RE.search(value or "")
    return int(match.group(1).replace(",", "")) if match else None


def _capital(value):
    value = clean(value)
    return value[:1].upper() + value[1:] if value else None


def _listed(value):
    """'Cleanliness, staff & service, amenities' -> each item, first letter upper-cased."""
    return [item for item in (_capital(part) for part in (value or "").split(",")) if item]


def _picture(link):
    """A picture's link without the resize the page asks for
    ('…/a.jpg?impolicy=resizecrop&rw=455' -> '…/a.jpg', the full picture)."""
    link = clean(link)
    return link.split("?", 1)[0] if link else None


def _sentiments(rows):
    """[{label: 'Liked: a, b'}, {label: 'Disliked: c'}] -> (['A', 'B'], ['C'])."""
    liked, disliked = [], []
    for row in as_list(rows):
        label = clean(g(row, "label")) or ""
        head, _, rest = label.partition(":")
        if head.strip().lower() == "liked":
            liked += _listed(rest)
        elif head.strip().lower() == "disliked":
            disliked += _listed(rest)
    return liked, disliked


def _stay(value):
    """'Stayed 2 nights in Nov 2026' -> (2, '2026-11'); (None, None) for anything else."""
    match = _STAY_RE.match(clean(value) or "")
    if not match:
        return None, None
    return int(match.group(1)), year_month(match.group(2))


def _said(text, lines=True):
    """A review's text or title as the guest wrote it; null for the dialog's
    own "No written review provided" and for a box filled with nothing
    ("N/A", ".", "none")."""
    text = multiline(text) if lines else clean(text)
    if text is None or text == NO_TEXT or text.strip(" .-_").lower() in _NOTHING_SAID:
        return None
    return text


def _owner_response(title, text, response_id=None):
    """A property's or supplier's answer to a review. The title is
    'Response from <who> on <date>'."""
    text = multiline(text)
    title = clean(title)
    if not text and not title:
        return None
    match = _RESPONSE_RE.match(title or "")
    return {"id": response_id or None,
            "responder": clean(match.group(1)) if match else None,
            "date": iso_date(match.group(2)) if match else None,
            "text": text}


def _traveler_types(values):
    """['Business traveler, traveled with family'] -> ['Business traveler', 'Traveled with family']."""
    out = []
    for value in as_list(values):
        for item in _listed(value):
            if item not in out:
                out.append(item)
    return out


# ---- a hotel's review summary --------------------------------------------------------------

def parse_review_summary(summary):
    """reviewInfo.summary -> the hotel's score, its count of reviews, the
    category scores and how many reviews gave each rating."""
    summary = as_dict(summary)
    total = to_int(g(summary, "totalCount", "raw"))
    rating = num(g(summary, "averageOverallRating", "raw"))
    categories = []
    for row in as_list(summary.get("reviewSummaryDetails")):
        value, _ = _score(g(row, "formattedRatingOutOfMax"))
        if clean(g(row, "label")):
            categories.append({"name": clean(row.get("label")), "rating": value})
    distribution = []
    for row in as_list(summary.get("ratingCounts")):
        label = clean(g(row, "description")) or ""
        distribution.append({"rating": to_int(g(row, "rating")),
                             "label": clean(label.partition("-")[2]) or None,
                             "count": to_int(g(row, "count", "raw")),
                             "percent": to_int(g(row, "percent"))})
    # under a text search totalCount is the count of matches (none, for a word no review has): the
    # counts per rating stay the hotel's own and say whether it has a score
    reviewed = total or any(row["count"] for row in distribution)
    return {"rating": number(round(rating, 1)) if rating and reviewed else None,
            "rating_label": clean(summary.get("superlative")) if reviewed else None,
            "total_count": total or 0,
            "categories": categories,
            "rating_distribution": distribution}


# ---- hotel reviews ------------------------------------------------------------------------

def _hotel_review(row):
    """One review of the hotel page's own list (propertyInfo.reviewInfo.reviews)."""
    rating, label = _score(g(row, "reviewScoreWithDescription", "value"))
    liked, disliked = _sentiments(row.get("themes"))
    nights, month = _stay(row.get("stayDuration"))
    helpful = next((g(section, "primaryDisplayString") for section in as_list(row.get("reviewInteractionSections"))
                    if g(section, "reviewInteractionType") == "HELPFUL_REVIEW"), None)
    response = next((_owner_response(g(item, "header", "text"), g(item, "response"), g(item, "id"))
                     for item in as_list(row.get("managementResponses"))), None)
    language = clean(row.get("locale"))
    return {
        "id": row.get("id"),
        "title": _said(row.get("title"), lines=False),
        "text": _said(row.get("text")),
        "rating": rating,
        "rating_label": label or clean(row.get("superlative")),
        "date": iso_date(row.get("submissionTimeLocalized")),
        "author_name": clean(g(row, "reviewAuthorAttribution", "text")),
        "traveler_types": _traveler_types(row.get("travelers")),
        "stay_nights": nights,
        "stay_month": month,
        "liked": liked,
        "disliked": disliked,
        "photos": [{"link": _picture(photo.get("url")), "description": clean(photo.get("description"))}
                   for photo in as_list(row.get("photos")) if g(photo, "url")],
        "owner_response": response,
        "helpful_votes": to_int(helpful),
        "language": language.replace("_", "-") if language else None,
        "source": clean(row.get("brandType")) or clean(g(row, "propertyReviewSource", "text", "value")),
        "is_verified": clean(row.get("disclaimer")) == "Verified review",
    }


def _dialog_parts(row):
    """What a reviews-dialog row writes as loose texts -> (score, label,
    author, date, the other texts in order)."""
    summary = as_dict(row.get("summary"))
    rating, label = _score(summary.get("primary"))
    date, others = None, []
    texts = [clean(g(message, "text")) for message in as_list(summary.get("supportingMessages"))]
    texts += [clean(g(message, "text")) for message in as_list(row.get("supportingMessages"))]
    for text in texts:
        if not text:
            continue
        if _DATE_RE.match(text):
            date = date or iso_date(text)
        else:
            others.append(text)
    return rating, label, clean(summary.get("secondary")), date, others


def _dialog_text(row):
    return _said(g(row, "review", "text"))


def _dialog_photos(row):
    photos = []
    for asset in as_list(g(row, "review", "mediaAssets")):
        link = g(asset, "image", "url") or g(asset, "lowResImage", "url")
        if link:
            photos.append({"link": _picture(link), "description": clean(g(asset, "image", "description"))})
    return photos


def _dialog_response(row):
    return next((_owner_response(g(item, "title"), g(item, "text")) for item in as_list(row.get("managementResponses"))), None)


def _is_verified(row):
    title = clean(g(row, "popupDisclaimer", "title", "text")) or ""
    return title.lower().startswith("verified")


def _hotel_dialog_review(row):
    """One review of the reviews dialog (productReviewDetails) in the shape
    of _hotel_review: the dialog has no vote count, language or source."""
    rating, label, author, date, others = _dialog_parts(row)
    liked, disliked = _sentiments(row.get("sentiments"))
    nights, month = _stay(g(row, "tripSummary", "text"))
    return {
        "id": row.get("id"),
        "title": _said(g(row, "review", "title"), lines=False),
        "text": _dialog_text(row),
        "rating": rating,
        "rating_label": label,
        "date": date,
        "author_name": author,
        "traveler_types": _traveler_types(others),
        "stay_nights": nights,
        "stay_month": month,
        "liked": liked,
        "disliked": disliked,
        "photos": _dialog_photos(row),
        "owner_response": _dialog_response(row),
        "helpful_votes": None,
        "language": None,
        "source": None,
        "is_verified": _is_verified(row),
    }


def dialog_total(dialog):
    """How many reviews the dialog says it shows ("Showing 425 reviews",
    hotels only; it follows the filters). None when it does not say."""
    for pair in as_list(as_dict(dialog).get("tnlFields")):
        if str(g(pair, "key") or "").endswith("totalReviewsCountLabel"):
            try:
                return _count(json.loads(pair.get("value") or "{}").get("text"))
            except (ValueError, AttributeError):
                return None
    return None


def dialog_has_next(dialog):
    """Does the dialog offer more reviews after this page (its "More reviews" button)?"""
    return bool(g(dialog, "reviews", "pagination", "button", "primary"))


def parse_hotel_reviews(info, dialog=None):
    """propertyInfo of ReviewsQuery (+ the same page of the reviews dialog)
    -> {hotel, summary, reviews, total_count}; None for an unknown hotel:
    the site answers one with an empty name (and, for its own test record
    999999999, with rows all the same).

    The page's own list carries the language, the vote count and the source
    of a review; the dialog carries who the guest traveled with on far more
    rows. Rows the two share (by id) take the dialog's traveler types."""
    info = as_dict(info)
    name = clean(g(info, "summary", "name"))
    review_info = as_dict(info.get("reviewInfo"))
    rows = [row for row in as_list(review_info.get("reviews")) if g(row, "id")]
    if not name:
        return None
    reviews = [_hotel_review(row) for row in rows]
    by_id = {g(row, "id"): row for row in as_list(g(dialog, "reviews", "details"))}
    for review in reviews:
        other = by_id.get(review["id"])
        if other is not None and not review["traveler_types"]:
            review["traveler_types"] = _hotel_dialog_review(other)["traveler_types"]
    summary = parse_review_summary(review_info.get("summary"))
    return {"hotel": {"id": str(info.get("id") or "") or None, "name": name},
            "summary": summary,
            "reviews": reviews,
            "total_count": summary["total_count"]}


def parse_hotel_dialog(dialog):
    """productReviewDetails of a hotel -> {reviews, total_count, has_next}.
    `total_count` follows the filters."""
    rows = [row for row in as_list(g(dialog, "reviews", "details")) if g(row, "id")]
    return {"reviews": [_hotel_dialog_review(row) for row in rows],
            "total_count": dialog_total(dialog),
            "has_next": dialog_has_next(dialog)}


# ---- hotel details ------------------------------------------------------------------------

def _structured(headline):
    """productHeadline.seoStructuredData (schema.org JSON as text) -> a dict."""
    try:
        data = json.loads(g(headline, "seoStructuredData") or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def parse_ai_summary(summary):
    """productReviewSummary -> the summary the site writes from the reviews
    with AI: [{title, points: [{text, review_count}]}]; [] when it has none."""
    out = []
    for block in as_list(as_dict(summary).get("summary")):
        points = []
        for item in as_list(g(block, "content", "list", "listItems")):
            text = clean(g(item, "text"))
            if not text:
                continue
            match = _AI_COUNT_RE.search(text)
            points.append({"text": _AI_COUNT_RE.sub("", text) if match else text,
                           "review_count": int(match.group(1).replace(",", "")) if match else None})
        if points:
            out.append({"title": clean(g(block, "content", "title", "text")), "points": points})
    return out


def parse_hotel_details(info, headline=None, ai_summary=None):
    """propertyInfo of PropertyDetailsQuery, productHeadline and
    productReviewSummary -> one hotel; None for an unknown hotel."""
    info, headline = as_dict(info), as_dict(headline)
    summary = as_dict(info.get("summary"))
    seo = _structured(headline)
    name = clean(summary.get("name")) or clean(headline.get("primary")) or clean(seo.get("name"))
    if not name:
        return None
    hotel_id = str(info.get("id") or summary.get("id") or seo.get("identifier") or "") or None
    address, seo_address = as_dict(g(summary, "location", "address")), as_dict(seo.get("address"))
    star = num(g(summary, "overview", "propertyRating", "rating"))
    if star is None:
        star = num(g(seo, "starRating", "ratingValue"))
    latitude = num(g(summary, "location", "coordinates", "latitude"))
    longitude = num(g(summary, "location", "coordinates", "longitude"))
    if latitude is None or longitude is None:
        latitude, longitude = num(seo.get("latitude")), num(seo.get("longitude"))
    return {
        "id": hotel_id,
        "name": name,
        "link": hotel_link(hotel_id) if hotel_id else None,
        "property_type": clean(seo.get("@type")),
        "star_rating": number(star) or None,
        "address": {
            "full": clean(address.get("addressLine")),
            "street": clean(address.get("firstAddressLine")) or clean(seo_address.get("streetAddress")),
            "city": clean(address.get("city")) or clean(seo_address.get("addressLocality")),
            "region": clean(address.get("province")) or clean(seo_address.get("addressRegion")),
            "postal_code": clean(seo_address.get("postalCode")),
            "country_code": clean(address.get("countryCode")) or clean(seo_address.get("addressCountry")),
        },
        "coordinates": {"latitude": latitude, "longitude": longitude} if latitude is not None and longitude is not None else None,
        "reviews": parse_review_summary(g(info, "reviewInfo", "summary")),
        "ai_summary": parse_ai_summary(ai_summary),
    }


# ---- activities ---------------------------------------------------------------------------

def _activity_review(row):
    """One review of an activity (the reviews dialog). An activity's rows
    carry no word for the score and no verified mark of their own (the
    dialog's header counts them all as verified)."""
    rating, _, author, date, others = _dialog_parts(row)
    liked, disliked = _sentiments(row.get("sentiments"))
    recommended, source, country = [], None, None
    for text in others:
        low = text.lower()
        if low.startswith("recommends it for "):
            recommended = [_capital(part) for part in re.split(r",\s*|\s+and\s+", text[len("recommends it for "):]) if part.strip()]
        elif low.startswith("reviewed on "):
            source = clean(text[len("reviewed on "):])
        else:
            country = text
    attended = _ATTENDED_RE.match(clean(g(row, "tripSummary", "text")) or "")
    return {
        "id": row.get("id"),
        "title": _said(g(row, "review", "title"), lines=False),
        "text": _dialog_text(row),
        "rating": rating,
        "date": date,
        "author_name": author,
        "author_country": country,
        "recommended_for": recommended,
        "attended_month": year_month(attended.group(1)) if attended else None,
        "liked": liked,
        "disliked": disliked,
        "photos": _dialog_photos(row),
        "owner_response": _dialog_response(row),
        "source": source,
    }


def parse_dialog_summary(dialog):
    """The dialog's own header -> the score, its word, the count of verified
    reviews and the category scores."""
    dialog = as_dict(dialog)
    rating, label = _score(g(dialog, "summary", "primary"))
    total = _count(g(dialog, "disclaimer", "title", "text")) or 0
    categories = []
    for row in as_list(g(dialog, "categories", "reviewCategory", "categories")):
        if clean(g(row, "categoryType", "text")):
            categories.append({"name": clean(g(row, "categoryType", "text")), "rating": number(g(row, "categoryScore", "text"))})
    return {"rating": rating if total else None,
            "rating_label": (label or clean(g(dialog, "summary", "superlative", "text"))) if total else None,
            "total_count": total,
            "categories": categories}


def parse_activity_reviews(dialog):
    """productReviewDetails of an activity -> {summary, reviews, has_next}.
    The summary's count is of all its reviews, whatever the filters."""
    rows = [row for row in as_list(g(dialog, "reviews", "details")) if g(row, "id")]
    return {"summary": parse_dialog_summary(dialog),
            "reviews": [_activity_review(row) for row in rows],
            "has_next": dialog_has_next(dialog)}


def parse_activity_details(activity_id, headline, dialog, ai_summary=None):
    """productHeadline, productReviewDetails and productReviewSummary of an
    activity -> one activity; None for an unknown one (an empty headline)."""
    headline = as_dict(headline)
    name = clean(headline.get("primary")) or clean(_structured(headline).get("name"))
    if not name:
        return None
    supplier = next((clean(g(message, "text")) for message in as_list(headline.get("supportingMessages"))
                     if (clean(g(message, "text")) or "").lower().startswith("by ")), None)
    return {
        "id": str(activity_id),
        "name": name,
        "link": activity_link(activity_id),
        "supplier": supplier[3:].strip() if supplier else None,
        "reviews": parse_dialog_summary(dialog),
        "ai_summary": parse_ai_summary(ai_summary),
    }


# ---- the destination search -----------------------------------------------------------------

def _card_texts(node):
    """Every text of a card's review summary, in order."""
    out = []
    if isinstance(node, dict):
        if isinstance(node.get("text"), str):
            out.append(node["text"])
        for key, value in node.items():
            if key != "text":
                out += _card_texts(value)
    elif isinstance(node, list):
        for value in node:
            out += _card_texts(value)
    return out


_SLEEPS_RE = re.compile(r"Sleeps\s*(\d+)")
_BEDROOMS_RE = re.compile(r"([\d.]+)\s*bedrooms?")
_BATHROOMS_RE = re.compile(r"([\d.]+)\s*bathrooms?")


def _rental(messages):
    """A vacation rental's card says what it is before its area: 'Entire
    home by Vrbo', 'Sleeps 12 · 3 bedrooms · 2.5 bathrooms'. A hotel's card
    says neither -> None."""
    kind = next((text for text in messages if not text.startswith("Sleeps")), None)
    size = next((text for text in messages if text.startswith("Sleeps")), None)
    if not (kind or size):
        return None
    kind, _, lister = (kind or "").partition(" by ")

    def found(pattern):
        match = pattern.search(size or "")
        return number(match.group(1)) if match else None
    return {"type": kind or None, "listed_by": lister or None, "sleeps": found(_SLEEPS_RE),
            "bedrooms": found(_BEDROOMS_RE), "bathrooms": found(_BATHROOMS_RE)}


def _card(card, positions):
    heading = as_dict(card.get("headingSection"))
    review = next((section.get("reviewSummary") for section in as_list(card.get("summarySections"))
                   if g(section, "reviewSummary")), None) or {}
    rating = number(g(review, "graphic", "text"))
    count = next((_count(text) for text in _card_texts(review.get("subtexts")) if "review" in text.lower()), None)
    link = g(card, "cardLink", "resource", "value") or ""
    path = _HOTEL_PATH_RE.match(link)
    hotel_id = str(card.get("id") or "")
    position = positions.get(hotel_id)
    # the card's lines: what a rental is and sleeps (rentals only), then the area
    messages = [text for text in (clean(g(message, "text")) for message in as_list(heading.get("messages"))) if text]
    return {
        "id": hotel_id or None,
        "name": plain(heading.get("heading")),       # a rental's name may carry a "<br>"
        "link": path.group(1) if path else (hotel_link(hotel_id) if hotel_id else None),
        "neighborhood": messages[-1] if messages else None,
        "star_rating": number(g(heading, "productRating", "rating")) or None,
        "rating": rating,
        "rating_label": clean(g(review, "title", "shoppingProductTitle", "text")) if rating is not None else None,
        "review_count": count if count is not None else (0 if rating is None else None),
        "coordinates": position,
        "rental": _rental(messages[:-1]),
        "images": [{"link": _picture(g(item, "media", "url")), "description": clean(g(item, "media", "description"))}
                   for item in as_list(g(card, "mediaSection", "gallery", "media")) if g(item, "media", "url")],
    }


def parse_hotel_search(search):
    """propertySearch -> {location, hotels, total_count, has_next}. The
    listings mix in adverts and banners: only hotel cards are kept.
    `location` is how the site placed the destination: a name it could not
    place has no id, an id it does not know has no name. `has_next` is None
    when the answer carries no paging block at all (the site leaves it out
    on a last page, and on every page of a list of vacation rentals)."""
    search = as_dict(search)
    positions = {}
    for marker in as_list(g(search, "dynamicMap", "map", "markers")):
        latitude, longitude = num(g(marker, "markerPosition", "latitude")), num(g(marker, "markerPosition", "longitude"))
        if g(marker, "id") and latitude is not None and longitude is not None:
            positions[str(marker["id"])] = {"latitude": latitude, "longitude": longitude}
    hotels, seen = [], set()
    for card in as_list(search.get("propertySearchListings")):
        if g(card, "__typename") != "LodgingCard" or not g(card, "id") or str(card["id"]) in seen:
            continue
        seen.add(str(card["id"]))
        hotels.append(_card(card, positions))
    destination = as_dict(g(search, "criteria", "primary", "destination"))
    region_id, region_name = clean(str(destination.get("regionId") or "")), clean(destination.get("regionName"))
    return {"location": {"id": region_id, "name": region_name},
            "hotels": hotels,
            "total_count": to_int(g(search, "summary", "matchedPropertiesSize")) or 0,
            "has_next": bool(g(search, "pagination", "subSets", "nextSubSet")) if search.get("pagination") else None}


# ---- suggestions --------------------------------------------------------------------------

def parse_suggestions(data, limit=None):
    """The search form's completion -> the hotels it names, best first."""
    out = []
    for row in as_list(as_dict(data).get("sr")):
        hotel_id = clean(str(g(row, "hotelId") or ""))
        if g(row, "type") != "HOTEL" or not hotel_id:
            continue
        latitude, longitude = num(g(row, "coordinates", "lat")), num(g(row, "coordinates", "long"))
        out.append({
            "id": hotel_id,
            "name": clean(g(row, "regionNames", "shortName")),
            "full_name": clean(g(row, "regionNames", "fullName")),
            "link": hotel_link(hotel_id),
            "address": {"street": clean(g(row, "hotelAddress", "street")),
                        "city": clean(g(row, "hotelAddress", "city")),
                        "region": clean(g(row, "hotelAddress", "province")),
                        "country_code": clean(g(row, "hierarchyInfo", "country", "isoCode3"))},
            "coordinates": {"latitude": latitude, "longitude": longitude} if latitude is not None and longitude is not None else None,
            "city_region_id": clean(str(g(row, "cityId") or "")),
            "airport_code": clean(g(row, "hierarchyInfo", "airport", "airportCode")),
        })
    return out[:limit] if limit else out


# A completion row's kind -> its place when several rows carry the name that was typed: the city first,
# an airport and the site's group of a city's airports (METROCODE) last.
REGION_RANKS = {"CITY": 0, "MULTICITY": 1, "NEIGHBORHOOD": 2, "MULTIREGION": 3, "PROVINCE_STATE": 3, "COUNTRY": 3,
                "CONTINENT": 3, "POI": 4, "TRAIN_STATION": 5, "METRO_STATION": 5, "METROCODE": 8, "AIRPORT": 9}
OTHER_REGION_RANK = 6


def _place_words(text):
    """Text -> its words for a comparison: no accents, no case, single spaces."""
    text = unicodedata.normalize("NFKD", clean(text) or "")
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).lower().split())


def pick_region(query, data):
    """The search form's completion for a place name -> the region id of
    the place a person means by it, or None.

    The rows that count are those named as typed (the text before its first
    comma): "Las Vegas" is the city, not the Strip, and "Las Vegas Strip" is
    the Strip. Among them a city comes first and an airport last; the words
    after a comma ("Las Vegas, New Mexico", "London, Ontario") pick, among
    rows of one kind, the one whose full name holds them. Why: the search
    reads a bare name by itself and took an airport for Las Vegas, and the
    group of a city's airports for London, Chicago and Orlando (2026-12-04),
    while the completion lists the city on every one of them. None: no row
    is named so, and the search reads the name itself."""
    parts = [_place_words(part) for part in (query or "").split(",")]
    name, details = parts[0], [part for part in parts[1:] if part]
    best = None
    for position, row in enumerate(as_list(as_dict(data).get("sr"))):
        region = clean(str(g(row, "gaiaId") or ""))
        if not name or not region.isdigit() or g(row, "type") == "HOTEL":
            continue
        full = _place_words(g(row, "regionNames", "fullName"))
        short = _place_words(g(row, "regionNames", "shortName"))
        if name not in (short, short.split(",")[0].strip(), full.split(",")[0].strip()):
            continue
        rank = (REGION_RANKS.get(g(row, "type"), OTHER_REGION_RANK), 0 if all(d in full for d in details) else 1, position)
        if best is None or rank < best[0]:
            best = (rank, region)
    return best[1] if best else None
