#!/usr/bin/env python3
"""Word-by-word burned captions that never move.

Reads word timings (JSON) or sentence subtitles (SRT) and writes an ASS file for
libass. Each word appears at the moment it is spoken, earlier words stay where
they are, and the whole sentence leaves together. With --burn it also renders the
captions into a video with ffmpeg.

The trick that keeps words still: every event contains the FULL sentence, and the
words that have not been spoken yet are fully transparent. The layout engine
therefore breaks lines the same way in every event.

Input JSON, any of:
  [{"w": "Hello", "s": 0.50, "e": 0.90}, ...]
  [{"word": "Hello", "start": 0.50, "end": 0.90}, ...]
  {"words": [...]}                       (either key style)
  {"segments": [{"words": [...]}, ...]}  (Whisper style)

The text is never changed: case, punctuation and hyphens stay as given.

Exit codes: 0 done, 1 ffmpeg failed, 2 bad input or bad option.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

LINGER = 0.25          # seconds a sentence stays after its last word (keep it <= 0.3)
FADE_OUT_MS = 100
APPEAR_MS = 60         # a new word fades in over this time
SENTENCE_END = ".?!:…。？！"
CLOSERS = "\"')]}”’»"
# Layout numbers were chosen on a 1920x1080 frame and are scaled from it.
BOTTOM_LIMIT = 880 / 1080.0    # captions stay above the player's progress bar
SIDE_MARGIN = 210 / 1920.0     # 1500 px text width on a 1920 px frame


class CaptionError(Exception):
    pass


# ------------------------------------------------------------------ input
def _number(value, what):
    try:
        return float(value)
    except (TypeError, ValueError):
        raise CaptionError("%s is not a number: %r" % (what, value))


def words_from_json(data):
    if isinstance(data, dict):
        if "words" in data:
            data = data["words"]
        elif "segments" in data:
            data = [w for seg in data["segments"] for w in seg.get("words", [])]
        else:
            raise CaptionError('the JSON object needs a "words" or "segments" key')
    if not isinstance(data, list):
        raise CaptionError("expected a list of words")
    out = []
    for i, item in enumerate(data, 1):
        if not isinstance(item, dict):
            raise CaptionError("word %d is not an object: %r" % (i, item))
        word = item.get("w", item.get("word"))
        start = item.get("s", item.get("start"))
        end = item.get("e", item.get("end"))
        if word is None or start is None or end is None:
            raise CaptionError("word %d needs a word, a start and an end: %r" % (i, item))
        word = str(word).strip()
        if not word:
            continue
        start, end = _number(start, "start of word %d" % i), _number(end, "end of word %d" % i)
        if start < 0 or end < start:
            raise CaptionError("word %d (%r) has a negative start or ends before it starts" % (i, word))
        if out and start < out[-1]["s"]:
            raise CaptionError("word %d (%r) starts before the word in front of it; sort the list" % (i, word))
        out.append({"w": word, "s": start, "e": end, "brk": False})
    return out


def _srt_time(text):
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", text.strip())
    if not m:
        raise CaptionError("cannot read SRT time: %r" % text)
    h, mi, s, ms = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000.0


def words_from_srt(content):
    """Sentence-level SRT: word times are ESTIMATED from character counts."""
    out = []
    for block in re.split(r"\n\s*\n", content.replace("\r\n", "\n").strip()):
        lines = [x for x in block.split("\n") if x.strip()]
        idx = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if idx is None:
            continue
        left, right = [x.strip() for x in lines[idx].split("-->")[:2]]
        t0, t1 = _srt_time(left), _srt_time(right.split()[0] if right else "")
        words = " ".join(lines[idx + 1:]).split()
        if not words or t1 <= t0:
            continue
        weights = [len(w) + 1 for w in words]    # +1 for the space
        total = float(sum(weights))
        t = t0
        for w, weight in zip(words, weights):
            d = (t1 - t0) * weight / total
            out.append({"w": w, "s": t, "e": t + d, "brk": False})
            t += d
        out[-1]["e"] = t1
        out[-1]["brk"] = True                    # every SRT cue ends a sentence
    return out


# ------------------------------------------------------------------ sentences
def ends_sentence(word, extra=""):
    core = word.rstrip(CLOSERS)
    return bool(core) and core[-1] in SENTENCE_END + extra


def split_sentences(words, extra="", max_words=12):
    sentences, cur = [], []
    for w in words:
        cur.append(w)
        if w.get("brk") or ends_sentence(w["w"], extra):
            sentences.append(cur)
            cur = []
    if cur:
        sentences.append(cur)
    result = []
    for s in sentences:                          # long ones: cut at a comma, else at the limit
        while len(s) > max_words:
            cut = max_words
            for i in range(max_words, max_words // 2, -1):
                if s[i - 1]["w"].rstrip(CLOSERS).endswith((",", ";")):
                    cut = i
                    break
            result.append(s[:cut])
            s = s[cut:]
        if s:
            result.append(s)
    return result


# ------------------------------------------------------------------ ASS
def centiseconds(t):
    return max(0, int(round(t * 100)))


def ass_time(c):
    return "%d:%02d:%02d.%02d" % (c // 360000, (c % 360000) // 6000, (c % 6000) // 100, c % 100)


def escape(word):
    # "{" starts an override block in ASS and a backslash starts a command.
    return word.replace("\\", "\\⁠").replace("{", "\\{").replace("}", "\\}")


def bgr(hex_colour):
    h = hex_colour.lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", h):
        raise CaptionError("a colour must be six hex digits, RRGGBB: %r" % hex_colour)
    return "&H00%s%s%s&" % (h[4:6], h[2:4], h[0:2])


def build_ass(sentences, width=1920, height=1080, font="Georgia", size=None, bold=True,
              colour="FFFFFF", outline=None, position=74.0, faint=0.5, underline=False,
              underline_colour="F2C230", estimated=False):
    unit = min(width, height) / 1080.0
    size = size or int(round(50 * unit))
    outline = 3.2 * unit if outline is None else outline
    if size < 8:
        raise CaptionError("the font size is too small: %d" % size)
    faint = max(0.0, min(1.0, faint))
    pale = "&H%02X&" % int(round(faint * 0.85 * 255))
    limit = int(round(height * BOTTOM_LIMIT))
    y = int(min(height * position / 100.0 + size * 0.6, limit - 6 * unit))
    margin = int(round(width * SIDE_MARGIN))

    lines = [
        "[Script Info]",
        "; written by karaoke_ass.py" + (" (ESTIMATED word times)" if estimated else ""),
        "ScriptType: v4.00+",
        "PlayResX: %d" % width,
        "PlayResY: %d" % height,
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: None",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Cap,%s,%d,%s,&H00FFFFFF,&H00000000,&H90000000,%d,0,0,0,100,100,0,0,1,%.1f,%.1f,2,%d,%d,%d,1"
        % (font, size, bgr(colour), -1 if bold else 0, outline, 2.0 * unit, margin, margin, height - y),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for si, sentence in enumerate(sentences):
        words = [escape(w["w"]) for w in sentence]
        n = len(words)
        starts = [centiseconds(w["s"]) for w in sentence]
        end = max(centiseconds(sentence[-1]["e"] + LINGER), starts[-1] + 10)
        if si + 1 < len(sentences):
            end = min(end, max(starts[-1] + 1, centiseconds(sentences[si + 1][0]["s"])))
        if underline:
            uy = int(min(y + 16 * unit, limit))
            x0, x1 = int(width / 2 - 380 * unit), int(width / 2 + 380 * unit)
            curve = "m %d %d b %d %d %d %d %d %d" % (
                x0, uy, x0 + int(250 * unit), uy - int(8 * unit),
                x1 - int(300 * unit), uy + int(14 * unit), x1, uy + int(4 * unit))
            lines.append("Dialogue: 0,%s,%s,Cap,,0,0,0,,{\\an7\\pos(0,0)\\fad(0,%d)\\1c%s\\bord0\\shad0\\p1}%s{\\p0}"
                         % (ass_time(starts[0]), ass_time(end), FADE_OUT_MS, bgr(underline_colour), curve))
        for k in range(n):
            if k + 1 < n:
                if starts[k + 1] <= starts[k]:
                    continue                     # same centisecond: shown with the next word
                stop = starts[k + 1]
            else:
                stop = end
            span_ms = (stop - starts[k]) * 10
            t1 = max(APPEAR_MS + 20, int(0.45 * span_ms))
            t2 = max(t1 + 40, min(span_ms, 600))
            t2 = min(t2, max(span_ms, 1))
            t1 = min(t1, max(t2 - 1, 0))
            if faint <= 0.0:
                tag = "{\\alpha&H00&}"
            else:
                tag = "{\\alpha&HFF&\\t(0,%d,\\alpha&H00&\\1a%s)\\t(%d,%d,\\1a&H00&)}" % (APPEAR_MS, pale, t1, t2)
            text = " ".join(words[:k])
            text = (text + " " if text else "") + tag + words[k]
            if k + 1 < n:
                text += "{\\alpha&HFF&} " + " ".join(words[k + 1:])
            head = "{\\an2\\pos(%d,%d)" % (width // 2, y)
            if stop == end:
                head += "\\fad(0,%d)" % min(FADE_OUT_MS, max(1, span_ms))
            lines.append("Dialogue: 1,%s,%s,Cap,,0,0,0,,%s}%s" % (ass_time(starts[k]), ass_time(stop), head, text))
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ ffmpeg
def video_size(path):
    if not shutil.which("ffprobe"):
        raise CaptionError("ffprobe was not found; give --size WIDTHxHEIGHT")
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:stream_side_data=rotation", "-of", "json", path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        stream = json.loads(r.stdout)["streams"][0]
        w, h = int(stream["width"]), int(stream["height"])
    except (ValueError, KeyError, IndexError):
        raise CaptionError("no video stream found in %s" % path)
    rotation = next((int(d.get("rotation", 0)) for d in stream.get("side_data_list", []) if "rotation" in d), 0)
    return (h, w) if abs(rotation) % 180 == 90 else (w, h)


def filter_value(path):
    """Escape a path for use inside an ffmpeg filter option (Windows drive colons included)."""
    p = path.replace("\\", "/")
    p = p.replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:")
    for ch in "\\'[],;":
        p = p.replace(ch, "\\" + ch)
    return p


def burn(ass_path, video, output, fonts_dir=None, crf=18, preset="medium"):
    if not shutil.which("ffmpeg"):
        raise CaptionError("ffmpeg was not found on PATH")
    vf = "ass=" + filter_value(os.path.abspath(ass_path))
    if fonts_dir:
        vf += ":fontsdir=" + filter_value(os.path.abspath(fonts_dir))
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", video, "-vf", vf, "-c:v", "libx264", "-crf", str(crf),
           "-preset", preset, "-pix_fmt", "yuv420p", "-c:a", "copy", output]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


# ------------------------------------------------------------------ command line
def parse_size(text):
    m = re.fullmatch(r"(\d{2,5})x(\d{2,5})", text.lower())
    if not m:
        raise CaptionError("--size must look like 1920x1080, not %r" % text)
    return int(m.group(1)), int(m.group(2))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Word-by-word captions that never move (ASS + ffmpeg).")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--words", help="word timing JSON")
    src.add_argument("--srt", help="sentence SRT; word times are estimated")
    ap.add_argument("--output", "-o", required=True, help="ASS file to write")
    ap.add_argument("--burn", metavar="VIDEO", help="also burn the captions into this video")
    ap.add_argument("--burn-output", metavar="FILE", help="video to write (default: VIDEO_captioned.mp4)")
    ap.add_argument("--size", help="frame size WIDTHxHEIGHT (default: from --burn video, else 1920x1080)")
    ap.add_argument("--font", default="Georgia", help="font family name (default: Georgia)")
    ap.add_argument("--fonts-dir", help="folder with extra font files for libass")
    ap.add_argument("--font-size", type=int, help="default: 50 on a 1080p frame, scaled to the short side")
    ap.add_argument("--outline", type=float, help="black outline width (default: 3.2 on 1080p)")
    ap.add_argument("--colour", default="FFFFFF", help="text colour RRGGBB")
    ap.add_argument("--position", type=float, default=74.0, help="vertical place of the line, percent of height (default 74)")
    ap.add_argument("--faint", type=float, default=0.5, help="how faint a new word starts, 0 to 1; 0 turns it off (default 0.5)")
    ap.add_argument("--max-words", type=int, default=12, help="longest sentence on screen (default 12)")
    ap.add_argument("--sentence-end", default="", help="extra characters that end a sentence, for example ';'")
    ap.add_argument("--regular", action="store_true", help="not bold")
    ap.add_argument("--underline", action="store_true", help="draw a curved line under each sentence")
    ap.add_argument("--underline-colour", default="F2C230", help="RRGGBB (default F2C230)")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    a = ap.parse_args(argv)
    try:
        if a.max_words < 1:
            raise CaptionError("--max-words must be 1 or more")
        if a.burn and not os.path.isfile(a.burn):
            raise CaptionError("video not found: %s" % a.burn)
        estimated = a.srt is not None
        source = a.srt or a.words
        try:
            with open(source, encoding="utf-8-sig") as f:
                content = f.read()
        except (OSError, UnicodeDecodeError) as e:
            raise CaptionError("cannot read %s: %s" % (source, e))
        if estimated:
            words = words_from_srt(content)
        else:
            try:
                words = words_from_json(json.loads(content))
            except json.JSONDecodeError as e:
                raise CaptionError("%s is not valid JSON: %s" % (source, e))
        if not words:
            raise CaptionError("no words found in %s" % source)
        if a.size:
            width, height = parse_size(a.size)
        elif a.burn:
            width, height = video_size(a.burn)
        else:
            width, height = 1920, 1080
        sentences = split_sentences(words, a.sentence_end, a.max_words)
        text = build_ass(sentences, width, height, a.font, a.font_size, not a.regular, a.colour,
                         a.outline, a.position, a.faint, a.underline, a.underline_colour, estimated)
        try:
            with open(a.output, "w", encoding="utf-8-sig", newline="\n") as f:
                f.write(text)
        except OSError as e:
            raise CaptionError("cannot write %s: %s" % (a.output, e))
        if estimated:
            print("NOTE: word times were estimated from character counts, not measured from speech.")
        print("OK: %d words, %d sentences, %dx%d -> %s" % (len(words), len(sentences), width, height, a.output))
        if a.burn:
            out = a.burn_output or os.path.splitext(a.burn)[0] + "_captioned.mp4"
            if os.path.abspath(out) == os.path.abspath(a.burn):
                raise CaptionError("--burn-output must differ from the input video")
            r = burn(a.output, a.burn, out, a.fonts_dir)
            if r.returncode != 0:
                print("ERROR: ffmpeg failed:\n%s" % r.stderr[-800:], file=sys.stderr)
                return 1
            print("OK: burned -> %s" % out)
        return 0
    except CaptionError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
