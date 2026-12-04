"""The GraphQL operations /expedia-reviews/* sends to www.expedia.com/graphql,
each as the body the site's own pages post: an operation name, the query
text and its variables. The site takes the full query text (no persisted
hash), and one POST may carry a list of operations.

The pages keep paging, sort and filters in LISTS of {id, value} inside the
search criteria: `counts`, `selections`, `booleans`.

  ReviewsQuery          the hotel page's own review list (propertyInfo.reviewInfo):
                        counts startIndex / size, selection sortBy, searchTerm
  PropertyDetailsQuery  the same field with the hotel's name, address, coordinates
                        and star class, without review rows
  ProductReviews        the reviews dialog (productReviewDetails), hotels and
                        activities: counts pageIndex / size, selections sortBy,
                        travelerType, guestRating (one row per value), reviewsWithPhotos
  ProductHeadline       a hotel's or activity's name and its schema.org data
  ReviewSummary         the "what guests liked" summary the site writes with AI
  PropertySearchQuery   the hotels of a destination: counts resultsStartingIndex /
                        resultsSize, selections sort, guestRating, star, lodging
"""
import uuid
from datetime import date, timedelta

from expedia_reviews.refs import is_region_id

HOTEL = "PROPERTY_ID"
ACTIVITY = "ACTIVITY_ID"

_REVIEW_SUMMARY_FIELDS = """
      summary {
        totalCount { raw formatted }
        averageOverallRating { raw formatted }
        superlative
        reviewSummaryDetails { label ratingPercentage formattedRatingOutOfMax }
        ratingCounts { rating percent description count { raw formatted } }
        propertyReviewCountDetails { shortDescription }
        reviewDisclaimer
      }"""

REVIEWS_QUERY = """query ReviewsQuery($context: ContextInput!, $propertyId: String!, $searchCriteria: PropertySearchCriteriaInput!) {
  propertyInfo(propertyId: $propertyId, context: $context) {
    id
    summary { name }
    reviewInfo(searchCriteria: $searchCriteria) {""" + _REVIEW_SUMMARY_FIELDS + """
      reviews {
        id superlative locale title brandType disclaimer text submissionTimeLocalized stayDuration
        reviewScoreWithDescription { label value }
        reviewAuthorAttribution { text }
        travelers
        themes { label icon { id } }
        reviewInteractionSections { primaryDisplayString reviewInteractionType }
        managementResponses { id header { text } response }
        photos { url description }
        propertyReviewSource { text { value } }
        translationInfo { targetLocale }
        reviewRegion { id }
      }
    }
  }
}"""

DETAILS_QUERY = """query PropertyDetailsQuery($context: ContextInput!, $propertyId: String!, $searchCriteria: PropertySearchCriteriaInput!) {
  propertyInfo(propertyId: $propertyId, context: $context) {
    id
    summary {
      id
      name
      telesalesPhoneNumber
      location { address { addressLine city province countryCode firstAddressLine secondAddressLine } coordinates { latitude longitude } }
      overview { propertyRating { rating accessibility } }
    }
    reviewInfo(searchCriteria: $searchCriteria) {""" + _REVIEW_SUMMARY_FIELDS + """
    }
  }
}"""

PRODUCT_REVIEWS_QUERY = """query ProductReviews($productIdentifier: ProductIdentifierInput!, $context: ContextInput!) {
  productReviewDetails(productIdentifier: $productIdentifier, context: $context) {
    tnlFields { key value }
    summary { primary accessibilityLabel overallRating { text accessibility } superlative { text } }
    disclaimer { title { text } }
    categories { reviewCategory { categories { accessibility categoryScore { text } categoryType { text } } } }
    reviews {
      noResultsMessage { ... on UIMessagingCard { primary secondaries } }
      pagination { button { primary } }
      details {
        id
        review {
          text
          title
          highlightedText { text }
          mediaAssets { ... on ProductImageInfo { image { url description } lowResImage { url } } }
        }
        summary { primary secondary accessibilityLabel supportingMessages { ... on EGDSPlainText { text } ... on EGDSStylizedText { text } } }
        supportingMessages { text }
        sentiments { label icon { id } }
        managementResponses { text title }
        tripSummary { ... on EGDSPlainText { text } }
        popupDisclaimer { title { text } }
        translationInfo { __typename }
      }
    }
  }
}"""

HEADLINE_QUERY = """query ProductHeadline($productIdentifier: ProductIdentifierInput!, $context: ContextInput!) {
  productHeadline(productIdentifier: $productIdentifier, context: $context) {
    primary
    supportingMessages { ... on EGDSPlainText { text } }
    seoStructuredData
  }
}"""

AI_SUMMARY_QUERY = """query ReviewSummary($productIdentifier: ProductIdentifierInput!, $context: ContextInput!) {
  productReviewSummary(productIdentifier: $productIdentifier, context: $context) {
    accessibilityHeader
    summary { content { title { text } list { listItems { text } } } }
    disclaimer { text }
  }
}"""

SEARCH_QUERY = """query PropertySearchQuery($context: ContextInput!, $criteria: PropertySearchCriteriaInput!) {
  propertySearch(context: $context, criteria: $criteria) {
    summary { matchedPropertiesSize resultsHeading }
    pagination { paginationLabel subSets { nextSubSet { size startingIndex } } }
    criteria { primary { destination { regionId regionName } } }
    propertySearchListings {
      __typename
      ... on LodgingCard {
        id
        headingSection {
          heading
          productRating { rating accessibility }
          messages { __typename ... on EGDSPlainText { text } ... on EGDSStylizedText { text } ... on EGDSParagraph { text } }
        }
        summarySections {
          ... on LodgingCardProductSummarySection {
            reviewSummary { graphic { ... on EGDSStandardBadge { text accessibility } } title { shoppingProductTitle { ... on EGDSStylizedText { text accessibility } } } subtexts { ... on ShoppingProductContentStylizedTexts { shoppingProductTitle { ... on EGDSStylizedText { text accessibility } } } ... on ProductTextInfoSection { title { text } accessibilityText } } }
          }
        }
        cardLink { resource { value } }
        mediaSection { gallery { media { ... on LodgingMediaItem { id media { ... on Image { url description } } } } } }
      }
    }
    dynamicMap { map { markers { ... on EGDSMapFeature { id markerPosition { latitude longitude } } } } }
  }
}"""


def context():
    """What every operation says about the visitor: www.expedia.com in US
    English, signed out, with a device id of its own (the site takes a new
    one on every call)."""
    return {"siteId": 1, "locale": "en_US", "eapid": 0, "tpid": 1, "currency": "USD",
            "device": {"type": "DESKTOP"},
            "identity": {"duaid": str(uuid.uuid4()), "authState": "ANONYMOUS"},
            "privacyTrackingState": "CAN_TRACK"}


def _operation(name, query, variables):
    return {"operationName": name, "variables": variables, "query": query}


def _pairs(mapping):
    return [{"id": name, "value": value} for name, value in mapping]


def _day(day):
    return {"day": day.day, "month": day.month, "year": day.year}


# ---- the hotel page's review list ------------------------------------------------------

def _hotel_criteria(start, size, sort, search=None):
    selections = [("sortBy", sort)]
    if search:
        selections.append(("searchTerm", search))
    return {"primary": {"dateRange": None, "destination": {"regionId": None}, "rooms": [{"adults": 2}]},
            "secondary": {"booleans": _pairs([("includeRecentReviews", False), ("includeRatingsOnlyReviews", True)]),
                          "counts": _pairs([("startIndex", start), ("size", size)]),
                          "selections": _pairs(selections)}}


def hotel_reviews(hotel_id, start, size, sort, search=None):
    """`size` reviews of a hotel from row `start`, in the page's `sort`
    token (refs.HOTEL_PAGE_SORTS), ratings without a text included."""
    return _operation("ReviewsQuery", REVIEWS_QUERY,
                      {"context": context(), "propertyId": hotel_id,
                       "searchCriteria": _hotel_criteria(start, size, sort, search)})


def hotel_details(hotel_id):
    """A hotel's name, address, coordinates, star class and review summary (no review rows)."""
    return _operation("PropertyDetailsQuery", DETAILS_QUERY,
                      {"context": context(), "propertyId": hotel_id,
                       "searchCriteria": _hotel_criteria(0, 1, "NEWEST_TO_OLDEST")})


# ---- the product operations (reviews dialog, headline, AI summary) ------------------------

def _product(kind, product_id, counts=(), selections=()):
    """The productIdentifier of a hotel or an activity. The activity one
    needs a date range (any, a past one too): today and two weeks on, as the
    activity page sends."""
    today = date.today()
    if kind == ACTIVITY:
        criteria = {"activity": {
            "primary": {"dateRange": {"startDate": _day(today), "endDate": _day(today + timedelta(days=14))},
                        "destination": {"regionName": None, "regionId": None}},
            "secondary": {"selections": _pairs(selections), "counts": _pairs(counts)}}}
        return {"id": product_id, "type": ACTIVITY, "travelSearchCriteria": criteria}
    checkin = today + timedelta(days=30)
    criteria = {"property": {
        "primary": {"dateRange": {"checkInDate": _day(checkin), "checkOutDate": _day(checkin + timedelta(days=2))},
                    "destination": {"regionName": None, "regionId": None, "coordinates": None,
                                    "pinnedPropertyId": None, "propertyIds": None, "mapBounds": None},
                    "rooms": [{"adults": 2, "children": []}]},
        "secondary": {"counts": _pairs(counts), "booleans": [],
                      "selections": _pairs((("privacyTrackingState", "CAN_TRACK"), ("sort", "RECOMMENDED")) + tuple(selections)),
                      "ranges": []}}}
    return {"id": product_id, "type": HOTEL, "travelSearchCriteria": criteria,
            "shoppingContext": {"multiItem": None, "queryTriggeredBy": "OTHER"}}


def product_reviews(kind, product_id, page_index, size, sort=None, traveler_type=None, ratings=(),
                    with_photos=False, search=None):
    """One page of the reviews dialog. `sort`, `traveler_type` and `ratings`
    are the site's own tokens (refs.DIALOG_SORTS, *_TRAVELER_TYPES, RATINGS);
    several ratings are one selection row each."""
    selections = [("sortBy", sort or ""), ("searchTerm", search or ""), ("travelerType", traveler_type or "")]
    selections += [("guestRating", rating) for rating in ratings]
    if with_photos:
        selections.append(("reviewsWithPhotos", "true"))
    counts = (("pageIndex", page_index), ("size", size))
    return _operation("ProductReviews", PRODUCT_REVIEWS_QUERY,
                      {"productIdentifier": _product(kind, product_id, counts, selections), "context": context()})


def headline(kind, product_id):
    return _operation("ProductHeadline", HEADLINE_QUERY,
                      {"productIdentifier": _product(kind, product_id), "context": context()})


def ai_summary(kind, product_id):
    return _operation("ReviewSummary", AI_SUMMARY_QUERY,
                      {"productIdentifier": _product(kind, product_id), "context": context()})


# ---- the destination search -------------------------------------------------------------

def hotel_search(location, start, size, sort, guest_rating=None, stars=(), property_types=()):
    """`size` hotels of a destination from row `start`. `location` is a
    region id (digits) or a place name; the filters are the site's own
    tokens (refs.SEARCH_SORTS, MIN_GUEST_RATINGS, STARS, PROPERTY_TYPES)."""
    destination = {"regionId": location} if is_region_id(location) else {"regionName": location}
    selections = [("sort", sort)]
    if guest_rating:
        selections.append(("guestRating", guest_rating))
    selections += [("star", star) for star in stars]
    selections += [("lodging", kind) for kind in property_types]
    criteria = {"primary": {"dateRange": None, "destination": destination, "rooms": [{"adults": 2, "children": []}]},
                "secondary": {"booleans": [], "ranges": [],
                              "counts": _pairs([("resultsStartingIndex", start), ("resultsSize", size)]),
                              "selections": _pairs(selections)}}
    return _operation("PropertySearchQuery", SEARCH_QUERY, {"context": context(), "criteria": criteria})
