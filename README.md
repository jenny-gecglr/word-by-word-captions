# word-by-word-captions

<img src="assets/banner.jpg" alt="word-by-word-captions" width="770">

**Burned-in captions that arrive word by word and never jump around.**

*Python CLI and Claude Code skill*

Each word appears when it is spoken, and the words before it stay exactly where they are. Give it word timings (JSON) or an SRT file, get an ASS subtitle file, and burn it into a video with ffmpeg if you like.

![Words appearing one by one in a fixed line](examples/demo.gif)

**Needs:** Python 3. ffmpeg and ffprobe, with libass, only for `--burn` and the render tests.

![License: MIT](https://img.shields.io/badge/License-MIT-green) ![Claude Code skill](https://img.shields.io/badge/Claude_Code-skill-582377) ![Python](https://img.shields.io/badge/language-Python-1F3026) ![Self-test](https://github.com/jenny-gecglr/word-by-word-captions/actions/workflows/selftest.yml/badge.svg)

## Try it, no video needed

```bash
git clone https://github.com/jenny-gecglr/word-by-word-captions
cd word-by-word-captions
python scripts/karaoke_ass.py --words examples/words.json -o captions.ass
```

```
OK: 20 words, 3 sentences, 1920x1080 -> captions.ass
```

### Burn it into a test video

No video at hand? The first line makes a plain 8 second one with ffmpeg, the second burns the captions into it:

```bash
ffmpeg -f lavfi -i "color=c=0x23303f:s=1920x1080:r=25:d=8" -pix_fmt yuv420p test.mp4
python scripts/karaoke_ass.py --words examples/words.json -o captions.ass --burn test.mp4
```

```
OK: 20 words, 3 sentences, 1920x1080 -> captions.ass
OK: burned -> test_captioned.mp4
```

The GIF above was rendered by this script from [examples/words.json](examples/words.json), then cropped to the caption area. The word times in the example come from a speech-to-text run (faster-whisper) on a computer-generated voice. It dropped two full stops, which were added back by hand.

### Input

Input JSON has one format: `word`, `start`, `end` in seconds. Other key names are refused with a message. These shapes work, including Whisper's `segments`:

```json
[{"word": "Hello", "start": 0.50, "end": 0.90}]
{"words": []}
{"segments": [{"words": []}]}
```

An SRT with one cue per sentence works too (`--srt`), but then the word times are estimated from character counts.

## Options

| Option | Default | What it does |
|---|---|---|
| `--words` / `--srt` | one required | word timing JSON, or sentence SRT (word times are then estimated from character counts) |
| `-o`, `--output` | required | ASS file to write |
| `--burn VIDEO` | off | also render the captions into the video (H.264, CRF 18, audio copied) |
| `--burn-output` | `VIDEO_captioned.mp4` | output video |
| `--size` | from video, else 1920x1080 | frame size |
| `--font` | Georgia | font family name |
| `--fonts-dir` | none | folder with extra font files |
| `--font-size` | 50 on 1080p | scaled with the shorter side of the frame |
| `--outline` | 3.2 on 1080p | black outline width |
| `--colour` | FFFFFF | text colour |
| `--position` | 74 | height of the line, percent from the top |
| `--faint` | 0.5 | how faint a new word starts; 0 turns the effect off |
| `--max-words` | 12 | longest sentence on screen |
| `--sentence-end` | none | extra sentence-ending characters, for example `;` |
| `--regular` | off | not bold |
| `--underline`, `--underline-colour` | off, F2C230 | curved line under each sentence |

Exit codes: `0` done, `1` ffmpeg failed, `2` bad input or option.

## Use it as a Claude Code skill

```bash
git clone https://github.com/jenny-gecglr/word-by-word-captions ~/.claude/skills/word-by-word-captions
```

Then ask: *"put word-by-word captions on this video"*. The skill asks you to approve a short test clip before it renders the whole video. See [SKILL.md](SKILL.md).

## Why this exists

Many word-by-word captions are centred lines that grow: every new word pushes the older ones to the left, and the reader's eye has to find them again. Here the line is laid out once, for the whole sentence. Words that have not been spoken yet are present but fully transparent, so nothing moves.

It is free, runs on your machine, and the same input gives the same ASS subtitle file every time.

## How it works

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"Georgia, serif","primaryColor":"#1F3026","primaryTextColor":"#C7B3A3","primaryBorderColor":"#8F8E66","lineColor":"#8F8E66","edgeLabelBackground":"#1F3026","tertiaryTextColor":"#C7B3A3"}}}%%
flowchart LR
    A["Word timings<br/>JSON or SRT"]:::cBase --> B["karaoke_ass.py"]:::cTool
    B --> C["captions.ass"]:::cOut
    C --> D{"Look right<br/>on a test clip?"}:::cGate
    D -->|no| B
    D -->|yes| E["ffmpeg + libass"]:::cTool
    E --> F["Video with captions"]:::cOut
    classDef cBase fill:#1F3026,stroke:#8F8E66,color:#C7B3A3,stroke-width:1.5px
    classDef cGate fill:#582377,stroke:#A3787B,color:#E6D9CC,stroke-width:1.5px
    classDef cTool fill:#C7B3A3,stroke:#8F8E66,color:#1D0C15,stroke-width:1.5px
    classDef cOut fill:#77732C,stroke:#C7B3A3,color:#F2E8DD,stroke-width:1.5px
```

One event is written per word. Each event holds the full sentence:

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"Georgia, serif","primaryColor":"#1F3026","primaryTextColor":"#C7B3A3","primaryBorderColor":"#8F8E66","lineColor":"#8F8E66","edgeLabelBackground":"#1F3026","tertiaryTextColor":"#C7B3A3"}}}%%
flowchart LR
    A["Words already spoken<br/>visible"]:::cOut --- B["The current word<br/>starts faint, turns solid"]:::cTool --- C["Words still to come<br/>transparent, but take their space"]:::cBase
    classDef cBase fill:#1F3026,stroke:#8F8E66,color:#C7B3A3,stroke-width:1.5px
    classDef cTool fill:#C7B3A3,stroke:#8F8E66,color:#1D0C15,stroke-width:1.5px
    classDef cOut fill:#77732C,stroke:#C7B3A3,color:#F2E8DD,stroke-width:1.5px
```

The rules it follows:

- A sentence ends at `. ? ! :` or an ellipsis. Longer than 12 words, it is cut at a comma, or at the limit.
- After the last word a sentence stays 0.3 s, then fades out over 0.1 s. It never overlaps the next one.
- The bottom of the line stays above 880 px on a 1080 px frame, clear of a video player's progress bar.
- The text is never edited.

## What makes it different

- **Words stay put**, and the self test proves it on rendered pixels: it compares the first word early and late in a sentence, and shows that the naive method fails the same check.
- **Sentence-sized, not two or three words at a time.** The reader sees the sentence build up.
- **Plain ASS output.** Open it in any subtitle editor and change it by hand.
- **Honest about estimates.** With SRT input it says that the word times are guesses, in the terminal and in the file.

## How it compares

| | Video editors with auto captions | ASS `\k` timing tags written by hand | word-by-word-captions |
|---|---|---|---|
| Transcribes speech for you | usually yes | no | no |
| Animation styles and templates | many | whatever you write | one style, a few settings |
| Words hidden until spoken, no movement | depends on the preset | possible, by hand | yes |
| Scriptable and repeatable | rarely | yes | yes |
| Cost | some features are paid | free | free |

If you want many styles, a preview window or highlighting of the current word in another colour, an editor is the better tool. This script does one style well and fits into an automated pipeline.

## Requirements

| Tool | Needed for | How to get it |
|---|---|---|
| Python 3 (developed and run with 3.12) | the script | python.org |
| ffmpeg with libass | `--burn` and the render tests | ffmpeg.org, use a full build |
| The chosen font | how it looks | Georgia comes with Windows; elsewhere check you have it or pick another with `--font` |

No third-party Python packages.

## Test it yourself

```bash
python scripts/selftest.py
```

```
SELFTEST OK 14/14
```

Each of the 14 rules is checked on real output, and against a deliberately broken case that must be caught. Two of them render frames with ffmpeg. If ffmpeg, ffprobe or libass is missing, those two are printed as `[SKIP]` and not counted as passed, and the last line says so:

```
SELFTEST OK 12/12, but 2 render rule(s) SKIPPED and not counted: <reason>
```

That run still exits with code 0. Add `--require-render` and it exits with code 3 instead; a failed rule always exits with code 1. The workflow in [.github/workflows/selftest.yml](.github/workflows/selftest.yml) installs ffmpeg on Ubuntu and runs `python -X utf8 scripts/selftest.py --require-render` on every push and pull request.

## FAQ

**Where do word timings come from?** From a text-to-speech service that returns timestamps, or from speech-to-text with word timestamps (for example Whisper).

**Vertical video?** Yes. The size is read from the video given to `--burn`, or set `--size 1080x1920`. Lower `--max-words` if the line gets too tall.

**My language has letters that show as boxes.** Choose a font that contains them with `--font`.

**Two words start in the same hundredth of a second.** ASS time has hundredths only, so they appear together.

## Limitations

- Run on Windows 11 with Python 3.12 and ffmpeg 9.1.
- Words are joined with spaces, so unspaced scripts (for example Chinese or Japanese) do not fit this layout.
- A very long sentence at a large size can take three lines and reach high up the frame. Lower `--max-words`.
- SRT input only estimates word times; speech with pauses inside a cue will look out of step.
- The sentence splitter is simple: an abbreviation with a full stop ends a sentence.

## Related repositories

This skill is also part of the [video-production-kit](https://github.com/jenny-gecglr/video-production-kit) kit. It works on its own; the kit is not needed.

## License

MIT. See [LICENSE](LICENSE).
