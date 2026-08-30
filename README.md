# Cheddar

A locally-hosted home assistant that watches a room, remembers where
things are, and answers questions — including ones needing the
internet. Full design in [`CHEDDAR_BUILD_SPEC.md`](CHEDDAR_BUILD_SPEC.md).

## Status: core build

This checkout has the **core** working and tested: memory, commands,
told-memory (stashes), the reasoning router, and `cheddar.py --text`.
The **hardware phase** (camera, mic, live feed, vision loop, CLIP
teaching/scanning, trust tiers, presence) has not been built yet —
see [What's not built yet](#whats-not-built-yet).

Files that exist:

```
cheddar.py         entrypoint: arg parsing, --text mode, wiring
commands.py        every user command, shared by voice and text
memory.py          objects, rooms, events, presence; fuzzy names; timestamps
stash.py           "told" memory: drawers, boxes, quantities
ghost.py           privacy state
claude_router.py   Haiku-first routing, caching, web search, image ID
tests/             unit tests for the above
```

## Setup

Requires Python 3.9+ (developed against 3.11) and the standard
library only for the core — `anthropic` is optional and only needed
for reasoning/web-search/stash-extraction/"what's this" commands:

```bash
pip install -r requirements-core.txt   # optional; --text works without it
export ANTHROPIC_API_KEY=sk-...        # optional; needed for reasoning/stash commands
```

Run it:

```bash
python3 cheddar.py --text
```

No camera, no mic, no API key required to start. Type `help` for the
command list, `quit` to exit, Ctrl+C also exits cleanly.

Other flags (`--no-voice`, `--no-vision`, `--quiet`, `--debug`,
`--camera`, `--format`, `--width`, `--height`) already parse correctly
(`--help` works with no SDK installed and no camera/mic present), but
since the hardware modules don't exist yet, running without `--text`
prints a plain explanation and exits rather than pretending to open a
camera:

```
$ python3 cheddar.py
This build has the core (memory, commands, reasoning) working, but the
hardware modules this mode needs aren't wired up yet: camera.py/frames.py
/stream.py (vision + live feed), voice_io.py (speech in/out).
Run `python cheddar.py --text` to use everything else right now.
```

## Commands available now

Everything in the spec's command surface that doesn't need a camera
or microphone:

```
add <object> / remove <object>       manual tracking (fuzzy: "remove phone" finds "cell phone")
where is my <object>                 last known location
what's in the room                   everything tracked
when did I last use <object>         that object's history
what's gathering dust                unseen for 14+ days
remind me about <object>             flag for departure check (presence check itself needs a camera)
what happened                        recent activity
in the <place> I have <items>        record told memory (needs ANTHROPIC_API_KEY)
where can I find <thing>             search told memory, fall back to seen
what's in the <place>                stash contents
i took <n> <thing>                   decrement a stash count
list my stashes                      known places
ghost mode                           toggle privacy (blocks all writes while on)
help / quit
```

Not usable yet, and say so plainly instead of crashing: `what's this`,
`find my <object>`, `show me my <object>`, `is anyone here` — all need
a camera. General questions ("why is X", "how much does Y cost") work
once `ANTHROPIC_API_KEY` is set; without it you get a one-line
explanation, not a traceback.

## Design principles this build follows

- **Confidence is never inflated.** Object replies say "I observed",
  "I remember", or "I estimate" depending on how the fact was learned
  (`objects.confidence`); camera-derived facts can never be phrased as
  told, or vice versa.
- **A confident wrong answer is worse than an admitted miss.** Stash
  retrieval (`stash.find_item`) returns a match-coverage score, not a
  boolean. A query that only overlaps a stored item on a generic word
  ("cable", "stick", "drive"...) is reported as a weak match with the
  near-miss named, never presented as the answer. This is unit-tested
  directly against the spec's own example (asking for an HDMI cable
  when only DisplayPort cables are stored).
- **Cheap by default.** `claude_router.py` sends simple lookups to
  Haiku and only escalates to Sonnet for reasoning-keyword questions
  or when Haiku hedges.
- **Degrade, don't crash.** Missing SDK, missing API key, missing
  camera/mic capability — each produces one plain sentence. See
  `tests/test_claude_router.py` and the camera-less command tests in
  `tests/test_commands.py`.
- **Voice-first phrasing.** No markdown, no bullet lists in replies;
  timestamps always go through `memory.humanize()`, never printed as
  ISO strings.

## Testing

61 unit tests, run with:

```bash
python3 -m unittest discover -s tests -v
```

Covered and passing, against the spec's explicit testing requirements:

- **Fuzzy matching**: `remove phone` deletes stored `cell phone`;
  `remove unicorn` reports nothing found. (`tests/test_memory.py`)
- **Timestamps**: every bracket verified — just now, a/N minutes ago,
  an/N hours ago, yesterday, weekday, older date — plus the no-leading-
  zero 12-hour clock format. (`tests/test_memory.py`)
- **Stash triggers**: the spec's positive and negative example
  sentences, plus a few more of each I added for coverage (dual-phrase
  place+possession rule; "I have to" and bare "in the room" correctly
  excluded). (`tests/test_stash.py`)
- **Stash retrieval**: name, brand, colour, and capacity queries all
  reach the same item; a weak match (overlap only on a generic word)
  is scored and reported honestly rather than confidently.
  (`tests/test_stash.py`, `tests/test_commands.py`)
- **Ghost mode**: toggles, persists across reconnecting to the DB,
  blocks writes while active. (`tests/test_commands.py`)
- **`--help` works with no API key and no SDK installed**: verified —
  this environment has neither installed. (manual run, see below)
- **Reasoning router**: keyword routing to Haiku vs Sonnet, hedge
  detection, and the missing-SDK / missing-key error paths (SDK client
  mocked for the JSON-parsing pipeline; the "no SDK" path is exercised
  for real since `anthropic` genuinely isn't installed here).
  (`tests/test_claude_router.py`)

Manually verified end-to-end, piping commands into
`python3 cheddar.py --text`: add/remove/fuzzy-remove, ghost mode
blocking a write and un-blocking it, `what happened`, `what's
gathering dust`, and the hardware-mode fallback message. See git log
for the exact transcripts if useful — not re-pasted here since they're
just the unit-tested behavior exercised through the CLI.

### What I could not test

- **Everything needing a real Claude API call** — reasoning replies,
  web search, `what's this` image identification, and actual (not
  mocked) stash extraction from natural sentences. No `ANTHROPIC_API_KEY`
  is available in this environment. The request-shaping code (model
  choice, prompt-caching block, web-search tool config with
  `country: "GR"`, hedge-retry) is written per spec but unexercised
  against the live API. `extract_stash_json`'s JSON-parsing pipeline
  *is* tested, with the client mocked.
- **Anything hardware-dependent** — camera, microphone, live feed,
  presence detection, CLIP teaching/scanning, voice I/O, trust-tier
  voice enrollment. None of that code exists yet in this checkout; it's
  next, once you've confirmed the core behaves the way you want.

## WSL2 gotchas (for the hardware phase — not yet relevant to `--text`)

See `CHEDDAR_BUILD_SPEC.md`'s "Hard-won environment notes" for the
full list (native filesystem only, apt packages needed before pip,
matched torch/torchvision index, camera passthrough resets on
`wsl --shutdown`, mic usually doesn't pass through at all). Nothing in
the core build touches any of this yet.

## Known limitations in this build

- Stash item matching uses a hand-tuned weighted word-overlap score
  (see `stash._score`), not a real NLP similarity model — it's tuned
  against the spec's test sentences but will have edge cases on
  phrasing it hasn't seen.
- `commands.py` implements the full command surface reachable without
  hardware; the camera/mic-gated commands (`what's this`, `find my X`,
  `show me my X`, `is anyone here`) are wired to accept optional
  callables on `Context` and will start working as soon as
  `camera.py`/`frames.py`/`scan.py`/`presence.py` are built and passed
  in — no changes to `commands.py` should be needed for that.
