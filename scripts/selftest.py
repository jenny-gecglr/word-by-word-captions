#!/usr/bin/env python3
"""Self test for karaoke_ass.py. Builds its own fixtures in a temporary folder.

Every rule is checked twice: the real output must pass, and a deliberately broken
case must be caught. The render rules need ffmpeg and ffprobe with libass. Without
them they are reported as SKIP, they are NOT counted as passed, and the last line
says how many were skipped.

Exit code 0 when every rule that ran passed (also when render rules were skipped);
1 when a rule failed; 3 with --require-render when render rules were skipped.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "karaoke_ass.py")
sys.path.insert(0, HERE)
import karaoke_ass as K  # noqa: E402

RESULTS = []
SKIPPED = []


def rule(name, good, broken_caught, detail=""):
    ok = bool(good) and bool(broken_caught)
    RESULTS.append(ok)
    why = "" if ok else "  <- good output %s, broken case %s %s" % (
        "passed" if good else "FAILED", "caught" if broken_caught else "MISSED", detail)
    print("  [%s] %s%s" % ("OK" if ok else "FAIL", name, why))


def run(args, cwd=None):
    return subprocess.run([sys.executable, "-B", TOOL] + args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=cwd)


def seconds(t):
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def events(text):
    """Caption events (layer 1): start, end, text."""
    out = []
    for line in text.splitlines():
        if line.startswith("Dialogue: 1,"):
            p = line.split(",", 9)
            out.append({"s": seconds(p[1]), "e": seconds(p[2]), "text": p[9]})
    return out


def split_text(text):
    """(all words, visible words, position tag) of one event."""
    head = re.match(r"\{[^}]*\}", text).group(0)
    whole, shown, hidden = [], [], False
    for tok in re.findall(r"(?<!\\)\{[^}]*\}|(?:\\[{}]|[^{])+", text[len(head):]):
        if tok.startswith("{"):
            if tok == "{\\alpha&HFF&}":
                hidden = True
            elif "\\alpha&" in tok:
                hidden = False
            continue
        whole.append(tok)
        if not hidden:
            shown.append(tok)
    pos = re.search(r"\\an\d\\pos\((\d+),(\d+)\)", head)
    return "".join(whole).split(), "".join(shown).split(), (int(pos.group(1)), int(pos.group(2)))


# ---------------------------------------------------------------- checkers
def starts_ok(ev, words):
    return len(ev) == len(words) and all(abs(e["s"] - w["s"]) <= 0.01 for e, w in zip(ev, words))


def keeps_words(ev, sentences):
    i = 0
    for s in sentences:
        ref = [w["w"] for w in s]
        for k in range(len(s)):
            if i >= len(ev):
                return False
            whole, shown, _ = split_text(ev[i]["text"])
            if whole != ref or shown != ref[:k + 1]:
                return False
            i += 1
    return i == len(ev)


def one_position(ev, sentences):
    i = 0
    for s in sentences:
        if len({split_text(e["text"])[2] for e in ev[i:i + len(s)]}) != 1:
            return False
        i += len(s)
    return True


def split_ok(sentences, max_words):
    for s in sentences:
        if len(s) > max_words:
            return False
        if any(K.ends_sentence(w["w"]) for w in s[:-1]):
            return False
    return True


def bottom_ok(ev, height):
    return all(split_text(e["text"])[2][1] <= height * K.BOTTOM_LIMIT + 0.5 for e in ev)


def LONG(items):
    return [{"word": x["w"], "start": x["s"], "end": x["e"]} for x in items]


def linger_ok(ev, sentences):
    i = 0
    for n, s in enumerate(sentences):
        last = ev[i + len(s) - 1]
        if last["e"] - s[-1]["e"] > 0.3 + 1e-6:
            return False
        i += len(s)
        if n + 1 < len(sentences) and last["e"] > ev[i]["s"] + 1e-6:
            return False
    return True


# ---------------------------------------------------------------- render helpers
def frame(folder, ass_name, t, size="640x360"):
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=%s:r=50:d=%.2f" % (size, t + 0.5),
                        "-vf", "ass=%s" % ass_name, "-ss", "%.2f" % t, "-frames:v", "1", "-f", "rawvideo",
                        "-pix_fmt", "gray", "-"], cwd=folder, capture_output=True)
    w, h = [int(x) for x in size.split("x")]
    if r.returncode or len(r.stdout) != w * h:
        raise RuntimeError("render failed: " + r.stderr.decode("utf-8", "replace")[-300:])
    return r.stdout, w, h


def bright_box(pixels, w, h):
    xs, ys = [], []
    for y in range(h):
        row = pixels[y * w:(y + 1) * w]
        hits = [x for x, v in enumerate(row) if v > 100]
        if hits:
            ys.append(y)
            xs += (hits[0], hits[-1])
    return (min(xs), min(ys), max(xs) + 1, max(ys) + 1) if ys else None


def crop(pixels, w, box):
    x0, y0, x1, y1 = box
    return [pixels[y * w + x0:y * w + x1] for y in range(y0, y1)]


def first_word_still(folder, ass_name, early, late):
    """True when the pixels of the first word are the same early and late."""
    a, w, h = frame(folder, ass_name, early)
    b, _, _ = frame(folder, ass_name, late)
    box = bright_box(a, w, h)
    if box is None:
        return False
    # leave a margin of 3 px inside the box: the next word's outline may touch its edge
    box = (box[0], box[1], box[2] - 3, box[3])
    return crop(a, w, box) == crop(b, w, box)


def render_problem():
    """Why the render rules cannot run here, or "" when they can."""
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            return "%s not found" % tool
    r = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if not re.search(r"^\s*\S+\s+ass\s", r.stdout, re.M):
        return "this ffmpeg has no libass (no 'ass' filter)"
    return ""


def main():
    ap = argparse.ArgumentParser(description="Self test for karaoke_ass.py")
    ap.add_argument("--require-render", action="store_true",
                    help="exit 3 if the render rules were skipped (use this in automated runs)")
    args = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="karaoke_selftest_")
    try:
        raw = ("Nobody warned you about this. But the quiet part is where the real damage happens, "
               "and nobody ever talks about it. Why?").split()
        words, t = [], 0.5
        for tok in raw:
            words.append({"w": tok, "s": round(t, 2), "e": round(t + 0.3, 2)})
            t += 0.4
        jp = os.path.join(tmp, "words.json")
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(LONG(words), f)
        ap_path = os.path.join(tmp, "out.ass")
        r = run(["--words", jp, "-o", ap_path])
        if r.returncode:
            print(r.stderr)
            print("SELFTEST FAILED: the tool did not run")
            return 1
        with open(ap_path, encoding="utf-8-sig") as f:
            good = f.read()
        ev = events(good)
        sentences = K.split_sentences(K.words_from_json(LONG(words)))

        late = [dict(e) for e in ev]
        late[3]["s"] += 0.2
        rule("each word appears at its spoken time", starts_ok(ev, words), not starts_ok(late, words))

        only_spoken = [dict(e) for e in ev]
        only_spoken[2]["text"] = re.sub(r"\{\\alpha&HFF&\} [^{]*$", "", only_spoken[2]["text"])
        rule("every event holds the full sentence, earlier words stay",
             keeps_words(ev, sentences), not keeps_words(only_spoken, sentences))

        moved = [dict(e) for e in ev]
        moved[2]["text"] = re.sub(r"\\pos\((\d+),(\d+)\)", r"\\pos(\1,700)", moved[2]["text"])
        rule("one fixed position per sentence", one_position(ev, sentences), not one_position(moved, sentences))

        flat = [K.words_from_json(LONG(words))]
        rule("sentences end at punctuation, none longer than the limit",
             split_ok(sentences, 12) and len(sentences) >= 3, not split_ok(flat, 12))

        comma = K.split_sentences([{"w": w, "s": 0, "e": 0} for w in
                                   "a b c d e f g h, i j k l m n o".split()], max_words=10)
        rule("a long sentence is cut at its comma", [len(s) for s in comma] == [8, 7],
             [len(s) for s in comma] != [10, 5], str([len(s) for s in comma]))

        low = events(K.build_ass(sentences, position=99.0, size=120))
        below = [dict(e, text=re.sub(r"\\pos\((\d+),(\d+)\)", r"\\pos(\1,1000)", e["text"])) for e in ev]
        rule("captions stay above the progress bar area, even with --position 99",
             bottom_ok(ev, 1080) and bottom_ok(low, 1080), not bottom_ok(below, 1080))

        stays = [dict(e) for e in ev]
        stays[len(sentences[0]) - 1]["e"] += 2.0
        rule("a sentence leaves within 0.3 s and never overlaps the next",
             linger_ok(ev, sentences), not linger_ok(stays, sentences))

        odd = [{"w": w, "s": i, "e": i + 0.5} for i, w in enumerate(["{braces}", "back\\Nslash", "E-mail,", "NOW"])]
        odd_ev = events(K.build_ass([K.words_from_json(LONG(odd))]))
        shown = split_text(odd_ev[-1]["text"])[1]
        plain = [w.replace("\\{", "{").replace("\\}", "}").replace("\u2060", "") for w in shown]
        rule("text is not changed and ASS command characters are escaped",
             plain == [o["w"] for o in odd], "back\\Nslash" not in odd_ev[-1]["text"])

        long_form = LONG(words)
        whisper = {"segments": [{"words": long_form[:7]}, {"words": long_form[7:]}]}
        variants = [K.words_from_json(x) for x in (long_form, {"words": long_form}, whisper)]
        try:
            K.words_from_json({"text": "no timings"})
            rejected = False
        except K.CaptionError:
            rejected = True
        try:
            K.words_from_json(words)
            old_keys = False
        except K.CaptionError as exc:
            old_keys = all(k in str(exc) for k in ("word", "start", "end"))
        rule("old w/s/e keys are refused with a message naming word/start/end", len(K.words_from_json(LONG(words))) == len(words), old_keys)
        rule("all input shapes give the same words", all(v == K.words_from_json(LONG(words)) for v in variants), rejected)

        bad_inputs = {
            "unsorted": [{"word": "b", "start": 2, "end": 3}, {"word": "a", "start": 1, "end": 2}],
            "ends early": [{"word": "a", "start": 2, "end": 1}],
            "no end": [{"word": "a", "start": 1}],
            "not a number": [{"word": "a", "start": "soon", "end": 1}],
            "old keys": [{"w": "a", "s": 1, "e": 2}],
            "empty": [],
        }
        codes = []
        for name, data in bad_inputs.items():
            p = os.path.join(tmp, "bad.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f)
            x = run(["--words", p, "-o", os.path.join(tmp, "bad.ass")])
            codes.append((name, x.returncode, "Traceback" in x.stderr))
        x = run(["--words", jp, "-o", os.path.join(tmp, "bad.ass"), "--colour", "red"])
        codes.append(("colour", x.returncode, "Traceback" in x.stderr))
        rule("bad input ends with exit code 2 and a message, not a traceback",
             r.returncode == 0, all(c == 2 and not tb for _, c, tb in codes), str(codes))

        srt = os.path.join(tmp, "s.srt")
        with open(srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:01,000 --> 00:00:03,000\nBurn it all down\n\n"
                    "2\n00:00:04,000 --> 00:00:06,000\nThen start over\n")
        sa = os.path.join(tmp, "s.ass")
        x = run(["--srt", srt, "-o", sa])
        with open(sa, encoding="utf-8-sig") as f:
            se = events(f.read())
        rule("SRT input: each cue is a sentence and the estimate is announced",
             x.returncode == 0 and len(se) == 7 and abs(se[0]["s"] - 1.0) < 0.02
             and split_text(se[4]["text"])[0] == ["Then", "start", "over"] and "estimated" in x.stdout,
             "estimated" not in r.stdout)

        problem = render_problem()
        if problem:
            for name in ("rendered pixels of the first word do not move",
                         "--burn renders captions into a video and uses its size"):
                SKIPPED.append(name)
                print("  [SKIP] %s: %s" % (name, problem))
        else:
            line = "Still words stay still while the rest of this long sentence arrives".split()
            sw = [{"w": w, "s": float(i), "e": i + 0.8} for i, w in enumerate(line)]
            sent = [K.words_from_json(LONG(sw))]
            still = K.build_ass(sent, width=640, height=360, faint=0.0)
            with open(os.path.join(tmp, "still.ass"), "w", encoding="utf-8") as f:
                f.write(still)
            # the naive way: each event holds only the words spoken so far
            naive = re.sub(r"\{\\alpha&HFF&\} [^{\n]*(?=\n)", "", still)
            with open(os.path.join(tmp, "naive.ass"), "w", encoding="utf-8") as f:
                f.write(naive)
            last = len(line) - 1 + 0.5
            rule("rendered pixels of the first word do not move",
                 first_word_still(tmp, "still.ass", 0.5, last),
                 not first_word_still(tmp, "naive.ass", 0.5, last))

            vid = os.path.join(tmp, "my clip.mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=360x640:r=25:d=3",
                            "-pix_fmt", "yuv420p", vid], check=True)
            out = os.path.join(tmp, "out [1].mp4")
            x = run(["--words", jp, "-o", os.path.join(tmp, "v.ass"), "--burn", vid, "--burn-output", out])
            ok = x.returncode == 0 and os.path.exists(out)
            if ok:
                p = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1.5", "-i", out, "-frames:v", "1", "-f",
                                    "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True)
                ok = bright_box(p.stdout, 360, 640) is not None
                with open(os.path.join(tmp, "v.ass"), encoding="utf-8-sig") as f:
                    ok = ok and "PlayResX: 360" in f.read()
            junk = os.path.join(tmp, "junk.mp4")
            with open(junk, "w") as f:
                f.write("not a video")
            y = run(["--words", jp, "-o", os.path.join(tmp, "j.ass"), "--burn", junk])
            rule("--burn renders captions into a video and uses its size", ok,
                 y.returncode == 2 and "Traceback" not in y.stderr, x.stderr[-300:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed, total = sum(RESULTS), len(RESULTS)
    if passed != total:
        print("SELFTEST FAILED %d/%d" % (passed, total))
        return 1
    if SKIPPED:
        print("SELFTEST OK %d/%d, but %d render rule(s) SKIPPED and not counted: %s"
              % (passed, total, len(SKIPPED), problem))
        return 3 if args.require_render else 0
    print("SELFTEST OK %d/%d" % (passed, total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
