# Recordpool Downloader (TuneHarbor fork)

**This fork adds `bpmsupreme-dl`**, a prompt-free BPM Supreme downloader made for
[TuneHarbor](https://github.com/RealHumanBeing123/RecordPoolDLfork) but usable on its own (the original tools below are unchanged):

[The original is available here.](https://github.com/Esgrove/recordpool-dl)

```
pip install --no-deps https://github.com/RealHumanBeing123/RecordPoolDLfork/archive/refs/heads/main.zip
pip install "selenium>=4.10"

bpmsupreme-dl login                                   # once: log in in the Edge window, then close it
bpmsupreme-dl download "<BPM Supreme list URL>" --out "C:\\Music\\BPM" --pages 2
```

- Uses **Microsoft Edge** (default on Windows) through Selenium 4; `--browser chrome` also works.
- Uses its **own browser profile** (`--profile`, default `~/.bpmsupreme-dl/profile`), so your normal
  browser can stay open and the login is remembered.
- Takes the page URL (new releases, a filtered list, a crate...) and a save folder; no prompts.
  Filter genres on the website and paste that URL.
- Needs your own BPM Supreme subscription. The page selectors live in `SEL` at the top of
  `bpmdl/cli.py` and may need updating if the website changes.

---

# Recordpool Downloader

[![Poetry](https://img.shields.io/endpoint?url=https://python-poetry.org/badge/v0.json)](https://python-poetry.org/)
[![black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

Supported pools:

- [DJCity](https://www.djcity.com/)
- [Beatjunkies](https://www.beatjunkies.com/record-pool/)
- [BPMSupreme](https://www.bpmsupreme.com/)

## Implementation

- `RecordPoolDownloader` contains main and runs the download with a common interface for all recordpools.
- `RecordPool` is an abstract (aka virtual) base class that provides the common interface, which is inherited by all recordpool-specific classes.
- `Bandcamp`, `Beatjunkies`, `BPMSupreme`, `DJCity` are subclasses of `RecordPool` that implement the common functions,
  like *get_tracks* and *download_track* for the specific website (if and when a custom implementation is required for each function).
