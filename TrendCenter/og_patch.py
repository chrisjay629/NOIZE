"""Inject Open Graph / Twitter share-card meta tags into Streamlit's static
index.html so links to Noize render a rich preview (title, description, image)
on iMessage, Discord, Slack, LinkedIn, X, Facebook, etc.

It also swaps Streamlit's crown favicon for the Noize icon (static/favicon.*),
which is what Google shows beside search results.

Streamlit's set_page_config only controls the title + favicon and does so via
client-side JS, which most link-preview crawlers don't execute. This patches the
served HTML shell and static folder directly. app.py calls it on every run, but
it does the work once per process; it is idempotent and fails quietly so it can
never block the app from booting.
"""
import os

SITE_URL = "https://noize-production.up.railway.app"
IMAGE_URL = "https://raw.githubusercontent.com/chrisjay629/NOIZE/master/TrendCenter/static/og_card.png"
TITLE = "Noize — Signal in the noise"
DESCRIPTION = (
    "Real-time trend intelligence for content creators. See what's actually "
    "trending across platforms and turn any trend into ready-to-shoot content "
    "— angle, script, timing, tools, and copy-paste AI prompts, all in one window."
)

MARKER = "<!-- noize-og-tags -->"
ICON_MARKER = "<!-- noize-icons -->"

# Copied over Streamlit's own files, which index.html already links as ./favicon.png.
ICONS = ("favicon.png", "favicon.ico", "apple-touch-icon.png")
ICON_LINKS = f"""    {ICON_MARKER}
    <link rel="icon" type="image/png" sizes="192x192" href="./favicon.png" />
    <link rel="apple-touch-icon" sizes="180x180" href="./apple-touch-icon.png" />
"""

# Google Search Console ownership check (public by design; Google reads it
# from the page to confirm the site belongs to the Search Console account).
GOOGLE_MARKER = "<!-- noize-google-verify -->"
GOOGLE_VERIFY = f"""    {GOOGLE_MARKER}
    <meta name="google-site-verification" content="YyjL1udB2lGvkvIAryFQbkpnwQ2GeGhrJu6CFwnIhl4" />
"""

_done = False

META_BLOCK = f"""    {MARKER}
    <meta name="description" content="{DESCRIPTION}" />
    <meta property="og:type" content="website" />
    <meta property="og:site_name" content="Noize" />
    <meta property="og:title" content="{TITLE}" />
    <meta property="og:description" content="{DESCRIPTION}" />
    <meta property="og:url" content="{SITE_URL}" />
    <meta property="og:image" content="{IMAGE_URL}" />
    <meta property="og:image:width" content="1200" />
    <meta property="og:image:height" content="630" />
    <meta property="og:image:alt" content="Noize — Signal in the noise" />
    <meta name="twitter:card" content="summary_large_image" />
    <meta name="twitter:title" content="{TITLE}" />
    <meta name="twitter:description" content="{DESCRIPTION}" />
    <meta name="twitter:image" content="{IMAGE_URL}" />
"""


def _install_icons(static_dir):
    """Copy the Noize icons into Streamlit's static folder (served at the site root)."""
    src_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
    for name in ICONS:
        try:
            with open(os.path.join(src_dir, name), "rb") as f:
                data = f.read()
            dst = os.path.join(static_dir, name)
            if os.path.exists(dst):
                with open(dst, "rb") as f:
                    if f.read() == data:
                        continue
            with open(dst, "wb") as f:
                f.write(data)
            print(f"[OG] installed {name}", flush=True)
        except Exception as e:
            print(f"[OG] icon {name} skipped (non-fatal): {e}", flush=True)


def patch():
    global _done
    if _done:
        return
    try:
        import streamlit
    except Exception as e:
        print(f"[OG] streamlit import failed, skipping: {e}", flush=True)
        return
    static_dir = os.path.join(os.path.dirname(streamlit.__file__), "static")
    index_path = os.path.join(static_dir, "index.html")
    if not os.path.exists(index_path):
        print(f"[OG] index.html not found at {index_path}, skipping", flush=True)
        _done = True
        return
    _install_icons(static_dir)
    try:
        with open(index_path, "r", encoding="utf-8") as f:
            html = f.read()
        if "</head>" not in html:
            print("[OG] no </head> found, skipping", flush=True)
            _done = True
            return
        before = html
        if MARKER not in html:
            # Make non-JS crawlers show the right title instead of "Streamlit".
            html = html.replace("<title>Streamlit</title>", f"<title>{TITLE}</title>")
            # Inject the share-card meta block right before </head>.
            html = html.replace("</head>", META_BLOCK + "  </head>", 1)
        for marker, block in ((ICON_MARKER, ICON_LINKS), (GOOGLE_MARKER, GOOGLE_VERIFY)):
            if marker not in html:
                html = html.replace("</head>", block + "  </head>", 1)
        if html != before:
            with open(index_path, "w", encoding="utf-8") as f:
                f.write(html)
            print("[OG] share-card, icon and Google verification tags injected into index.html", flush=True)
        _done = True
    except Exception as e:
        print(f"[OG] patch failed (non-fatal): {e}", flush=True)


if __name__ == "__main__":
    patch()
