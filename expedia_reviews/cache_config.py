"""Cache TTL per /expedia-reviews/* endpoint (cache.py, keyed on the
validated params).
"""
from datetime import timedelta

# A hotel's name and place for a text: hotels open and close rarely.
SUGGESTIONS_CACHE = timedelta(days=7)
# The region a place name means (api._destination): a place keeps its id.
REGION_CACHE = timedelta(days=7)
# One row per (location, filters, sort, page): the list reorders with prices
# and availability, the scores and review counts on its cards move slowly.
SEARCH_CACHE = timedelta(hours=6)
# A hotel's or activity's score, counts and AI summary: a busy hotel gets
# dozens of reviews a day, each moving the counts by one.
DETAILS_CACHE = timedelta(hours=12)
# One row per (hotel or activity, filters, sort, page): "recent" is only
# useful fresh, and a busy hotel's first page changes within the hour.
REVIEWS_CACHE = timedelta(hours=1)
