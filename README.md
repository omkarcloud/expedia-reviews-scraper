# 🚀 Expedia Reviews Scraper

Expedia Reviews Scraper is a **free and open-source** scraper that gets you **unlimited** detailed Expedia reviews data for free.

## ✨ What Can I Get?

- ⭐ **Guest reviews of Expedia's 3.6 million hotels & vacation rentals** — rating, text, liked & disliked, traveler type, nights stayed, photos, verified badge & the hotel's reply
- 🔎 **17,000+ reviews on Caesars Palace alone** — newest, most relevant, highest or lowest first, filtered by traveler type, rating, photos or any word
- 🏨 **Full hotel profiles, 20 per call** — address, coordinates, star class, rating breakdown, category scores & an AI summary of what guests liked, plus up to 500 hotels per city
- 🎟️ **Activity reviews too — 6,200+ on the High Roller alone** — tours, shows & attractions: rating, text, who it suits, visit month, reviewer country & supplier

## 🏨 Example: A Full Page of Expedia Hotel Reviews

```json
{
  "count": 17181,
  "per_page": 50,
  "total_pages": 200,
  "hotel": { "id": "41245", "name": "Caesars Palace Hotel & Casino - A Caesars Rewards Destination", "link": "https://www.expedia.com/h41245.Hotel-Information" },
  "summary": {
    "rating": 8.2,
    "rating_label": "Very Good",
    "categories": [{ "name": "Cleanliness", "rating": 8.8 }, { "name": "Staff & service", "rating": 8.2 }],
    "rating_distribution": [{ "rating": 10, "label": "Excellent", "count": 9542, "percent": 56 }]
  },
  "reviews": [
    {
      "id": "6af5571ca177107ff6805962",
      "rating": 10,
      "rating_label": "Excellent",
      "text": "Excellent hotel and restaurants on site with awesome shopping. The rooms are clean and comfortable bedding. The bathroom is clean and lots of room.",
      "date": "2026-11-15",
      "author_name": "Seferino S",
      "traveler_types": ["Traveled with family"],
      "stay_nights": 2,
      "liked": ["Cleanliness", "Staff & service", "Amenities", "Property conditions & facilities"],
      "photos": [{ "link": "https://a.travel-assets.com/ugc/hotel-reviews/e51141df-8a9c-432e-a3d7-4e731c8ebc0f-1794756016467.jpg" }],
      "owner_response": { "date": "2026-11-15", "text": "We are grateful for your thoughtful review and pleased you enjoyed the restaurants, shopping, and comfortable rooms…" },
      "is_verified": true
    },
    {
      "rating": 2,
      "rating_label": "Terrible",
      "text": "Unfortunately, I was unable to get a good night's sleep during either night of my two-night stay at Caesars Palace.…",
      "liked": ["Cleanliness", "Property conditions & facilities"],
      "disliked": ["Staff & service"]
    }
  ]
}
```

*Trimmed for readability.*

## 🚀 Unlimited Free Expedia Reviews Data — Get It in 60 Seconds

1️⃣ Clone and install:
```bash
git clone https://github.com/omkarcloud/expedia-reviews-scraper
cd expedia-reviews-scraper
python -m pip install -r requirements.txt
```

2️⃣ Start the API:
```bash
python run.py
```

Expedia sits behind Akamai, so the first request opens Chrome for up to a minute to earn a pass. Every request after that is plain HTTP.

It runs as is from your own computer on Windows or macOS. In our tests, Akamai turned away Chrome on a Linux server.

Running thousands of calls? Expedia stops an address after about 650 calls in ten minutes. Set `EXPEDIA_REVIEWS_PROXY=http://user:pass@host:port` to a rotating datacenter proxy and keep going. An ISP proxy works best, because Expedia turns away most cloud server addresses.

3️⃣ Get your first data:
```bash
curl "http://localhost:8000/hotels/reviews?hotel=41245"
```

```json
{
  "count": 17181,
  "per_page": 50,
  "total_pages": 200,
  "hotel": { "id": "41245", "name": "Caesars Palace Hotel & Casino - A Caesars Rewards Destination", "link": "https://www.expedia.com/h41245.Hotel-Information" },
  "summary": { "rating": 8.2, "rating_label": "Very Good", "total_count": 17181 },
  "reviews": [
    {
      "id": "6b0ed3668268f91ed1e23db6",
      "text": "Great Strip location. Safe and walkable. Staff was very helpful.",
      "rating": 10,
      "rating_label": "Excellent",
      "date": "2026-12-01",
      "author_name": "Tonya",
      "traveler_types": ["Traveled with partner"],
      "stay_nights": 1,
      "liked": ["Cleanliness", "Staff & service", "Amenities", "Property conditions & facilities"],
      "owner_response": { "date": "2026-12-01", "text": "Thank you for staying with us at Caesars Palace, Tonya. We are delighted to hear that our Strip location and helpful staff helped create such a memorable Las Vegas experience." },
      "is_verified": true
    }
  ]
}
```

All 7 endpoints are now live at `http://localhost:8000`.

## 📚 Endpoints

7 endpoints cover everything you need.

| Endpoint | Path | Returns |
|---|---|---|
| Hotel Reviews | `/hotels/reviews` | Every guest review of a hotel, sorted and filtered your way |
| Hotel Suggestions | `/hotels/suggestions` | Hotel ids from a name, as you type |
| Search Hotels | `/hotels/search` | Up to 500 hotels per city, with ratings, areas and photos |
| Hotel Details / Bulk Hotel Details | `/hotels/details`, `/hotels/bulk` | The full hotel profile, or 20 of them in one call |
| Activity Reviews | `/activities/reviews` | Every review of a tour, show or attraction |
| Activity Details | `/activities/details` | An activity's rating, category scores and what people liked |

## 🔍 Exploring Parameters

The same API is published on RapidAPI, and its playground is the easiest place to try parameters and see raw responses. Once a request looks right, run it locally for **unlimited free** data.

1. [Subscribe to the free plan](https://rapidapi.com/OmkarCloud/api/best-expedia-reviews-scraper-free-1000-calls/pricing) — 1,000 calls/month, no credit card.
2. [Try the endpoints in the playground](https://rapidapi.com/OmkarCloud/api/best-expedia-reviews-scraper-free-1000-calls/playground) — every param is pre-filled, so you see real data in one click.
3. Copy the generated code and replace `https://best-expedia-reviews-scraper-free-1000-calls.p.rapidapi.com` with `http://localhost:8000`. It will now run against your local API.

```python
import requests

# generated by the playground, host swapped for the local API
response = requests.get(
    "http://localhost:8000/hotels/reviews",
    params={"hotel": "41245", "traveler_type": "families"},
)
print(response.json())
```

## 💬 Have Questions? We Have Answers.

You're a developer — we know how hard completing a project can be. So we offer full support: just message us and we'll reply ✅ with a solution within 1 working day.

[![Message Us on WhatsApp about Expedia Reviews Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/whatsapp-us.png)](https://www.omkar.cloud/l/expedia-reviews-scraper-github-whatsapp)

[![Ask Us by Email about Expedia Reviews Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/ask-on-email.png)](mailto:happy.to.help@omkar.cloud?subject=Help%20with%20Expedia%20Reviews%20Scraper%20API&body=I%20need%20help%20using%20the%20Expedia%20Reviews%20Scraper%20API.)

## ⚡ Popular Scrapers by Omkar Cloud

- [**Google Maps Scraper (3,100+ GitHub Stars)**](https://github.com/omkarcloud/google-maps-scraper) — type "dentists in New York", get every business as a ready-to-call lead list: phones, emails, websites & reviews. Up to 100K free leads/month.
- [**G2 Scraper**](https://www.omkar.cloud/tools/g2-scraper) — G2 product details, ratings & AI-found contacts
- [**Website Email Contact Scraper**](https://www.omkar.cloud/tools/website-email-contact-scraper) — emails, phones & socials from any website
- [**AliExpress Scraper**](https://www.omkar.cloud/tools/aliexpress-scraper-api) — live product details, SKU variants, stock & shipping
- [**Booking Scraper**](https://www.omkar.cloud/tools/booking-scraper) — Booking.com hotels: prices, ratings, rooms & amenities
- [**Etsy Scraper**](https://www.omkar.cloud/tools/etsy-scraper) — Etsy products: prices, discounts, shops & variations

## ⭐ Love It? [Star It ⭐!](https://github.com/omkarcloud/expedia-reviews-scraper)

Star the repo ⭐ and become my star hero!

It's just 1 click, but it means the world to me.

[![Star us on GitHub](https://raw.githubusercontent.com/omkarcloud/google-maps-scraper/master/screenshots/star-us.png)](https://github.com/omkarcloud/expedia-reviews-scraper)
