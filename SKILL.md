---
name: word-by-word-captions
description: Use when a video needs burned-in captions that appear word by word and stay in place, made from word timings (JSON) or an SRT with ffmpeg.
---

# word-by-word-captions

Word-by-word captions: each word appears when it is spoken, earlier words stay where they are, the whole sentence leaves together.

## Setup check (first run)

| Tool | Check command | If missing |
|---|---|---|
| Python 3 | `python --version` | Install Python 3 from python.org |
| ffmpeg with libass | `ffmpeg -hide_banner -filters` lists `ass` | Install a full ffmpeg build |
| The script works here | `python ~/.claude/skills/word-by-word-captions/scripts/selftest.py --require-render` ends with `SELFTEST OK 14/14` and contains no `SKIPPED` | A failed rule: stop and show the failing lines. `SKIPPED` (exit code 3): tell the user the render rules did not run and why, and do not count the check as passed |

## Steps

1. **Find the timings.** Best: word timing JSON from the voice tool or from a speech-to-text run. The one format is `[{"word": "Hello", "start": 0.5, "end": 0.9}]` (seconds); other key names are refused. Fallback: an SRT with one cue per sentence; say clearly that word times will be estimated.
2. **Check the text.** Sentences are split at punctuation. If the transcript lost its full stops, compare it with the script and ask before adding them. Never reword.
3. **Make the ASS file.**
   ```bash
   python ~/.claude/skills/word-by-word-captions/scripts/karaoke_ass.py --words words.json -o captions.ass
   ```
4. **Approval gate: look.** Burn a short test clip (cut 10 seconds of the video first) and show the user a frame or the clip. Ask about font, size, outline and position. Wait for a yes.
   ```bash
   ffmpeg -i video.mp4 -t 10 -c copy test.mp4
   python ~/.claude/skills/word-by-word-captions/scripts/karaoke_ass.py --words words.json -o captions.ass --burn test.mp4
   ```
5. **Approval gate: full render.** Re-encoding a long video takes time. Ask before starting it.
6. **Report** the output path and whether the word times were measured or estimated.

## Never do

- Never present estimated (SRT) timings as measured ones.
- Never change words, capitals or punctuation without asking.
- Never overwrite the source video or a previous export.
- Never copy system fonts into a repository or share them; fonts have their own licences.
