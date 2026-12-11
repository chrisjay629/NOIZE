"""The Nightly Broadcast: a short nightly audio show of the day's five strange
case files, hosted by Kingston.

Each evening, after the daily case-file drop refreshes (DROP_HOUR in Central
time), the background scheduler calls maybe_build_tonight(). It:

1. writes a script from the drop's source articles in Kingston's voice
   (dry, warm, skeptical; facts only from the sources),
2. speaks each segment in Kingston's voice (agent.kingston_voice_pcm),
3. lays the segments on a soft stereo bed of rain and low drone that ducks
   under the voice, with a short radio-static sting between files,
4. masters the episode to -16 LUFS and saves it as an MP3 in the persistent
   data folder (storage.py), keeping the last KEEP_EPISODES episodes.

Cost per episode: one small GPT call plus about seven minutes of TTS (roughly
ten cents), once a day.
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from storage import data_path

TZ = ZoneInfo("America/Chicago")
DROP_HOUR = 18            # the case-file drop refreshes daily at 6 PM Central
KEEP_EPISODES = 14
MAX_ATTEMPTS_PER_NIGHT = 2  # a failed build retries once, never loops on cost

BROADCAST_DIR = data_path("broadcasts")
INDEX_FILE = os.path.join(BROADCAST_DIR, "episodes.json")

OPENING = ("Good evening. This is Noize, and you're listening to the Nightly "
           "Broadcast. I'm Kingston.")
SIGN_OFF = ("This has been the Nightly Broadcast. I'm Kingston... Keep your eyes "
            "open, and your skepticism closer. Goodnight.")

SR = 44100                # mixing sample rate
LEAD_IN, GAP, TAIL = 4.0, 2.4, 5.0   # seconds of bed before, between, after

_lock = threading.Lock()
_attempts = {}            # broadcast date -> failed attempts (this process)


# ── Schedule ─────────────────────────────────────────────────────

def last_drop_boundary(now=None):
    """The most recent DROP_HOUR (Central) at or before now, timezone-aware."""
    now = (now or datetime.now(TZ)).astimezone(TZ)
    b = now.replace(hour=DROP_HOUR, minute=0, second=0, microsecond=0)
    return b if now >= b else b - timedelta(days=1)


def drop_is_current(generated_at_iso, now=None):
    """True if a drop was generated after the latest daily refresh time.
    generated_at is stored as the server's naive local time."""
    try:
        ts = datetime.fromisoformat(generated_at_iso)
        ts = ts.astimezone(TZ) if ts.tzinfo else ts.astimezone().astimezone(TZ)
        return ts >= last_drop_boundary(now)
    except Exception:
        return False


# ── Episode index ────────────────────────────────────────────────

def load_episodes():
    """Episodes newest first: [{date, title, file, duration_sec, cases, transcript}]."""
    try:
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
            eps = json.load(f)
        return [e for e in eps if os.path.exists(os.path.join(BROADCAST_DIR, e.get("file", "")))]
    except Exception:
        return []


def episode_path(ep):
    return os.path.join(BROADCAST_DIR, ep["file"])


def _save_episode(ep):
    eps = [e for e in load_episodes() if e["date"] != ep["date"]]
    eps = sorted([ep] + eps, key=lambda e: e["date"], reverse=True)
    for old in eps[KEEP_EPISODES:]:
        try:
            os.remove(episode_path(old))
        except OSError:
            pass
    tmp = INDEX_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(eps[:KEEP_EPISODES], f)
    os.replace(tmp, INDEX_FILE)


# ── Script ───────────────────────────────────────────────────────

_VERDICTS = ("Explained", "Unexplained", "Suspicious", "Developing")


def _case_brief(i, s):
    src_text = (s.get("article_text") or s.get("selftext") or s.get("summary") or "").strip()
    return (f"FILE {i}\n"
            f"Headline: {s.get('title') or s.get('case_headline') or ''}\n"
            f"Category: {s.get('type') or 'Strange'}\n"
            f"Outlet (website): {s.get('subreddit') or 'unknown'}\n"
            f"Published: {s.get('published') or 'recently'}\n"
            f"Source text:\n{src_text[:2200]}\n")


def _script_prompt(cases, spoken_date):
    briefs = "\n".join(_case_brief(i, s) for i, s in enumerate(cases, 1))
    n = len(cases)
    return f"""You are Kingston, host of the Nightly Broadcast from NOIZE: a short late-night
audio show about real, strange news stories. Tonight is {spoken_date}.

Kingston's voice: warm, low-key and intelligent. A dry, affectionate wit; amused by
mysteries and gently skeptical of official explanations, but never mocking witnesses,
victims or ordinary people. Curious, not credulous.

Write tonight's script from the {n} files below.

FACTS (strict):
- Use only facts found in each file's source text. Never invent names, numbers,
  quotes, places, dates or details.
- Attribute naturally ("according to the local paper", "the station reports").
  Refer to the outlet by a natural spoken name, never read a web address.
- If something is unconfirmed or disputed in the source, say so. Never call a
  story a hoax unless the source does.

REAL CRIMES, DEATHS AND ACCUSED PEOPLE:
- If a file involves a crime, a death, a missing person or someone accused of
  wrongdoing, drop the jokes for that file: plain, respectful, no wry closing line.
- Someone charged or arrested is "accused" or "charged", never guilty. Don't
  imply guilt, and don't call the case solved or closed unless there's a conviction.
  Its verdict is "Developing" unless the source reports a conviction.

WRITE FOR THE EAR:
- Write the show's name as "Noize" (never all capitals).
- Short sentences, contractions, talk to "you". No markdown, lists, emojis,
  sound cues, stage directions or URLs. Spell numbers the way they're said.
- Use "..." sparingly for a dramatic pause. Put the punchline at the end of a sentence.
- The scarier the detail, the plainer and quieter the wording.

STRUCTURE:
- "intro" (70-100 words): start with exactly "{OPENING}", say tonight's date,
  then tease tonight's files in one or two lines.
- "cases": one per file, in the given order, each 130-170 words. Start with
  "File one." / "File two." and so on. Hook, what happened, the obvious or
  official explanation, what doesn't quite fit. End with one sentence that
  includes "Verdict:" and one of: {", ".join(_VERDICTS)}, plus a wry closing line
  (except for real crimes and deaths, see above).
- "outro" (45-75 words): a quick look back at tonight's files, remind listeners
  every case file is on the Noize website, then end with exactly "{SIGN_OFF}"
- "title": a short, intriguing episode title (max 7 words).

Return JSON only:
{{"title": "...", "intro": "...", "cases": [{{"script": "...", "verdict": "Unexplained"}}], "outro": "..."}}

{briefs}"""


def write_script(cases, spoken_date):
    """GPT writes tonight's script. Returns {title, intro, cases[{script, verdict}], outro}."""
    from agent import client
    prompt = _script_prompt(cases, spoken_date)
    last_err = None
    for model, extra in (("gpt-5.4-mini", {"reasoning_effort": "low"}),
                         ("gpt-4o-mini", {"temperature": 0.8})):
        try:
            resp = client.chat.completions.create(
                model=model, messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"}, **extra)
            data = json.loads(resp.choices[0].message.content)
            segs = data.get("cases") or []
            if len(segs) != len(cases) or not data.get("intro") or not data.get("outro"):
                raise ValueError(f"incomplete script from {model}")
            for c in segs:
                if c.get("verdict") not in _VERDICTS:
                    c["verdict"] = "Unexplained"
            if SIGN_OFF.split("...")[0].strip() not in data["outro"]:
                data["outro"] = data["outro"].rstrip() + " " + SIGN_OFF
            data["model"] = model
            return data
        except Exception as e:
            last_err = e
            print(f"[BROADCAST] script via {model} failed: {e}", flush=True)
    raise RuntimeError(f"script generation failed: {last_err}")


# ── Audio ────────────────────────────────────────────────────────

def _silence(f, seconds):
    remaining = int(SR * seconds) * 2
    chunk = b"\x00" * 65536
    while remaining > 0:
        n = min(remaining, len(chunk))
        f.write(chunk[:n])
        remaining -= n


def _assemble_voice(seg_files, voice_path):
    """Concatenate processed segments with bed-only gaps. Returns
    (total_seconds, [sting start times])."""
    stings, t = [], LEAD_IN
    with open(voice_path, "wb") as out:
        _silence(out, LEAD_IN)
        for i, path in enumerate(seg_files):
            with open(path, "rb") as seg:
                shutil.copyfileobj(seg, out)
            t += os.path.getsize(path) / (SR * 2)
            if i < len(seg_files) - 1:
                stings.append(t + 0.25)
                _silence(out, GAP)
                t += GAP
        _silence(out, TAIL)
        t += TAIL
    return t, stings


def _mix(ffmpeg, voice_path, total, stings, out_wav):
    """Voice over a ducking rain + drone bed, with radio-static stings."""
    k = len(stings)
    sting_chain = ""
    if k:
        delays = "".join(
            f"[sx{i}]adelay=delays={int(s * 1000)}:all=1[sd{i}];" for i, s in enumerate(stings))
        sting_chain = (
            "[5:a]highpass=f=500,bandpass=f=1500:width_type=q:w=0.7,afade=t=in:d=0.45,"
            "afade=t=out:st=0.6:d=0.9,volume=0.5[sn];"
            "[6:a]afade=t=in:d=0.02,afade=t=out:st=0.1:d=1.3,volume=0.55[sb];"
            "[sn][sb]amix=inputs=2:normalize=0,aformat=channel_layouts=stereo,"
            f"asplit={k}" + "".join(f"[sx{i}]" for i in range(k)) + ";" + delays +
            "".join(f"[sd{i}]" for i in range(k)) +
            f"amix=inputs={k}:normalize=0,apad=whole_dur={total:.2f}[stings];")
    graph = (
        "[1:a]highpass=f=250,lowpass=f=1600,volume=0.3[rl];"
        "[2:a]highpass=f=250,lowpass=f=1600,volume=0.3[rr];"
        "[rl][rr]join=inputs=2:channel_layout=stereo,afade=t=in:d=2[rain];"
        "[3:a]volume=0.5,tremolo=f=0.15:d=0.6[d1];[4:a]volume=0.3,tremolo=f=0.11:d=0.5[d2];"
        "[d1][d2]amix=inputs=2:normalize=0,afade=t=in:d=3,aformat=channel_layouts=stereo[drone];"
        "[rain][drone]amix=inputs=2:normalize=0[bed];"
        "[0:a]aformat=channel_layouts=stereo,asplit=2[v1][v2];"
        "[bed][v1]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=600[ducked];"
        + sting_chain +
        (f"[ducked][v2][stings]amix=inputs=3" if k else "[ducked][v2]amix=inputs=2") +
        f":normalize=0:duration=longest,afade=t=out:st={total - 4:.2f}:d=4[out]")
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-y",
           "-f", "s16le", "-ar", str(SR), "-ac", "1", "-i", voice_path,
           "-f", "lavfi", "-i", f"anoisesrc=color=brown:amplitude=0.5:duration={total:.2f}:seed=11:sample_rate={SR}",
           "-f", "lavfi", "-i", f"anoisesrc=color=brown:amplitude=0.5:duration={total:.2f}:seed=29:sample_rate={SR}",
           "-f", "lavfi", "-i", f"sine=frequency=55:duration={total:.2f}:sample_rate={SR}",
           "-f", "lavfi", "-i", f"sine=frequency=82.4:duration={total:.2f}:sample_rate={SR}",
           "-f", "lavfi", "-i", f"anoisesrc=color=pink:amplitude=0.6:duration=1.6:sample_rate={SR}",
           "-f", "lavfi", "-i", f"sine=frequency=65.4:duration=1.6:sample_rate={SR}",
           "-filter_complex", graph, "-map", "[out]", "-t", f"{total:.2f}", out_wav]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError("mix failed: " + r.stderr.decode(errors="ignore")[-400:])


def _master_mp3(ffmpeg, wav, mp3):
    """Two-pass loudness normalisation to -16 LUFS, then 128 kbps stereo MP3."""
    import re
    target = "loudnorm=I=-16:TP=-1.5:LRA=11"
    probe = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", wav, "-af",
                            target + ":print_format=json", "-f", "null", "-"],
                           capture_output=True, timeout=600)
    m = re.search(rb"\{[^{}]*\"input_i\"[^{}]*\}", probe.stderr)
    if probe.returncode != 0 or not m:
        raise RuntimeError("loudness measurement failed")
    ln = json.loads(m.group(0))
    af = (f"{target}:measured_I={ln['input_i']}:measured_TP={ln['input_tp']}:"
          f"measured_LRA={ln['input_lra']}:measured_thresh={ln['input_thresh']}:"
          f"offset={ln['target_offset']}:linear=true,aresample={SR}")
    r = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-y", "-i", wav, "-af", af,
                        "-c:a", "libmp3lame", "-b:a", "128k", "-ac", "2",
                        "-id3v2_version", "3", "-metadata", "artist=NOIZE",
                        "-metadata", "album=The Nightly Broadcast", "-f", "mp3", mp3],
                       capture_output=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError("mp3 encode failed")


def produce_audio(script, out_mp3):
    """Speak every segment, mix and master. Returns duration in seconds."""
    from agent import kingston_voice_pcm, _ffmpeg_exe
    ffmpeg = _ffmpeg_exe()
    if not ffmpeg:
        raise RuntimeError("ffmpeg unavailable")
    texts = [script["intro"]] + [c["script"] for c in script["cases"]] + [script["outro"]]
    with tempfile.TemporaryDirectory(prefix="noize_bc_") as tmp:
        def speak(item):
            i, text = item
            path = os.path.join(tmp, f"seg{i:02d}.raw")
            with open(path, "wb") as f:
                f.write(kingston_voice_pcm(text, ffmpeg))
            return path
        with ThreadPoolExecutor(max_workers=3) as ex:
            seg_files = list(ex.map(speak, enumerate(texts)))
        voice = os.path.join(tmp, "voice.raw")
        total, stings = _assemble_voice(seg_files, voice)
        for p in seg_files:
            os.remove(p)
        wav = os.path.join(tmp, "mix.wav")
        _mix(ffmpeg, voice, total, stings, wav)
        os.remove(voice)
        part = out_mp3 + ".part"
        _master_mp3(ffmpeg, wav, part)
        os.replace(part, out_mp3)
    return total


# ── Build ────────────────────────────────────────────────────────

def _spoken_date(d):
    """'Thursday, December 10th', so the voice reads an ordinal."""
    n = d.day
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return d.strftime("%A, %B ") + f"{n}{suffix}"


def build_episode(signals, boundary):
    """Write, voice, mix and save one episode for the broadcast night `boundary`."""
    cases = [s for s in signals if (s.get("article_text") or s.get("selftext")
                                    or s.get("summary"))][:5]
    if len(cases) < 3:
        raise RuntimeError("not enough source material for an episode")
    date = boundary.date().isoformat()
    t0 = datetime.now()
    script = write_script(cases, _spoken_date(boundary))
    os.makedirs(BROADCAST_DIR, exist_ok=True)
    fname = f"noize-nightly-{date}.mp3"
    duration = produce_audio(script, os.path.join(BROADCAST_DIR, fname))
    ep = {
        "date": date,
        "title": (script.get("title") or "Tonight's Files").strip(),
        "file": fname,
        "duration_sec": round(duration),
        "created_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "model": script.get("model"),
        "cases": [{
            "rank": i,
            "headline": s.get("case_headline") or s.get("title") or "",
            "source": s.get("subreddit") or "",
            "url": s.get("permalink") or "",
            "type": s.get("type") or "",
            "verdict": c.get("verdict", "Unexplained"),
        } for i, (s, c) in enumerate(zip(cases, script["cases"]), 1)],
        "transcript": [script["intro"]] + [c["script"] for c in script["cases"]] + [script["outro"]],
    }
    _save_episode(ep)
    print(f"[BROADCAST] episode {date} ready: \"{ep['title']}\", "
          f"{ep['duration_sec'] // 60}:{ep['duration_sec'] % 60:02d}, "
          f"built in {(datetime.now() - t0).seconds}s", flush=True)
    return ep


def maybe_build_tonight(load_drop):
    """Called by the background scheduler. Builds tonight's episode once the
    day's drop has refreshed. `load_drop()` returns (generated_at_iso, signals)."""
    boundary = last_drop_boundary()
    date = boundary.date().isoformat()
    if any(e["date"] == date for e in load_episodes()):
        return None
    if _attempts.get(date, 0) >= MAX_ATTEMPTS_PER_NIGHT:
        return None
    drop = load_drop()
    if not drop or not drop[1] or not drop_is_current(drop[0]):
        return None
    if not _lock.acquire(blocking=False):
        return None
    try:
        if any(e["date"] == date for e in load_episodes()):
            return None
        return build_episode(drop[1], boundary)
    except Exception as e:
        _attempts[date] = _attempts.get(date, 0) + 1
        print(f"[BROADCAST] build for {date} failed "
              f"(attempt {_attempts[date]}/{MAX_ATTEMPTS_PER_NIGHT}): {e}", flush=True)
        return None
    finally:
        _lock.release()
