"""Kingston reads along with his narration.

static/kingston_read.webp is a strip of 42 transparent 160px frames (12 fps)
cut from the investigation sprite animation:

    0-4   looks at you          5-17  lowers his head, raises the case book
    18-23 reads, head down      24-29 reads, head tilted
    30-35 turns the page        36-41 glances up, goggles glowing green

An element with class `kread` shows frame 0. While the <audio> inside the same
`.kr-host` plays, a small page script adds `on`, which plays the intro once and
then a reading loop (sways, turns a page, one green-eyed glance per cycle).
Pausing or finishing drops `on` and he looks back at you.

One image and CSS steps, rather than a <video>, because it is transparent and
looks the same in every browser (Safari can't show a transparent WebM), and a
CSS animation can be started and stopped with the audio.
"""

FRAMES = 42
FPS = 12


def _sway(a, b):
    """Frames a..b and back, for a gentle reading sway."""
    return list(range(a, b + 1)) + list(range(b - 1, a, -1))


_INTRO = list(range(5, 18))
_DOWN, _TILT = _sway(18, 23), _sway(24, 29)
_FLIP = list(range(30, 36))
_GLANCE = list(range(36, 42)) + [41] * 3
_LOOP = _DOWN * 2 + _TILT * 2 + _FLIP + _DOWN * 2 + _TILT + _FLIP + _DOWN + _GLANCE


def _keyframes(name, seq):
    def pos(k):
        return f"{k * 100 / (FRAMES - 1):.4f}% 0"
    n = len(seq)
    steps = "".join(f"{i * 100 / n:.3f}%{{background-position:{pos(k)}}}" for i, k in enumerate(seq))
    return f"@keyframes {name}{{{steps}100%{{background-position:{pos(seq[-1])}}}}}"


_INTRO_SEC = len(_INTRO) / FPS
_LOOP_SEC = len(_LOOP) / FPS
_KEYFRAMES = _keyframes("kr-in", _INTRO) + _keyframes("kr-loop", _LOOP)


def css(sprite_url):
    """The <style> block for .kread elements, given the sprite's URL."""
    return (
        "<style>"
        ".st-key-kr_assets{position:absolute!important;width:0!important;height:0!important;"
        "overflow:hidden!important;}"
        f".kread{{flex-shrink:0;width:var(--kr,58px);height:var(--kr,58px);"
        f"background:url('{sprite_url}') 0 0/{FRAMES * 100}% 100% no-repeat;}}"
        f".kread.on{{animation:kr-in {_INTRO_SEC:.4f}s steps(1,end) forwards,"
        f"kr-loop {_LOOP_SEC:.4f}s steps(1,end) {_INTRO_SEC:.4f}s infinite;"
        "filter:drop-shadow(0 0 9px rgba(163,255,18,0.28));}"
        "@media (prefers-reduced-motion:reduce){.kread.on{animation:none;}}"
        f"{_KEYFRAMES}"
        "</style>"
    )


# Runs in a zero-height components.html frame and installs one listener set on
# the page itself (so it survives reruns and works for players added later).
# Media events don't bubble, so it listens in the capture phase.
INSTALL_HTML = """<script>
(function () {
  var P = window.parent;
  if (!P || P.__kingstonReader) return;
  function install() {
    if (window.__kingstonReader) return;
    window.__kingstonReader = true;
    function sync(e) {
      var a = e.target;
      if (!a || a.tagName !== 'AUDIO' || !a.closest) return;
      var host = a.closest('.kr-host');
      var k = host && host.querySelector('.kread');
      if (!k) return;
      var on = !a.paused && !a.ended;
      if (on && !k.classList.contains('on')) {
        k.classList.add('on');
      } else if (!on) {
        k.classList.remove('on');
      }
    }
    ['play', 'playing', 'pause', 'ended', 'emptied', 'abort'].forEach(function (t) {
      document.addEventListener(t, sync, true);
    });
  }
  var s = P.document.createElement('script');
  s.textContent = '(' + install.toString() + ')();';
  P.document.head.appendChild(s);
})();
</script>"""
