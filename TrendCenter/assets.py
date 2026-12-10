"""Process-wide image assets.

app.py is re-executed for every visitor and every rerun, so anything it builds
at the top level is rebuilt per session. Embedding background images as base64
data URIs meant every session held its own multi-MB copies of them (st.cache_data
also hands each caller a fresh unpickled copy), and that memory was never given
back — the main cause of the multi-GB memory bill on Railway.

Here the compressed bytes are built once per process (this module is imported
once), and pages reference them through Streamlit's media manager as short
/media/... URLs. The manager stores each file once by content hash, so every
session shares the same bytes, and the page itself stays small.
"""
import base64
import functools
import io

_ONCE = {}


def once(key, build):
    """Compute build() the first time `key` is asked for, then reuse it."""
    if key not in _ONCE:
        _ONCE[key] = build()
    return _ONCE[key]


@functools.lru_cache(maxsize=None)
def jpeg_bytes(path, max_width=1400, quality=68):
    """Resize + JPEG-compress an image file once per process. b'' on failure."""
    try:
        from PIL import Image
        img = Image.open(path)
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        if img.width > max_width:
            ratio = max_width / img.width
            img = img.resize((max_width, int(img.height * ratio)), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue()
    except Exception as e:
        print(f"[IMG] {path}: {e}", flush=True)
        return b""


def media_url(data, mime, name):
    """Register bytes with Streamlit's media manager for the current session and
    return its /media/ URL. Falls back to a data URI outside a Streamlit run."""
    if not data:
        return ""
    try:
        from streamlit import runtime
        if runtime.exists():
            return runtime.get_instance().media_file_mgr.add(data, mime, f"asset.{name}")
    except Exception as e:
        print(f"[IMG] media register failed for {name}: {e}", flush=True)
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def image_url(path, max_width=1400, quality=68):
    """URL for a compressed copy of a static image (shared across sessions)."""
    return media_url(jpeg_bytes(path, max_width, quality), "image/jpeg", path)
