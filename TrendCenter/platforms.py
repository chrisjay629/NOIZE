"""
platforms.py — scrapers for Google Trends, YouTube, and Reddit.
Each returns a list of trend dicts in the same format as TikTok.
Falls back to GPT if the real scrape fails.
"""

import os
import json
import re
import requests
import xml.etree.ElementTree as ET
from datetime import datetime
from functools import lru_cache
from urllib.parse import quote_plus
from storage import data_path


def _gpt_news_link(topic):
    """Real Google News results page for a GPT-surfaced topic — so each GPT card
    opens a page of actual stories about it, like the other live sources do."""
    return ("https://news.google.com/search?q=" + quote_plus(topic)
            + "&hl=en-US&gl=US&ceid=US:en")
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


def _parse_gpt_json(text):
    """Safely parse GPT response — strips markdown code fences if present."""
    text = text.strip()
    # Strip ```json ... ``` or ``` ... ```
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text.strip())


def _gpt_fallback(platform):
    print(f"[{platform.upper()}] Using GPT fallback", flush=True)
    today = datetime.now().strftime("%B %d, %Y")
    prompts = {
        "google": (
            f"Today is {today}. List 20 topics trending on Google Search right now in the US. "
            "Think current events, viral moments, sports, entertainment, pop culture. "
            "Return ONLY a JSON array, no markdown:\n"
            '[{"rank":"1","name":"...","posts":"500K+ searches","category":"News"}]'
        ),
        "youtube": (
            f"Today is {today}. List 20 videos/topics trending on YouTube right now. "
            "Think viral videos, music, news, gaming, sports highlights. "
            "Return ONLY a JSON array, no markdown:\n"
            '[{"rank":"1","name":"...","posts":"4.2M views","category":"Music"}]'
        ),
        "reddit": (
            f"Today is {today}. List 20 topics trending on Reddit r/all right now. "
            "Think viral stories, memes, news, sports, tech, gaming. "
            "Return ONLY a JSON array, no markdown:\n"
            '[{"rank":"1","name":"...","posts":"89K upvotes","category":"r/gaming"}]'
        ),
        "gpt": (
            f"Today is {today}. List 20 SPECIFIC topics, stories, or trends buzzing RIGHT NOW "
            "across news, tech, pop culture, entertainment, sports, and online communities. "
            "Each 'name' must be a concrete, searchable topic (a real event/person/thing) — "
            "NOT a vague content idea. "
            "Return ONLY a JSON array, no markdown:\n"
            '[{"rank":"1","name":"...","posts":"Trending","category":"Culture"}]'
        ),
    }
    url_builders = {
        "google":  lambda n: f"https://www.google.com/search?q={n.replace(' ', '+')}",
        "youtube": lambda n: f"https://www.youtube.com/results?search_query={n.replace(' ', '+')}",
        "reddit":  lambda n: f"https://www.reddit.com/search/?q={n.replace(' ', '+')}&sort=hot",
        "gpt":     _gpt_news_link,
    }
    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompts[platform]}]
        )
        data = _parse_gpt_json(response.choices[0].message.content)
        now = datetime.now().isoformat()
        return [{
            "rank": str(h.get("rank", i + 1)),
            "name": h.get("name", ""),
            "posts": h.get("posts", ""),
            "category": h.get("category", ""),
            "url": url_builders[platform](h.get("name", "")),
            "scraped_at": now,
            "platform": platform,
            "source": "gpt_fallback"
        } for i, h in enumerate(data)]
    except Exception as e:
        print(f"[{platform.upper()}] GPT fallback failed: {e}", flush=True)
        return []


# ── GOOGLE TRENDS ── RSS feed, no API key needed ────────────────

def scrape_google():
    print("[GOOGLE] Starting scrape via RSS", flush=True)
    try:
        r = requests.get(
            "https://trends.google.com/trending/rss?geo=US",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15
        )
        r.raise_for_status()
        root = ET.fromstring(r.text)
        ns = {"ht": "https://trends.google.com/trending/rss"}
        items = root.findall(".//item")
        if not items:
            raise ValueError("No items in RSS feed")

        results = []
        for i, item in enumerate(items[:20]):
            title_el = item.find("title")
            traffic_el = item.find("ht:approx_traffic", ns)
            name = title_el.text.strip() if title_el is not None and title_el.text else ""
            traffic_str = (traffic_el.text.strip() + " searches") if traffic_el is not None else "Trending"
            results.append({
                "rank": str(i + 1),
                "name": name,
                "posts": traffic_str,
                "category": "Google Trends",
                "url": f"https://www.google.com/search?q={name.replace(' ', '+')}",
                "scraped_at": datetime.now().isoformat(),
                "platform": "google",
                "source": "live"
            })
        print(f"[GOOGLE] Got {len(results)} trends", flush=True)
        return results
    except Exception as e:
        print(f"[GOOGLE] Scrape failed: {e}", flush=True)
        return _gpt_fallback("google")


# ── YOUTUBE ── YouTube Data API v3 ─────────────────────────────

def scrape_youtube():
    """Build a live YouTube 'trending' feed from search.list, grounded in today's
    real Google Trends topics. (videos.list — incl. chart=mostPopular — returns
    quotaExceeded on free YouTube API projects, while search.list works, so we
    pull the top real video for each trending topic instead.)"""
    print("[YOUTUBE] Starting scrape via search + Google Trends topics", flush=True)
    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        print("[YOUTUBE] No API key found — using GPT fallback", flush=True)
        return _gpt_fallback("youtube")
    try:
        # Seed terms from live Google Trends; safe evergreen fallback if empty.
        terms = [g.get("name", "").strip() for g in scrape_google()[:6] if g.get("name", "").strip()]
        if not terms:
            terms = ["news today", "music video", "gaming", "sports highlights", "movie trailer"]

        now = datetime.now().isoformat()
        results, seen = [], set()
        for term in terms:
            if len(results) >= 20:
                break
            r = requests.get(
                "https://www.googleapis.com/youtube/v3/search",
                params={
                    "part": "snippet", "q": term, "type": "video",
                    "order": "viewCount", "maxResults": 4, "regionCode": "US",
                    "relevanceLanguage": "en", "key": api_key,
                },
                timeout=15,
            )
            if r.status_code != 200:
                print(f"[YOUTUBE] search '{term}' -> {r.status_code}", flush=True)
                continue
            for it in r.json().get("items", []):
                vid = it.get("id", {}).get("videoId")
                sn = it.get("snippet", {})
                if not vid or vid in seen:
                    continue
                seen.add(vid)
                thumbs = sn.get("thumbnails", {})
                thumb = (thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
                results.append({
                    "rank": str(len(results) + 1),
                    "name": sn.get("title", "")[:120],
                    "posts": sn.get("channelTitle", "YouTube"),  # views need videos.list (blocked)
                    "category": sn.get("channelTitle", "YouTube"),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "scraped_at": now,
                    "platform": "youtube",
                    "source": "live",
                    "thumbnail": thumb,
                })
                if len(results) >= 20:
                    break
        if not results:
            raise ValueError("No videos returned from search")
        print(f"[YOUTUBE] Got {len(results)} videos via search", flush=True)
        return results
    except Exception as e:
        print(f"[YOUTUBE] Search scrape failed: {e} — using GPT fallback", flush=True)
        return _gpt_fallback("youtube")


# ── REDDIT ── RSS feed, no API key needed ───────────────────────

def scrape_reddit():
    print("[REDDIT] Starting scrape via RSS", flush=True)
    try:
        r = requests.get(
            "https://www.reddit.com/r/all/hot.rss?limit=20",
            headers={"User-Agent": "TrendCenterBot/1.0"},
            timeout=15
        )
        r.raise_for_status()
        root = ET.fromstring(r.text)
        atom_ns = "http://www.w3.org/2005/Atom"
        entries = root.findall(f"{{{atom_ns}}}entry")
        if not entries:
            raise ValueError("No entries in RSS")

        results = []
        for i, entry in enumerate(entries[:20]):
            title_el = entry.find(f"{{{atom_ns}}}title")
            link_el = entry.find(f"{{{atom_ns}}}link")
            category_el = entry.find(f"{{{atom_ns}}}category")
            name = title_el.text.strip() if title_el is not None and title_el.text else ""
            if len(name) > 80:
                name = name[:77] + "..."
            url = link_el.get("href", "") if link_el is not None else ""
            subreddit = category_el.get("term", "r/all") if category_el is not None else "r/all"
            results.append({
                "rank": str(i + 1),
                "name": name,
                "posts": "Hot post",
                "category": subreddit,
                "url": url,
                "scraped_at": datetime.now().isoformat(),
                "platform": "reddit",
                "source": "live"
            })
        print(f"[REDDIT] Got {len(results)} posts", flush=True)
        return results
    except Exception as e:
        print(f"[REDDIT] Scrape failed: {e}", flush=True)
        return _gpt_fallback("reddit")


# ── GPT ── AI-generated content ideas (honest AI source, not scraped) ───

def scrape_gpt():
    """The GPT source feed: 20 AI-generated content ideas/angles. Transparently
    AI (source='gpt_fallback' -> shows the AI badge), not pretending to be live."""
    print("[GPT] Generating AI content ideas", flush=True)
    return _gpt_fallback("gpt")


# ── STRANGE SIGNALS ── real weird/unexplained posts from Reddit JSON ──

# Subreddit → signal "type" used for radar colour/sector.
STRANGE_SUBS = {
    "HighStrangeness":    "Strange",
    "UFOs":               "UFO",
    "aliens":             "UFO",
    "Paranormal":         "Paranormal",
    "Ghosts":             "Paranormal",
    "UnresolvedMysteries":"Unsolved",
    "Glitch_in_the_Matrix":"Glitch",
    "cryptids":           "Cryptid",
    "Thetruthishere":     "Paranormal",
}


def scrape_strange_signals(limit=12):
    """Pull real hot posts from high-strangeness subreddits via Reddit's RSS
    feed (the JSON endpoint is blocked for bots). Returns dicts with real
    titles, subreddits and direct permalinks, in hot order (rank 1 = hottest)."""
    subs = "+".join(STRANGE_SUBS.keys())
    url = f"https://www.reddit.com/r/{subs}/hot.rss?limit=60"
    ns = "http://www.w3.org/2005/Atom"
    try:
        r = requests.get(url, headers={"User-Agent": "TrendCenterBot/1.0"}, timeout=15)
        r.raise_for_status()
        root = ET.fromstring(r.text)
        items, seen = [], set()
        for e in root.findall(f"{{{ns}}}entry"):
            t = e.find(f"{{{ns}}}title")
            l = e.find(f"{{{ns}}}link")
            c = e.find(f"{{{ns}}}category")
            cont = e.find(f"{{{ns}}}content")
            title = (t.text or "").strip() if t is not None else ""
            key = title.lower()
            if not title or key in seen:
                continue
            seen.add(key)
            sub = c.get("term") if c is not None else ""
            link = l.get("href") if l is not None else ""
            raw = cont.text if (cont is not None and cont.text) else ""
            # Pull a real image from the post's RSS content HTML if one exists.
            image_url = ""
            if raw:
                imgs = re.findall(r'<img[^>]+src="([^"]+)"', raw)
                for src in imgs:
                    src = src.replace("&amp;", "&")
                    # prefer real reddit-hosted media/preview images over icons
                    if any(d in src for d in (
                        "preview.redd.it", "i.redd.it", "external-preview.redd.it",
                        "b.thumbs.redditmedia.com", "a.thumbs.redditmedia.com")):
                        image_url = src
                        break
                if not image_url and imgs:
                    image_url = imgs[0].replace("&amp;", "&")
            body = ""
            if raw:
                body = re.sub(r"<[^>]+>", " ", raw)                 # strip HTML
                body = re.split(r"submitted by", body)[0]           # drop RSS boilerplate
                body = re.sub(r"\s+", " ", body).strip()
            items.append({
                "title": title[:160],
                "subreddit": f"r/{sub}",
                "type": STRANGE_SUBS.get(sub, "Strange"),
                "rank": len(items) + 1,
                "permalink": link,
                "selftext": body[:400],
                "image_url": image_url,
                "platform": "reddit",
            })
            if len(items) >= limit:
                break
        print(f"[STRANGE] Got {len(items)} strange posts", flush=True)
        return items
    except Exception as e:
        print(f"[STRANGE] Fetch failed: {e}", flush=True)
        return []


# ── STRANGE SIGNALS (GOOGLE NEWS) ── RSS, no key, not IP-blocked ──

# Search query → signal "type" used for radar colour/sector.
STRANGE_GOOGLE_QUERIES = {
    '"UFO" OR "UAP" OR "unidentified flying object"': "UFO",
    '"alien" sighting OR encounter':                  "UFO",
    'paranormal OR haunting OR poltergeist':          "Paranormal",
    'ghost sighting OR apparition':                   "Paranormal",
    '"unexplained" mystery OR phenomenon':            "Strange",
    'cold case OR unsolved mystery':                  "Unsolved",
    'cryptid OR bigfoot OR "loch ness"':              "Cryptid",
}


def scrape_strange_signals_google(limit=12):
    """Pull strange/unexplained news from Google News RSS search. Google News
    is not IP-blocked from datacenters (unlike Reddit), so this works on
    Railway. Returns dicts in the same shape as scrape_strange_signals()."""
    # Collect a small bucket per query, then round-robin so the radar shows a
    # variety of signal types instead of (e.g.) five UFO items in a row.
    buckets, seen = [], set()
    per_query = max(2, (limit // max(1, len(STRANGE_GOOGLE_QUERIES))) + 1)
    for query, sig_type in STRANGE_GOOGLE_QUERIES.items():
        q = query.replace(" ", "%20").replace('"', "%22")
        url = (
            f"https://news.google.com/rss/search?q={q}%20when:7d"
            "&hl=en-US&gl=US&ceid=US:en"
        )
        bucket = []
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.raise_for_status()
            root = ET.fromstring(r.text)
            for it in root.findall(".//item"):
                if len(bucket) >= per_query:
                    break
                title_el = it.find("title")
                link_el = it.find("link")
                desc_el = it.find("description")
                source_el = it.find("source")
                title = (title_el.text or "").strip() if title_el is not None else ""
                # Google News titles look "Headline - Publisher"; keep the headline.
                headline = re.split(r"\s+-\s+[^-]+$", title)[0].strip() or title
                key = headline.lower()
                if not headline or key in seen:
                    continue
                seen.add(key)
                link = (link_el.text or "").strip() if link_el is not None else ""
                publisher = (source_el.text or "").strip() if source_el is not None else "Google News"
                raw = (desc_el.text or "") if desc_el is not None else ""
                body = re.sub(r"<[^>]+>", " ", raw)
                body = re.sub(r"\s+", " ", body).strip()
                bucket.append({
                    "title": headline[:160],
                    "subreddit": publisher or "Google News",
                    "type": sig_type,
                    "permalink": link,
                    "selftext": body[:400],
                    "image_url": "",
                    "platform": "google",
                })
        except Exception as e:
            print(f"[STRANGE-GOOGLE] Query failed ({sig_type}): {e}", flush=True)
        buckets.append(bucket)

    items = []
    for col in range(per_query):
        for bucket in buckets:
            if col < len(bucket) and len(items) < limit:
                items.append(bucket[col])
        if len(items) >= limit:
            break
    for i, it in enumerate(items):
        it["rank"] = i + 1
    print(f"[STRANGE-GOOGLE] Got {len(items)} strange news items", flush=True)
    return items


# ── STRANGE SIGNALS (FIRECRAWL) ── primary source: real articles + real photos ──
# Firecrawl's /v2/search returns news results with the true publisher URL and a
# photo, so no redirect decoding or og:image fetches are needed. Raw results mix
# in movie reviews, listicles and games, so a cheap gpt-4o-mini pass keeps only
# genuinely strange, real-world reports. A seen-history file stops repeats.
#
# Credit budget (Firecrawl bills 2 credits per search of ≤10 results, 1 per
# scraped page): 8 searches (+ a month-wide retry for thin ones) + 5 article
# scrapes ≈ 21–35 credits per daily drop,
# capped at FIRECRAWL_STRANGE_MAX_RUNS_PER_DAY runs (Rescan included).

FIRECRAWL_API_URL = "https://api.firecrawl.dev/v2"
FIRECRAWL_STRANGE_MAX_RUNS_PER_DAY = 3
STRANGE_SEEN_FILE = data_path("strange_seen.json")  # persistent (see storage.py)
STRANGE_SEEN_DAYS = 45          # a story can't come back for this many days
STRANGE_QUERIES_PER_RUN = 8

# Query bank → signal type. Each day rotates through a different slice so the
# drop pulls from different corners of the weird instead of the same searches.
STRANGE_FC_QUERIES = [
    ("UFO sighting reported", "UFO"),
    ("UAP", "UFO"),
    ("unidentified lights in the sky residents", "UFO"),
    ("unidentified flying object", "UFO"),
    ("ghost sighting caught on camera", "Paranormal"),
    ("poltergeist", "Paranormal"),
    ("paranormal investigators", "Paranormal"),
    ("haunted", "Paranormal"),
    ("cold case new evidence", "Unsolved"),
    ("mysterious disappearance never found", "Unsolved"),
    ("remains identified decades later", "Unsolved"),
    ("unsolved mystery", "Unsolved"),
    ("mysterious booms residents can't explain", "Strange"),
    ("scientists baffled discovery", "Strange"),
    ("strange object washed ashore", "Strange"),
    ("mysterious structure discovered", "Strange"),
    ("unexplained phenomenon", "Strange"),
    ("mysterious signal space", "Strange"),
    ("cryptid sighting", "Cryptid"),
    ("bigfoot sighting", "Cryptid"),
    ("unknown creature spotted", "Cryptid"),
    ("trail camera strange creature", "Cryptid"),
    ("bizarre coincidence", "Glitch"),
    ("time slip", "Glitch"),
]


def _fc_headers():
    h = {"Content-Type": "application/json"}
    key = os.getenv("FIRECRAWL_API_KEY")
    if key:
        h["Authorization"] = f"Bearer {key}"
    return h


def _strange_title_key(title):
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()[:80]


def _load_strange_seen():
    """{"seen": {key: iso_date}, "runs": {date: count}} — pruned to the window."""
    try:
        with open(STRANGE_SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    seen = data.get("seen") or {}
    runs = data.get("runs") or {}
    cutoff = datetime.now().timestamp() - STRANGE_SEEN_DAYS * 86400
    fresh = {}
    for k, v in seen.items():
        try:
            if datetime.fromisoformat(v).timestamp() >= cutoff:
                fresh[k] = v
        except Exception:
            pass
    today = datetime.now().date().isoformat()
    return {"seen": fresh, "runs": {today: runs.get(today, 0)}}


def _save_strange_seen(data):
    try:
        with open(STRANGE_SEEN_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception as e:
        print(f"[STRANGE-FC] seen-history save failed: {e}", flush=True)


def _todays_strange_queries(run_index=0):
    """A different slice of the query bank each day — and for each extra run
    (Rescan) on the same day — wrapping around the bank."""
    # The bank is grouped by type, so step through it with a stride instead of
    # taking neighbours — every day's slice then spans all the types.
    n = len(STRANGE_FC_QUERIES)
    stride = max(1, n // STRANGE_QUERIES_PER_RUN)
    start = (datetime.now().date().toordinal() + run_index * 5) % n
    picks, i = [], 0
    while len(picks) < STRANGE_QUERIES_PER_RUN and i < n * 2:
        q = STRANGE_FC_QUERIES[(start + i * stride + i // (n // stride or 1)) % n]
        if q not in picks:
            picks.append(q)
        i += 1
    return picks


def _fc_news_search(query, limit=8, tbs="qdr:w"):
    """News results for the past week; widens to the past month (one more
    search, 2 credits) when the week is thin. Seen-history still blocks repeats."""
    import time
    for attempt in range(3):                      # back off on rate limits
        r = requests.post(
            f"{FIRECRAWL_API_URL}/search",
            headers=_fc_headers(),
            json={"query": query, "sources": ["news"], "limit": limit, "tbs": tbs},
            timeout=45,
        )
        if r.status_code != 429:
            break
        time.sleep(4 * (attempt + 1))
    r.raise_for_status()
    d = r.json()
    if not d.get("success"):
        raise RuntimeError(d.get("error") or "search failed")
    news = (d.get("data") or {}).get("news") or []
    if len(news) < 3 and tbs == "qdr:w":
        news += _fc_news_search(query, limit, tbs="qdr:m")
    return news


def _fc_article_text(url, max_chars=3000):
    """Main text of one article as markdown (1 credit). '' on any failure."""
    try:
        r = requests.post(
            f"{FIRECRAWL_API_URL}/scrape",
            headers=_fc_headers(),
            json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
            timeout=60,
        )
        r.raise_for_status()
        md = ((r.json().get("data") or {}).get("markdown") or "")
        md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)          # drop images
        md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)       # links → text
        return re.sub(r"\s+", " ", md).strip()[:max_chars]
    except Exception as e:
        print(f"[STRANGE-FC] article scrape failed ({url[:60]}): {e}", flush=True)
        return ""


# Titles with these words are entertainment coverage, not strange events.
_STRANGE_BLOCK = re.compile(
    r"\b(gta|video ?game|gameplay|game|gaming|movie|film|trailer|review|series|"
    r"season|episode|netflix|hulu|streaming|box office|album|song|horoscope|"
    r"zodiac|tarot|ranked|best \d+|\d+ best|top \d+|where to watch|"
    r"how to watch|release date|cast|most notorious|\d+ most|things you|"
    r"facts about|rape|raped|sexual|sex|molest\w*|abuse\w*|minor|child|children|"
    r"teen|toddler|infant)\b", re.I)


def _same_story(a, b):
    """True when two headlines are about the same event (heavy word overlap)."""
    stop = {"the", "a", "an", "of", "in", "on", "at", "to", "and", "has", "have",
            "that", "this", "is", "was", "for", "with", "by", "from", "its", "it"}
    wa = {w for w in _strange_title_key(a).split() if w not in stop and len(w) > 2}
    wb = {w for w in _strange_title_key(b).split() if w not in stop and len(w) > 2}
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.5


def _curate_strange(candidates, limit):
    """gpt-4o-mini picks the most genuinely strange real-world reports and
    assigns each a type. Falls back to search order if the call fails."""
    lines = [f'{i}. [{c["type"]}] {c["title"]} :: {c["selftext"][:200]}'
             for i, c in enumerate(candidates)]
    prompt = (
        "You pick stories for 'Strange Signals', a daily feed of the internet's "
        "weirdest REAL reports: UFO/UAP sightings, paranormal encounters, "
        "unsolved mysteries and cold cases, cryptids, baffling discoveries and "
        "unexplained phenomena.\n\n"
        f"From the candidates below choose up to {limit + 3}, best first. Rules:\n"
        "- KEEP: specific, recent, real-world events or reports that are "
        "genuinely strange, eerie or unexplained.\n"
        "- REJECT: anything about video games, movies, TV, books or music "
        "(including 'mysteries' hidden inside them), reviews, listicles and "
        "'best of' roundups, history retrospectives, opinion pieces, ads and "
        "press releases, horoscopes, anything not actually strange.\n"
        "- REJECT ordinary crime, violence, abuse or tragedy stories that only "
        "mention a spooky place or word — and anything involving children or "
        "sexual crimes. The strangeness must be the story itself.\n"
        "- NEVER pick two stories about the same event, even from different "
        "outlets with different headlines. Mix types where possible.\n"
        "- If few qualify, return fewer.\n\n"
        "Types: UFO, Paranormal, Unsolved, Cryptid, Glitch, Strange.\n\n"
        + "\n".join(lines)
        + '\n\nReturn ONLY JSON: [{"i": <candidate number>, "type": "<Type>"}, ...] '
          "best first."
    )
    try:
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
        )
        picks = _parse_gpt_json(resp.choices[0].message.content)
        out, used = [], set()
        valid_types = {"UFO", "Paranormal", "Unsolved", "Cryptid", "Glitch", "Strange"}
        for p in picks if isinstance(picks, list) else []:
            i = p.get("i") if isinstance(p, dict) else None
            if isinstance(i, int) and 0 <= i < len(candidates) and i not in used:
                used.add(i)
                c = dict(candidates[i])
                if any(_same_story(c["title"], o["title"]) for o in out):
                    continue
                if p.get("type") in valid_types:
                    c["type"] = p["type"]
                out.append(c)
            if len(out) >= limit:
                break
        print(f"[STRANGE-FC] curated {len(out)} of {len(candidates)} candidates", flush=True)
        return out
    except Exception as e:
        print(f"[STRANGE-FC] curation failed, using search order: {e}", flush=True)
        out = []
        for c in candidates:
            if not any(_same_story(c["title"], o["title"]) for o in out):
                out.append(c)
        return out[:limit]


def _mix_types(items, limit, per_type=2):
    """Keep curation order but allow at most `per_type` stories of one type;
    only fill past the cap when there aren't enough other types."""
    out, counts, overflow = [], {}, []
    for c in items:
        t = c.get("type", "Strange")
        if counts.get(t, 0) < per_type:
            out.append(c)
            counts[t] = counts.get(t, 0) + 1
        else:
            overflow.append(c)
    return (out + overflow)[:limit]


def scrape_strange_signals_firecrawl(limit=5):
    """Firecrawl-sourced strange news: rotating searches → no repeats within
    STRANGE_SEEN_DAYS → GPT curation → full article text for the chosen few.
    Returns dicts in the same shape as scrape_strange_signals(), or [] if
    Firecrawl is unavailable / today's run cap is reached."""
    history = _load_strange_seen()
    today = datetime.now().date().isoformat()
    if history["runs"].get(today, 0) >= FIRECRAWL_STRANGE_MAX_RUNS_PER_DAY:
        print("[STRANGE-FC] daily run cap reached — skipping Firecrawl", flush=True)
        return []
    run_index = history["runs"].get(today, 0)
    history["runs"][today] = run_index + 1
    _save_strange_seen(history)

    seen = history["seen"]
    seen_titles = [k for k in seen if "://" not in k]
    candidates, batch_keys = [], set()
    for query, sig_type in _todays_strange_queries(run_index):
        try:
            results = _fc_news_search(query)
        except Exception as e:
            print(f"[STRANGE-FC] search failed ({query}): {e}", flush=True)
            continue
        for n in results:
            url, title = (n.get("url") or "").strip(), (n.get("title") or "").strip()
            key = _strange_title_key(title)
            if not url or not key or key in batch_keys or key in seen or url in seen:
                continue
            if _STRANGE_BLOCK.search(title):
                continue
            if any(_same_story(title, t) for t in seen_titles):
                continue
            batch_keys.add(key)
            domain = re.sub(r"^www\.", "", url.split("/")[2]) if "://" in url else ""
            candidates.append({
                "title": title[:160],
                "subreddit": domain or "News",
                "type": sig_type,
                "permalink": url,
                "selftext": (n.get("snippet") or "")[:400],
                "image_url": n.get("imageUrl") or "",
                "published": n.get("date") or "",
                "platform": "firecrawl",
            })
    if not candidates:
        print("[STRANGE-FC] no new candidates", flush=True)
        return []

    picked = _mix_types(_curate_strange(candidates, limit + 3), limit)
    # Full article text gives the case write-up real facts to work from.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=5) as ex:
        texts = list(ex.map(lambda c: _fc_article_text(c["permalink"]), picked))
    now = datetime.now().isoformat()
    for i, (c, text) in enumerate(zip(picked, texts)):
        c["rank"] = i + 1
        if text:
            c["article_text"] = text
        seen[_strange_title_key(c["title"])] = now
        seen[c["permalink"]] = now
    history["seen"] = seen
    _save_strange_seen(history)
    print(f"[STRANGE-FC] Got {len(picked)} strange stories", flush=True)
    return picked


# ── PER-QUERY SEARCH ── real cross-platform results for INVESTIGATE ──
# Each returns the same trend-dict shape the niche-pulse cards consume:
#   {rank, name, posts, category, url, scraped_at, platform, source:"live"}
# plus a few extra keys the dossier can use (thumbnail, published, source_name).


def _fmt_count(n, unit):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return f"0 {unit}"
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M {unit}"
    if n >= 1_000:
        return f"{n/1_000:.0f}K {unit}"
    return f"{n} {unit}"


@lru_cache(maxsize=512)
def _extract_post_image(raw):
    """Pull a real image URL out of a Reddit RSS <content> HTML blob (free —
    the image is already in the feed we fetched). Cached so repeat content is
    parsed once. Prefers reddit-hosted media over icons."""
    if not raw:
        return ""
    imgs = re.findall(r'<img[^>]+src="([^"]+)"', raw)
    for src in imgs:
        src = src.replace("&amp;", "&")
        if any(d in src for d in (
            "preview.redd.it", "i.redd.it", "external-preview.redd.it",
            "b.thumbs.redditmedia.com", "a.thumbs.redditmedia.com")):
            return src
    return imgs[0].replace("&amp;", "&") if imgs else ""


def _publisher_logo(src_el):
    """Build a browser-loaded publisher icon URL from a Google News <source>
    element's domain, via Google's favicon service (returns a real 128px PNG;
    reliable, costs our server nothing, adds no latency). Returns (icon, "")."""
    domain = ""
    if src_el is not None:
        su = (src_el.get("url") or "").strip()
        domain = re.sub(r"^https?://(www\.)?", "", su).split("/")[0].strip()
    if not domain:
        return "", ""
    return (f"https://www.google.com/s2/favicons?domain={domain}&sz=128", "")


def search_google_news(query, limit=4):
    """Real news headlines for a query via Google News RSS. Free, no key, and
    not datacenter-IP-blocked (works on Railway)."""
    q = query.replace(" ", "%20").replace('"', "%22")
    url = f"https://news.google.com/rss/search?q={q}%20when:30d&hl=en-US&gl=US&ceid=US:en"
    now = datetime.now().isoformat()
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        root = ET.fromstring(r.text)
        results, seen = [], set()
        for it in root.findall(".//item"):
            if len(results) >= limit:
                break
            title_el = it.find("title")
            link_el = it.find("link")
            src_el = it.find("source")
            date_el = it.find("pubDate")
            desc_el = it.find("description")
            title = (title_el.text or "").strip() if title_el is not None else ""
            headline = re.split(r"\s+-\s+[^-]+$", title)[0].strip() or title
            key = headline.lower()
            if not headline or key in seen:
                continue
            seen.add(key)
            publisher = (src_el.text or "").strip() if src_el is not None else "Google News"
            raw = (desc_el.text or "") if desc_el is not None else ""
            blurb = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)).strip()
            logo, favicon = _publisher_logo(src_el)
            results.append({
                "rank": str(len(results) + 1),
                "name": headline[:120],
                "posts": publisher,
                "category": "News",
                "url": (link_el.text or "").strip() if link_el is not None else "",
                "scraped_at": now,
                "platform": "google",
                "source": "live",
                "source_name": publisher,
                "published": (date_el.text or "").strip() if date_el is not None else "",
                "blurb": blurb[:280],
                "thumbnail": logo,            # publisher logo (browser-loaded)
                "thumb_fallback": favicon,    # favicon if the logo 404s
                "thumb_kind": "logo",
            })
        print(f"[SEARCH-GOOGLE] '{query}' -> {len(results)}", flush=True)
        return results
    except Exception as e:
        print(f"[SEARCH-GOOGLE] '{query}' failed: {e}", flush=True)
        return []


def search_youtube(query, limit=4):
    """Real videos for a query via YouTube Data API v3. Two calls: search.list
    for matches, then videos.list for view counts. Returns thumbnails too."""
    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        print("[SEARCH-YOUTUBE] No API key", flush=True)
        return []
    now = datetime.now().isoformat()
    try:
        sr = requests.get(
            "https://www.googleapis.com/youtube/v3/search",
            params={
                "part": "snippet", "q": query, "type": "video",
                "maxResults": limit, "order": "relevance", "regionCode": "US",
                "relevanceLanguage": "en", "key": api_key,
            },
            timeout=15,
        )
        sr.raise_for_status()
        items = sr.json().get("items", [])
        if not items:
            return []
        ids = [it["id"]["videoId"] for it in items if it.get("id", {}).get("videoId")]
        # Second call: real view counts for those video ids.
        stats = {}
        if ids:
            vr = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "statistics", "id": ",".join(ids), "key": api_key},
                timeout=15,
            )
            if vr.status_code == 200:
                for v in vr.json().get("items", []):
                    stats[v["id"]] = v.get("statistics", {})
        results = []
        for it in items:
            vid = it.get("id", {}).get("videoId")
            if not vid:
                continue
            sn = it.get("snippet", {})
            views = stats.get(vid, {}).get("viewCount")
            thumbs = sn.get("thumbnails", {})
            thumb = (thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
            results.append({
                "rank": str(len(results) + 1),
                "name": sn.get("title", "")[:120],
                "posts": _fmt_count(views, "views") if views is not None else sn.get("channelTitle", "YouTube"),
                "category": sn.get("channelTitle", "YouTube"),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "scraped_at": now,
                "platform": "youtube",
                "source": "live",
                "source_name": sn.get("channelTitle", "YouTube"),
                "published": sn.get("publishedAt", ""),
                "blurb": re.sub(r"\s+", " ", sn.get("description", "")).strip()[:280],
                "thumbnail": thumb,           # real 16:9 video thumbnail
                "thumb_fallback": "",
                "thumb_kind": "image",
            })
        print(f"[SEARCH-YOUTUBE] '{query}' -> {len(results)}", flush=True)
        return results
    except Exception as e:
        print(f"[SEARCH-YOUTUBE] '{query}' failed: {e}", flush=True)
        return []


def search_reddit(query, limit=4):
    """Real Reddit posts for a query via search RSS. Works locally; Reddit
    blocks datacenter IPs, so this degrades to [] on Railway (News/YouTube
    carry the result there)."""
    q = query.replace(" ", "+")
    url = f"https://www.reddit.com/search.rss?q={q}&sort=relevance&limit={limit * 2}&t=month"
    ns = "http://www.w3.org/2005/Atom"
    now = datetime.now().isoformat()
    try:
        r = requests.get(url, headers={"User-Agent": "TrendCenterBot/1.0"}, timeout=15)
        r.raise_for_status()
        root = ET.fromstring(r.text)
        results, seen = [], set()
        for e in root.findall(f"{{{ns}}}entry"):
            if len(results) >= limit:
                break
            t = e.find(f"{{{ns}}}title")
            l = e.find(f"{{{ns}}}link")
            c = e.find(f"{{{ns}}}category")
            cont = e.find(f"{{{ns}}}content")
            title = (t.text or "").strip() if t is not None else ""
            key = title.lower()
            if not title or key in seen:
                continue
            seen.add(key)
            sub = c.get("term") if c is not None else "all"
            raw = cont.text if (cont is not None and cont.text) else ""
            blurb = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw))
            blurb = re.split(r"submitted by", blurb)[0].strip()
            results.append({
                "rank": str(len(results) + 1),
                "name": (title[:117] + "...") if len(title) > 120 else title,
                "posts": f"r/{sub}",
                "category": f"r/{sub}",
                "url": l.get("href", "") if l is not None else "",
                "scraped_at": now,
                "platform": "reddit",
                "source": "live",
                "source_name": f"r/{sub}",
                "published": "",
                "blurb": blurb[:280],
                "thumbnail": _extract_post_image(raw),   # real post image (free, from RSS)
                "thumb_fallback": "",
                "thumb_kind": "image",
            })
        print(f"[SEARCH-REDDIT] '{query}' -> {len(results)}", flush=True)
        return results
    except Exception as e:
        print(f"[SEARCH-REDDIT] '{query}' failed: {e}", flush=True)
        return []


# ── TRENDING NOW (Live Intelligence Feed) ───────────────────────
# Real, image-first trending stories across general categories (NOT the
# supernatural Strange Signals). Free, no API key:
#   Google News RSS  ->  per-category top headlines + real publisher links
#   batchexecute decode  ->  resolve Google's redirect to the true publisher URL
#   og:image fetch  ->  the real article photo (falls back gracefully)
# Designed to run behind a shared hourly cache (one fetch warms it for everyone).

# category key -> (display label, source spec). ("topic", X) uses a Google News
# topic feed; ("search", q) uses a Google News search feed.
TRENDING_CATEGORIES = {
    "politics": ("Politics", ("topic", "NATION"),        "#4da8ff"),
    "tech":     ("Tech",     ("topic", "TECHNOLOGY"),    "#A3FF12"),
    "ai":       ("AI",       ("search", "artificial intelligence"), "#c084fc"),
    "business": ("Business", ("topic", "BUSINESS"),      "#fbbf24"),
    "music":    ("Music",    ("search", "music"),        "#f472b6"),
    "space":    ("Space",    ("search", "space exploration NASA"),  "#818cf8"),
    "science":  ("Science",  ("topic", "SCIENCE"),       "#2dd4bf"),
    "gaming":   ("Gaming",   ("search", "video games"),  "#fb7185"),
}


def _gn_feed_url(spec):
    kind, val = spec
    if kind == "topic":
        return (f"https://news.google.com/rss/headlines/section/topic/{val}"
                "?hl=en-US&gl=US&ceid=US:en")
    q = quote_plus(val)
    return (f"https://news.google.com/rss/search?q={q}%20when:7d"
            "&hl=en-US&gl=US&ceid=US:en")


@lru_cache(maxsize=512)
def _gn_decode_url(rss_link):
    """Resolve a Google News article redirect to the real publisher URL via the
    DotsSplashUi batchexecute endpoint. Cached; returns '' if it can't decode."""
    try:
        if "/articles/" not in rss_link:
            return ""
        art_id = rss_link.split("/articles/")[1].split("?")[0]
        page = requests.get(rss_link, headers=HEADERS, timeout=12).text
        sig = re.search(r'data-n-a-sg="([^"]+)"', page)
        ts  = re.search(r'data-n-a-ts="([^"]+)"', page)
        if not (sig and ts):
            return ""
        inner = json.dumps([
            "garturlreq",
            [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1,
              None, None, None, None, None, 0, 1],
             "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
            art_id, ts.group(1), sig.group(1),
        ])
        payload = [[["Fbv4je", inner, None, "generic"]]]
        body = "f.req=" + quote_plus(json.dumps(payload))
        rr = requests.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            headers={**HEADERS,
                     "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
            data=body, timeout=12)
        seg = rr.text.split("garturlres")[-1]
        m = re.search(r'(https?://[^\\"]+)', seg)
        return m.group(1) if m else ""
    except Exception:
        return ""


@lru_cache(maxsize=512)
def _og_image(url):
    """Fetch a page's og:image / twitter:image. Cached; '' on failure."""
    if not url:
        return ""
    try:
        t = requests.get(url, headers=HEADERS, timeout=12).text
        for pat in (
            r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)',
        ):
            m = re.search(pat, t, re.I)
            if m:
                import html as _html
                img = _html.unescape(m.group(1)).strip()
                if img.startswith("//"):
                    img = "https:" + img
                if img.startswith("http"):
                    return img
        return ""
    except Exception:
        return ""


def _time_ago(pubdate):
    """'3h ago' / '2d ago' from an RFC822 pubDate string. '' if unparseable."""
    if not pubdate:
        return ""
    from email.utils import parsedate_to_datetime
    try:
        dt = parsedate_to_datetime(pubdate)
        from datetime import timezone
        now = datetime.now(timezone.utc)
        secs = (now - dt.astimezone(timezone.utc)).total_seconds()
        if secs < 3600:
            return f"{max(1, int(secs // 60))}m ago"
        if secs < 86400:
            return f"{int(secs // 3600)}h ago"
        return f"{int(secs // 86400)}d ago"
    except Exception:
        return ""


def _gn_category_items(spec, limit=6):
    """Raw RSS items for one category: headline, publisher, link, pubDate."""
    try:
        r = requests.get(_gn_feed_url(spec), headers=HEADERS, timeout=12)
        r.raise_for_status()
        root = ET.fromstring(r.text)
        out, seen = [], set()
        for it in root.findall(".//item"):
            if len(out) >= limit:
                break
            title_el = it.find("title"); link_el = it.find("link")
            src_el = it.find("source");  date_el = it.find("pubDate")
            title = (title_el.text or "").strip() if title_el is not None else ""
            headline = re.split(r"\s+-\s+[^-]+$", title)[0].strip() or title
            key = headline.lower()
            if not headline or key in seen:
                continue
            seen.add(key)
            publisher = (src_el.text or "").strip() if src_el is not None else "Google News"
            domain = ""
            if src_el is not None:
                su = (src_el.get("url") or "").strip()
                domain = re.sub(r"^https?://(www\.)?", "", su).split("/")[0].strip()
            out.append({
                "headline": headline[:140],
                "publisher": publisher,
                "rss_link": (link_el.text or "").strip() if link_el is not None else "",
                "published": (date_el.text or "").strip() if date_el is not None else "",
                "favicon": (f"https://www.google.com/s2/favicons?domain={domain}&sz=128"
                            if domain else ""),
            })
        return out
    except Exception as e:
        print(f"[TRENDING] feed {spec} failed: {e}", flush=True)
        return []


def _resolve_card(key, label, color, items):
    """Walk a category's items until one yields a real photo; build a card dict.
    Falls back to the top item (no photo) so a category is never empty."""
    first = None
    for it in items[:4]:
        real = _gn_decode_url(it["rss_link"])
        img = _og_image(real) if real else ""
        card = {
            "category_key": key, "category": label, "color": color,
            "headline": it["headline"], "publisher": it["publisher"],
            "url": real or it["rss_link"],
            "time_ago": _time_ago(it["published"]),
            "image": img, "favicon": it["favicon"],
        }
        if first is None:
            first = card
        if img:
            return card
    return first


def fetch_trending_now():
    """One card per category (8), each pointed at a real article with a real
    photo where the publisher allows it. Parallelized; meant to be cached."""
    from concurrent.futures import ThreadPoolExecutor
    raw = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_gn_category_items, spec): key
                for key, (label, spec, color) in TRENDING_CATEGORIES.items()}
        for fut in futs:
            try:
                raw[futs[fut]] = fut.result()
            except Exception:
                raw[futs[fut]] = []
    cards = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {}
        for key, (label, spec, color) in TRENDING_CATEGORIES.items():
            items = raw.get(key) or []
            if items:
                futs[ex.submit(_resolve_card, key, label, color, items)] = key
        order = list(TRENDING_CATEGORIES.keys())
        results = {}
        for fut in futs:
            try:
                c = fut.result()
                if c:
                    results[futs[fut]] = c
            except Exception:
                pass
    cards = [results[k] for k in TRENDING_CATEGORIES if k in results]
    n_img = sum(1 for c in cards if c.get("image"))
    print(f"[TRENDING] {len(cards)} cards, {n_img} with real photos", flush=True)
    return cards
