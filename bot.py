import io
import os
import re
import time
import html
import logging
import requests
import telebot
import threading

from PIL import Image, ImageOps, UnidentifiedImageError
from urllib.parse import quote
from dotenv import load_dotenv
from flask import Flask

# ======================================================
# 1. LOAD .env FILE
# ======================================================

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
UNSPLASH_ACCESS_KEY = os.getenv("UNSPLASH_ACCESS_KEY", "").strip()

if not TELEGRAM_TOKEN:
    raise ValueError(
        "TELEGRAM_TOKEN missing in .env file. "
        "Please add: TELEGRAM_TOKEN=your_token_here"
    )

if not UNSPLASH_ACCESS_KEY:
    logging.warning(
        "UNSPLASH_ACCESS_KEY missing in .env file. "
        "Unsplash search will be disabled."
    )


# ======================================================
# 2. SETTINGS
# ======================================================

DEFAULT_PHOTOS = 5
MAX_PHOTOS = 30

REQUEST_TIMEOUT = 25
MAX_IMAGE_BYTES = 15 * 1024 * 1024

bot = telebot.TeleBot(TELEGRAM_TOKEN)

session = requests.Session()
session.headers.update({
    "User-Agent": "MyDailyPhotosBot/4.0 (image search bot)"
})

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

FORMATS = {
    "youtube_short": (1080, 1920),
    "youtube_long": (1920, 1080),
    "insta_short": (1080, 1920),
    "insta_long": (1080, 1350),
}

# Flask health check app
app = Flask(__name__)


@app.route("/", methods=["GET", "HEAD"])
def health_check():
    return "OK", 200


def run_flask():
    port = int(os.environ.get("PORT", 10000))
    app.run(
        host="0.0.0.0",
        port=port,
        debug=False,
        use_reloader=False
    )


# ======================================================
# 3. NAME ALIASES
# ======================================================

ALIASES = {
    "virat kolhi": "Virat Kohli",
    "virat kohli": "Virat Kohli",

    "ms dhoni": "MS Dhoni",
    "m s dhoni": "MS Dhoni",
    "m.s. dhoni": "MS Dhoni",
    "mahendra singh dhoni": "MS Dhoni",
    "mahendra dhoni": "MS Dhoni",
    "mahi": "MS Dhoni",
    "dhoni": "MS Dhoni",

    "kapil dev": "Kapil Dev",
    "kapildev": "Kapil Dev",
    "kapil sharma": "Kapil Sharma",

    "rohit sharma": "Rohit Sharma",
    "sachin tendulkar": "Sachin Tendulkar",
    "hardik pandya": "Hardik Pandya",
    "jasprit bumrah": "Jasprit Bumrah",

    "salman khan": "Salman Khan",
    "shah rukh khan": "Shah Rukh Khan",
    "shahrukh khan": "Shah Rukh Khan",
    "akshay kumar": "Akshay Kumar",
    "amitabh bachchan": "Amitabh Bachchan",
    "allu arjun": "Allu Arjun",
    "prabhas": "Prabhas",
    "mahesh babu": "Mahesh Babu",
    "deepika padukone": "Deepika Padukone",
    "alia bhatt": "Alia Bhatt",
    "katrina kaif": "Katrina Kaif",
    "hrithik roshan": "Hrithik Roshan",

    "cristiano ronaldo": "Cristiano Ronaldo",
    "lionel messi": "Lionel Messi",
    "neymar": "Neymar",
}

PERSON_VARIANTS = {
    "MS Dhoni": [
        "MS Dhoni",
        "M.S. Dhoni",
        "Mahendra Singh Dhoni",
        "Mahendra Dhoni",
        "Dhoni",
    ],
    "Kapil Dev": [
        "Kapil Dev",
        "Kapildev",
        "Kapil Dev cricketer",
    ],
    "Kapil Sharma": [
        "Kapil Sharma",
        "Kapil Sharma comedian",
        "The Kapil Sharma Show",
    ],
    "Virat Kohli": [
        "Virat Kohli",
        "Virat Kohli cricketer",
    ],
    "Rohit Sharma": [
        "Rohit Sharma cricketer",
        "Rohit Sharma",
    ],
    "Sachin Tendulkar": [
        "Sachin Tendulkar",
        "Sachin Tendulkar cricketer",
    ],
    "Salman Khan": [
        "Salman Khan",
        "Salman Khan actor",
    ],
    "Shah Rukh Khan": [
        "Shah Rukh Khan",
        "Shahrukh Khan",
        "SRK actor",
    ],
    "Cristiano Ronaldo": [
        "Cristiano Ronaldo",
        "CR7",
    ],
    "Lionel Messi": [
        "Lionel Messi",
        "Leo Messi",
    ],
}

COUNTRY_ALIASES = {
    "india country": "India",
    "country india": "India",
    "bharat": "India",
    "india": "India",
}

TOPIC_VARIANTS = {
    "India": [
        "India",
        "India country",
        "India flag",
        "India map",
        "India landmarks",
        "India monuments",
        "Indian cities",
        "Indian architecture",
    ],
    "nature": [
        "nature",
        "nature landscape",
        "forest nature",
        "mountains nature",
        "beautiful nature scenery",
        "trees and flowers",
    ],
}


# ======================================================
# 4. TEXT UTILITIES
# ======================================================

def normalize(value):
    value = html.unescape(str(value or ""))
    value = re.sub(r"<[^>]*>", " ", value)
    value = value.lower()
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def correct_query(query):
    key = normalize(query)

    if key in ALIASES:
        return ALIASES[key]

    if key in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[key]

    return query.strip()


def parse_request(text):
    original = text.strip()
    lower = original.lower()

    count_match = re.search(
        r"\b(\d{1,2})\s*(?:photos?|pics?|images?)?\b",
        original,
        re.IGNORECASE
    )

    count = DEFAULT_PHOTOS

    if count_match:
        count = int(count_match.group(1))

    count = max(1, min(count, MAX_PHOTOS))

    # Format detection
    if (
        "insta long" in lower
        or "instagram long" in lower
        or "insta feed" in lower
        or "instagram feed" in lower
    ):
        format_name = "insta_long"

    elif "youtube long" in lower or "yt long" in lower:
        format_name = "youtube_long"

    elif (
        "insta short" in lower
        or "instagram short" in lower
        or "reel" in lower
    ):
        format_name = "insta_short"

    else:
        format_name = "youtube_short"

    query = original

    query = re.sub(
        r"\b\d{1,2}\s*(?:photos?|pics?|images?)?\b",
        " ",
        query,
        flags=re.IGNORECASE
    )

    remove_words = [
        "youtube shorts",
        "youtube short",
        "youtube long",
        "instagram short",
        "instagram long",
        "instagram feed",
        "insta short",
        "insta long",
        "insta feed",
        "yt short",
        "yt long",
        "ke liye",
        "for youtube",
        "for instagram",
        "youtube",
        "instagram",
        "shorts",
        "short",
        "long",
        "reels",
        "reel",
        "photos",
        "photo",
        "images",
        "image",
        "pics",
        "pic",
        "please",
        "bhejo",
        "chahiye",
        "ki",
        "ka",
        "ke",
    ]

    for word in sorted(remove_words, key=len, reverse=True):
        query = re.sub(
            r"\b" + re.escape(word) + r"\b",
            " ",
            query,
            flags=re.IGNORECASE
        )

    query = re.sub(r"\s+", " ", query).strip()

    query = correct_query(query)

    query = re.sub(r"\s+", " ", query).strip()

    return query, count, format_name


# ======================================================
# 5. SEARCH TYPE
# ======================================================

def is_person(query):
    key = normalize(query)

    return key in {
        normalize(name)
        for name in ALIASES.values()
    }


def is_india(query):
    return normalize(query) == "india"


def person_names(query):
    return PERSON_VARIANTS.get(query, [query])


def search_variations(query):
    if is_person(query):
        return list(dict.fromkeys(person_names(query)))

    if query in TOPIC_VARIANTS:
        return TOPIC_VARIANTS[query]

    return [
        query,
        query + " photos",
        query + " photography",
    ]


# ======================================================
# 6. RELEVANCE FILTER
# ======================================================

def person_matches(query, title, tags):
    metadata = normalize(str(title) + " " + str(tags))

    metadata_words = set(metadata.split())

    for name in person_names(query):
        target = normalize(name)

        if not target:
            continue

        if target in metadata:
            return True

        if target == "dhoni" and "dhoni" in metadata_words:
            return True

        words = target.split()

        if len(words) > 1 and all(
            word in metadata_words for word in words
        ):
            return True

    return False


def india_matches(title, tags):
    metadata = normalize(str(title) + " " + str(tags))
    words = set(metadata.split())

    blocked_terms = {
        "dragonfly",
        "butterfly",
        "insect",
        "insects",
        "beetle",
        "spider",
        "mosquito",
        "dhow",
        "aircraft",
        "airplane",
        "car",
        "motorcycle",
        "watch",
    }

    if words.intersection(blocked_terms):
        return False

    india_terms = {
        "india",
        "indian",
        "bharat",
        "delhi",
        "mumbai",
        "agra",
        "jaipur",
        "rajasthan",
        "himalaya",
        "himalayas",
        "varanasi",
        "kolkata",
        "kerala",
        "goa",
        "taj",
        "tajmahal",
        "flag",
        "monument",
        "landmark",
        "temple",
        "fort",
        "architecture",
        "country",
        "newdelhi",
    }

    return bool(words.intersection(india_terms))


def nature_matches(title, tags):
    metadata = normalize(str(title) + " " + str(tags))
    words = set(metadata.split())

    nature_terms = {
        "nature",
        "forest",
        "forests",
        "tree",
        "trees",
        "mountain",
        "mountains",
        "landscape",
        "landscapes",
        "flower",
        "flowers",
        "plant",
        "plants",
        "river",
        "lake",
        "waterfall",
        "waterfalls",
        "ocean",
        "sea",
        "wildlife",
        "green",
        "scenery",
        "garden",
        "sunset",
        "sunrise",
        "valley",
        "meadow",
    }

    return bool(words.intersection(nature_terms))


def general_matches(query, title, tags):
    metadata = normalize(str(title) + " " + str(tags))
    target = normalize(query)

    if not target:
        return False

    if target == "india":
        return india_matches(title, tags)

    if target == "nature":
        return nature_matches(title, tags)

    query_words = set(target.split())
    metadata_words = set(metadata.split())

    if target in metadata:
        return True

    if len(query_words) > 1 and query_words.issubset(metadata_words):
        return True

    return bool(query_words.intersection(metadata_words))


def relevant(query, title, tags):
    if is_person(query):
        return person_matches(query, title, tags)

    return general_matches(query, title, tags)


# ======================================================
# 7. UNSPLASH — GENERAL TOPICS ONLY
# ======================================================

def search_unsplash(query):
    if not UNSPLASH_ACCESS_KEY:
        logging.info("Unsplash key not configured.")
        return []

    if is_person(query):
        return []

    results = []
    seen = set()

    for search_term in search_variations(query):
        try:
            response = session.get(
                "https://api.unsplash.com/search/photos",
                params={
                    "query": search_term,
                    "per_page": 30,
                    "page": 1,
                    "content_filter": "high",
                },
                headers={
                    "Authorization": "Client-ID " + UNSPLASH_ACCESS_KEY,
                    "Accept-Version": "v1",
                },
                timeout=REQUEST_TIMEOUT,
            )

            response.raise_for_status()

            for item in response.json().get("results", []):
                title = item.get("alt_description") or ""
                description = item.get("description") or ""

                if not relevant(query, title, description):
                    continue

                image_url = item.get("urls", {}).get("regular")

                if not image_url or image_url in seen:
                    continue

                seen.add(image_url)

                user = item.get("user", {})
                username = user.get("username", "")

                results.append({
                    "url": image_url,
                    "source": "Unsplash",
                    "title": title or description or search_term,
                    "credit": user.get("name", "Unknown"),
                    "credit_url": (
                        "https://unsplash.com/@" + username
                        if username else ""
                    ),
                    "page_url": item.get("links", {}).get(
                        "html", "https://unsplash.com"
                    ),
                    "license": "Unsplash License",
                    "license_url": "https://unsplash.com/license",
                    "download_location": item.get(
                        "links", {}
                    ).get("download_location"),
                })

        except Exception as error:
            logging.warning(
                "Unsplash failed for %s: %s",
                search_term,
                error
            )

    logging.info(
        "Unsplash results for %s: %s",
        query,
        len(results)
    )

    return results


# ======================================================
# 8. OPENVERSE
# ======================================================

def search_openverse(query):
    results = []
    seen = set()

    search_url = "https://api.openverse.org/v1/images/"

    for search_term in search_variations(query):

        search_modes = [
            {"q": search_term},
            {"title": search_term},
            {"tags": search_term},
        ]

        for mode in search_modes:
            try:
                response = session.get(
                    search_url,
                    params={
                        **mode,
                        "page_size": 40,
                        "page": 1,
                        "mature": "false",
                        "filter_dead": "true",
                    },
                    timeout=REQUEST_TIMEOUT
                )

                response.raise_for_status()

                data = response.json()

                for item in data.get("results", []):
                    title = item.get("title") or ""

                    tags = item.get("tags") or []
                    tag_names = []

                    for tag in tags:
                        if isinstance(tag, dict):
                            tag_names.append(tag.get("name", ""))
                        else:
                            tag_names.append(str(tag))

                    tag_text = " ".join(tag_names)

                    if not relevant(query, title, tag_text):
                        continue

                    image_url = item.get("url") or item.get("thumbnail")

                    if not image_url or image_url in seen:
                        continue

                    seen.add(image_url)

                    results.append({
                        "url": image_url,
                        "source": "Openverse",
                        "title": title or search_term,
                        "credit": item.get("creator") or "Unknown creator",
                        "credit_url": item.get("creator_url") or "",
                        "page_url": (
                            item.get("foreign_landing_url")
                            or item.get("detail_url")
                            or "https://openverse.org"
                        ),
                        "license": item.get("license") or "Check original page",
                        "license_url": item.get("license_url") or "",
                        "download_location": None,
                    })

            except Exception as error:
                logging.warning(
                    "Openverse failed for %s: %s",
                    search_term,
                    error
                )

    logging.info(
        "Openverse relevant results for %s: %s",
        query,
        len(results)
    )

    return results


# ======================================================
# 9. WIKIMEDIA COMMONS
# ======================================================

def clean_metadata(value):
    value = html.unescape(str(value or ""))
    value = re.sub(r"<[^>]*>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def search_wikimedia(query):
    results = []
    seen = set()

    api = "https://commons.wikimedia.org/w/api.php"

    for search_term in search_variations(query):
        try:
            response = session.get(
                api,
                params={
                    "action": "query",
                    "format": "json",
                    "list": "search",
                    "srnamespace": 6,
                    "srsearch": search_term,
                    "srlimit": 40,
                },
                timeout=REQUEST_TIMEOUT
            )

            response.raise_for_status()

            titles = [
                item["title"]
                for item in response.json().get(
                    "query", {}
                ).get("search", [])
                if item.get("title")
            ]

            for start in range(0, len(titles), 10):
                batch = titles[start:start + 10]

                image_response = session.get(
                    api,
                    params={
                        "action": "query",
                        "format": "json",
                        "prop": "imageinfo",
                        "iiprop": "url|extmetadata",
                        "iiurlwidth": 1600,
                        "titles": "|".join(batch),
                    },
                    timeout=REQUEST_TIMEOUT
                )

                image_response.raise_for_status()

                pages = image_response.json().get(
                    "query", {}
                ).get("pages", {})

                for page in pages.values():
                    title = page.get("title", "")

                    info_list = page.get("imageinfo", [])

                    if not info_list:
                        continue

                    info = info_list[0]
                    metadata = info.get("extmetadata", {})

                    description = clean_metadata(
                        metadata.get(
                            "ImageDescription", {}
                        ).get("value", "")
                    )

                    if not relevant(query, title, description):
                        continue

                    image_url = (
                        info.get("thumburl")
                        or info.get("url")
                    )

                    if not image_url or image_url in seen:
                        continue

                    seen.add(image_url)

                    artist = clean_metadata(
                        metadata.get(
                            "Artist", {}
                        ).get("value", "")
                    )

                    license_name = clean_metadata(
                        metadata.get(
                            "LicenseShortName", {}
                        ).get("value", "")
                    )

                    license_url = clean_metadata(
                        metadata.get(
                            "LicenseUrl", {}
                        ).get("value", "")
                    )

                    page_url = (
                        "https://commons.wikimedia.org/wiki/"
                        + quote(title.replace(" ", "_"))
                    )

                    results.append({
                        "url": image_url,
                        "source": "Wikimedia Commons",
                        "title": title,
                        "credit": artist or "Creator not listed",
                        "credit_url": "",
                        "page_url": page_url,
                        "license": license_name or "Check original page",
                        "license_url": license_url,
                        "download_location": None,
                    })

        except Exception as error:
            logging.warning(
                "Wikimedia failed for %s: %s",
                search_term,
                error
            )

    logging.info(
        "Wikimedia results for %s: %s",
        query,
        len(results)
    )

    return results


# ======================================================
# 10. GET CANDIDATES FROM ALL SOURCES
# ======================================================

def get_candidates(query):
    candidates = []
    seen = set()

    if is_person(query):
        providers = [
            search_openverse,
            search_wikimedia,
        ]
    else:
        providers = [
            search_unsplash,
            search_openverse,
            search_wikimedia,
        ]

    for provider in providers:
        try:
            found = provider(query)

            for photo in found:
                url = photo.get("url")

                if not url or url in seen:
                    continue

                seen.add(url)
                candidates.append(photo)

        except Exception as error:
            logging.exception(
                "Provider error: %s",
                error
            )

    logging.info(
        "Total candidates for %s: %s",
        query,
        len(candidates)
    )

    return candidates


# ======================================================
# 11. DOWNLOAD AND PREPARE IMAGE
# ======================================================

def prepare_image(photo, size):
    response = session.get(
        photo["url"],
        timeout=REQUEST_TIMEOUT,
        stream=True
    )

    response.raise_for_status()

    content_type = response.headers.get(
        "Content-Type", ""
    ).lower()

    if "image" not in content_type:
        raise ValueError("URL did not return an image.")

    content_length = response.headers.get("Content-Length")

    if content_length and int(content_length) > MAX_IMAGE_BYTES:
        raise ValueError("Image too large.")

    image_bytes = bytearray()

    for chunk in response.iter_content(65536):
        if not chunk:
            continue

        image_bytes.extend(chunk)

        if len(image_bytes) > MAX_IMAGE_BYTES:
            raise ValueError("Image exceeds size limit.")

    image = Image.open(io.BytesIO(image_bytes))

    image = ImageOps.exif_transpose(image)
    image = image.convert("RGB")

    image = ImageOps.fit(
        image,
        size,
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5)
    )

    output = io.BytesIO()

    image.save(
        output,
        format="JPEG",
        quality=88,
        optimize=True
    )

    output.seek(0)

    return output


# ======================================================
# 12. UNSPLASH DOWNLOAD TRACKING
# ======================================================

def track_unsplash(photo):
    location = photo.get("download_location")

    if not location or not UNSPLASH_ACCESS_KEY:
        return

    try:
        response = session.get(
            location,
            params={"client_id": UNSPLASH_ACCESS_KEY},
            timeout=REQUEST_TIMEOUT
        )

        response.raise_for_status()

    except Exception as error:
        logging.warning(
            "Unsplash tracking error: %s",
            error
        )


# ======================================================
# 13. CAPTION
# ======================================================

def make_caption(photo, index, total):
    caption = (
        f"📸 Photo {index}/{total}\n"
        f"Source: {photo.get('source', '')}\n"
        f"Title: {photo.get('title', '')}\n"
        f"Credit: {photo.get('credit', '')}\n"
    )

    if photo.get("credit_url"):
        caption += f"Creator: {photo['credit_url']}\n"

    if photo.get("license"):
        caption += f"License: {photo['license']}\n"

    if photo.get("license_url"):
        caption += f"License details: {photo['license_url']}\n"

    if photo.get("page_url"):
        caption += f"Original: {photo['page_url']}"

    return caption[:1024]


# ======================================================
# 14. START / HELP
# ======================================================

@bot.message_handler(commands=["start", "help"])
def start(message):
    bot.reply_to(
        message,
        "👋 Welcome to My Daily Photos Bot!\n\n"
        "Examples:\n"
        "• nature\n"
        "• India 4\n"
        "• India country 5 photos\n"
        "• Kapil Sharma\n"
        "• Kapil Dev\n"
        "• MS Dhoni ki 5 photos\n"
        "• Dhoni 5 photos\n"
        "• Virat Kolhi ki 5 photos YouTube short\n"
        "• Salman Khan ki 10 photos YouTube long\n\n"
        "YouTube Short: 1080 x 1920\n"
        "YouTube Long: 1920 x 1080\n"
        "Instagram Short: 1080 x 1920\n"
        "Instagram Long: 1080 x 1350\n\n"
        "Default: 5 photos | Maximum: 30"
    )


# ======================================================
# 15. SEARCH HANDLER
# ======================================================

@bot.message_handler(
    content_types=["text"],
    func=lambda message: not message.text.startswith("/")
)
def handle_search(message):
    chat_id = message.chat.id
    status = None

    try:
        query, count, format_name = parse_request(message.text)

        if not query:
            bot.reply_to(
                message,
                "Please enter a search topic."
            )
            return

        size = FORMATS[format_name]

        format_labels = {
            "youtube_short": "YouTube Short",
            "youtube_long": "YouTube Long",
            "insta_short": "Instagram Short",
            "insta_long": "Instagram Long",
        }

        status = bot.reply_to(
            message,
            f"🔎 Searching: {query}\n"
            f"📸 Requested: {count}\n"
            f"📐 Format: {format_labels[format_name]}\n\n"
            "Searching multiple sources..."
        )

        candidates = get_candidates(query)

        if not candidates:
            bot.edit_message_text(
                f"❌ No relevant photos found for {query}.\n\n"
                "Try another spelling or search term.",
                chat_id,
                status.message_id
            )
            return

        bot.edit_message_text(
            f"🔎 Found {len(candidates)} relevant candidates.\n"
            f"Preparing up to {count} photos...",
            chat_id,
            status.message_id
        )

        sent = 0
        failed = 0

        for photo in candidates:
            if sent >= count:
                break

            image_file = None

            try:
                image_file = prepare_image(photo, size)

                if photo["source"] == "Unsplash":
                    track_unsplash(photo)

                caption = make_caption(
                    photo,
                    sent + 1,
                    count
                )

                bot.send_photo(
                    chat_id,
                    photo=image_file,
                    caption=caption,
                    timeout=60
                )

                sent += 1

                logging.info(
                    "Successfully sent %s/%s for %s",
                    sent,
                    count,
                    query
                )

                time.sleep(0.4)

            except (
                requests.RequestException,
                UnidentifiedImageError,
                OSError,
                ValueError
            ) as error:
                failed += 1

                logging.warning(
                    "Image candidate skipped: %s",
                    error
                )

            except Exception as error:
                failed += 1

                logging.exception(
                    "Could not send image: %s",
                    error
                )

            finally:
                if image_file:
                    image_file.close()

        try:
            bot.delete_message(chat_id, status.message_id)
        except Exception:
            pass

        if sent:
            bot.send_message(
                chat_id,
                f"🎉 Finished!\n\n"
                f"Relevant photos sent: {sent}/{count}\n"
                f"Topic: {query}\n"
                f"Size: {size[0]} x {size[1]}\n"
                f"Failed candidates skipped: {failed}"
            )

        else:
            bot.send_message(
                chat_id,
                f"❌ No photos could be sent for {query}.\n\n"
                f"Candidates checked: {len(candidates)}\n"
                "Check PowerShell for errors."
            )

    except Exception as error:
        logging.exception(
            "Main handler error: %s",
            error
        )

        bot.send_message(
            chat_id,
            "❌ Something went wrong.\n"
            "Please check PowerShell for details."
        )


# ======================================================
# 16. RUN BOT
# ======================================================

if __name__ == "__main__":
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    print("My Daily Photos Bot is running...")

    bot.infinity_polling(
        timeout=30,
        long_polling_timeout=30,
        skip_pending=True
    )