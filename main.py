"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from expedia_reviews import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # Caesars Palace's newest guest reviews, 50 per page, with its rating summary and category scores
    save("hotels_reviews.json", run(schemas.HotelReviewsSchema, api.hotel_reviews, hotel='41245'))

    # hotels named like "bellagio", each with its id, address and coordinates
    save("hotels_suggestions.json", run(schemas.HotelSuggestionsSchema, api.hotel_suggestions, query='bellagio'))

    # Las Vegas hotels, 50 per page: guest rating, review count, area, coordinates and photos
    save("hotels_search.json", run(schemas.HotelSearchSchema, api.hotel_search, location='Las Vegas'))
