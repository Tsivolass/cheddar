# Cheddar — Build Specification

> **Superseded in part.** Version 2 was rebuilt with different models and structure. Where this plan and README.md differ, the README is right.

Hand this whole file to Claude Code. It is the complete spec for a
personal AI home assistant called Cheddar. Build it from scratch, or
use it to audit and extend an existing copy.

Read the **Design principles** and **Hard-won environment notes**
sections before writing code. They encode failures that already
happened; ignoring them means repeating them.

---

## What Cheddar is

A locally-hosted home assistant that watches a room through a camera,
remembers where things are, listens for voice commands, and answers
questions — including ones needing the internet. It behaves like a
careful engineer, not a chatbot.

It runs on a laptop or mini PC. Reasoning is delegated to the Claude
API; everything else runs locally.

Current scope: **one room** (the user's bedroom), one camera, one
user. Multi-room and multi-house are explicitly deferred — see
"Deferred" at the end. Do not build them now, but do not architect in
a way that makes them painful later.

---

## Design principles

These are not style preferences. Violating them makes Cheddar worse at
its actual job.

**1. Never claim certainty you don't have.**
Cheddar distinguishes four states and phrases answers accordingly:
- "I observed…" — a camera saw it
- "I remember…" — the user said so, or it was manually added
- "I estimate…" — inferred, not directly known
- "I'm not certain."

Camera-derived facts are `observed`. User-told facts are `remembered`.
Never let a told fact be reported as a seen one. Cheddar has no eyes
in a closed drawer and must not imply otherwise.

**2. A confident wrong answer is worse than an admitted miss.**
If a search matches only weakly, say so and name the near-miss rather
than presenting it as the answer. Concretely: if the user asks for an
HDMI cable and only DisplayPort cables are stored, the correct reply
is *"I don't have hdmi cable noted anywhere. The closest thing is 2
display port cables in the bed drawer"* — not *"you have 2 display
port cables."* Implement this with a match-coverage score, not a
single threshold.

**3. Cheap by default, expensive on demand.**
Route simple lookups to Haiku, reasoning to Sonnet. Run expensive
vision work (multi-crop CLIP scanning) only when the user asks, never
in the continuous loop. The user has no income; per-month API cost
should stay in single-digit euros under normal use.

**4. Degrade, don't crash.**
Missing camera, missing mic, missing API key, missing model file — all
must produce a clear sentence explaining what's absent and what to do,
never a traceback. One bad command must not end the session. This
matters more than usual because output is often spoken aloud.

**5. Voice-first phrasing.**
Replies get read out loud. No markdown, no bullet lists, no preambles
in spoken text. Timestamps must be human ("12 minutes ago", "yesterday
at 8:17 PM") — never ISO strings.

**6. Privacy is real, not cosmetic.**
Ghost mode means genuinely no observation and no writes, not a hidden
window.

---

## Architecture

Python 3, SQLite, no ORM, no web framework. One process, threads for
concurrency. Every module below is a separate file.

```
cheddar.py        entrypoint: arg parsing, threads, wiring
commands.py       every user command; shared by voice and text
memory.py         objects, rooms, events, presence; fuzzy names; timestamps
stash.py          "told" memory: drawers, boxes, quantities
scan.py           on-demand multi-crop CLIP scanning
presence.py       person tracking + departure check
frames.py         live frame buffer + snapshot store
stream.py         MJPEG HTTP server + snapshot serving
camera.py         camera opening with explicit format negotiation
claude_router.py  Haiku-first routing, caching, web search, image ID
learn.py          taught-object embedding storage and matching
embeddings.py     CLIP wrapper
trust.py          voice-print enrollment, trusted/bypass tiers
voice_io.py       text-to-speech, clip recording
ghost.py          privacy state
teach.py          standalone: teach a new object
camtest.py        standalone: diagnose camera format problems
mictest.py        standalone: diagnose microphone problems
```

**Why the split matters:** `commands.py` is separate from `cheddar.py`
so voice and text cannot drift apart — both call one handler.
`camera.py` and `voice_io.py` are separate so diagnostics can import
them without starting the assistant. Keep these boundaries.

### Data model (SQLite, single file `cheddar_memory.db`)

```sql
rooms(id, name)

objects(id, name UNIQUE, room_id, last_seen_at, confidence,
        snapshot, important)
  -- confidence: 'observed' | 'remembered' | 'estimated'
  -- snapshot: filename of the frame this was last seen in
  -- important: 1 = mention it when the user leaves

events(id, object_name, room_name, event_type, timestamp, note)
  -- event_type: 'seen' | 'removed' | 'added'

presence(id, state, timestamp)     -- state: 'arrived' | 'left'

stashes(id, name UNIQUE)
stash_items(id, stash_id, name, quantity, description, told_at)

custom_objects(id, label, embedding, created_at)   -- CLIP fingerprints
trusted_people(id, name, tier, embedding, created_at)
ghost_state(id CHECK(id=1), active)
```

---

## Features to build

### 1. Object memory with fuzzy name matching

Track what the camera sees. Names must resolve loosely: `remove phone`
must find the stored `cell phone` (YOLO's actual class name), and
`where's my mug` must find `coffee mug`.

Resolution order: exact match → substring either direction → shared
word. When several candidates match, prefer the shortest. Return None
rather than guessing when nothing plausibly matches.

**This exact bug already happened**: exact-only matching made `remove
phone` silently do nothing while the object sat there as `cell phone`.
Do not reintroduce it.

### 2. Human timestamps

`humanize(iso)` → "just now" (<45s), "a minute ago", "N minutes ago",
"an hour ago", "N hours ago", "yesterday at 8:17 PM", "Friday at 3:56
AM", "on Jul 27 at 5:56 PM". Clock times are local, 12-hour, no
leading zero.

### 3. Continuous vision loop

YOLOv8n via ultralytics, CPU. Detect ~1×/second, not every frame.
Filter to a household-relevant subset of COCO's 80 classes (laptop,
cell phone, keyboard, mouse, book, cup, bottle, remote, backpack,
handbag, scissors, clock, tv, chair, bed, vase, teddy bear, umbrella,
bowl). Confidence threshold 0.5. Write detections to memory as
`observed`.

**Publish every frame to the stream, not just detection frames.**
Cache the last pass's boxes and redraw them on the in-between frames.
Publishing only on detection frames caps the feed at ~1 FPS — this bug
already happened once.

Provide a `--debug` flag printing every class YOLO saw with
confidences, including ignored classes and sub-threshold hits. This is
how the user distinguishes "camera broken" from "YOLO not confident".

### 4. Camera format negotiation

`cv2.VideoCapture(0)` alone produces a green, squashed, ~2 FPS feed
under WSL2 USB/IP passthrough, because OpenCV negotiates a format the
camera isn't sending. Frames are literally garbage and detection finds
nothing.

Required: open with `cv2.CAP_V4L2`, explicitly set FOURCC (default
MJPG — the camera compresses on-device, so far less data crosses the
USB/IP link), set width/height, set `CAP_PROP_BUFFERSIZE=1`, and
discard ~8 warmup frames after any format change.

Include `looks_broken(frame)`: flags frames where green dominates
(`g > (b+r)*1.4 and g > 40`) or the frame is essentially blank
(`max(b,g,r) < 3`). Use it to auto-fall-back through formats and
indices, and to warn once at startup.

CLI: `--camera N --format {MJPG,YUYV,H264,auto} --width W --height H`.

`camtest.py` tries every index × format × resolution, saves a real
JPEG per working combination, flags green ones, and prints the exact
command to run.

### 5. Teachable objects (CLIP)

YOLO knows ~80 generic categories. To teach anything else, store a
CLIP (ViT-B-32, openai weights) image embedding under a label and
match new frames by cosine similarity (threshold ~0.75).

`teach.py` must work **headless** — no GUI window. WSL2 has no X
server; a keypress-in-the-window design is unusable there. Support
`--name X` and `--guess` (send the frame to Sonnet for a label the
user confirms or corrects).

Tell the user that 2–3 examples from different angles beat one.

### 6. On-demand crop scanning

Whole-frame matching fails for a small object on a cluttered desk —
the embedding is mostly desk. Fix: scan overlapping crops at multiple
scales.

Grids: 1×1, 2×2, 3×3 with 25% overlap (14 crops total). Embed each
crop, score against taught objects, keep the best crop per label.
Report position in words from the crop's centre: "in the bottom-left
of the frame", "on the right side of the frame", "in the middle of the
frame".

**Runs only when the user asks** (`find my mug`). It is 14 CLIP passes
instead of 1; running it continuously would cook the CPU.

### 7. "What's this?" — live identification

User asks aloud; Cheddar sends the current frame to Sonnet and says
what it sees. Purpose: let the user verify what label Cheddar *would*
log before committing it. If it calls a multimeter a "bottle", they
teach it instead of storing junk.

Reply should offer the next step: "That looks like a scooter. Say 'add
scooter' if you want me to track it, or 'teach' if I got it wrong."

### 8. Show me — visual confirmation

Save frames alongside sightings. `show me my keys` returns the actual
frame Cheddar based its answer on, served at
`http://localhost:8000/snapshot/<file>`.

Cap snapshots (~60 files, rolling). Reject path traversal in the
snapshot URL handler.

### 9. Told memory (stashes)

Cameras can't see inside drawers. Let the user say:

> "hey cheddar, in the bed drawer I have 3 HDMI cables, 2 display
> ports, and a green and grey Kingston USB stick with 64 gigabytes"

Send the sentence to **Haiku** (extraction, not reasoning) with a
prompt returning strict JSON: location, then items with name
(singular, lowercase), quantity (int; "a"→1, "three"→3, "a couple"→2),
and description (colour/brand/capacity/model). Instruct it to correct
obvious speech-to-text mishearings of tech terms.

Retrieval must match on **any** distinguishing word: `where can I find
the kingston stick` / `a 64gb stick` / `the green usb` all find the
same item. Tokenize by stripping punctuation (a stored "kingston,"
must match a spoken "kingston") and dropping filler words.

Quantities update: `i took 2 hdmi cables` → "Updated - 1 hdmi cable
left in the bed drawer." Rows hitting zero are deleted.

`what's in the bed drawer` lists contents. `list my stashes` lists
known places.

**Trigger detection must be conservative.** Only treat a sentence as
inventory if it has *both* a place phrase and a possession phrase
("in the X I have…", "I keep… in the X"). These must NOT trigger:
"where are my cables", "do I have any hdmi cables", "how many hdmi
cables do I have", "I have a headache", "I have to go out later",
"what is in the room". Test this explicitly.

Phrase answers as told, never seen: *"You told me you have 3 hdmi
cables in the bed drawer (…), 2 minutes ago."*

### 10. Voice

- Wake phrase: **"hey cheddar"**
- Speech-to-text: Vosk (offline, free), model
  `vosk-model-small-en-us-0.15`
- Text-to-speech: pyttsx3 (offline, free), rate ~175
- Both "hey cheddar, where are my keys" (one shot) and "hey cheddar" →
  "Yes?" → command (two step) must work.
- Replies are **spoken by default**. `--quiet` prints instead.
- Speak only the first line of a multi-line reply — reading a 12-item
  list aloud is useless.
- Before opening an audio stream, check an input device exists and say
  plainly if not. See environment notes on WSL2 microphones.

### 11. Trust tiers

Voice-print enrollment via resemblyzer embeddings, cosine matching.

- `"hey cheddar, this is Tsiv, Tsiv is trusted with access"` → trusted
- `"hey cheddar, this is my dad, he's bypass"` → bypass

Trusted = normal access. Bypass = privileged commands (ghost mode,
memory deletion). Parsing must handle "he's bypass", "he is bypass",
and "X is trusted with access".

**Known gap to fix in this build:** enrollment is currently ungated —
anyone can declare themselves bypass. Require an already-enrolled
bypass voice to approve a new bypass enrollment. Bootstrap: the first
enrollment is allowed when no bypass user exists yet.

### 12. Ghost mode

**True privacy**: no detection, no memory writes, stream serves black
frames. The process keeps running so nothing else breaks — this is a
state, not a shutdown.

Voice invocation is bypass-only. Text invocation has no speaker check
(it assumes the user is at their own keyboard) — document this
asymmetry rather than hiding it.

State lives in SQLite so every component sees it and it survives
restarts.

### 13. Presence and departure check

YOLO already detects `person` — no new model needed.

Debounce: someone counts as present after ~3s of detection, and as
gone after ~25s of absence. Short absences (bending out of frame) must
not fire.

`remind me about my wallet` flags an object. When the user leaves,
Cheddar speaks unprompted: *"Heads up - your wallet and keys are still
in the bedroom."* Stay silent when nothing is flagged.

Presence is **not identity** — it knows someone is there, not who.
Do not add face recognition without an explicit decision from the
user; it's a privacy choice, not a technical one.

### 14. Timeline and idle flagging

- `when did I last use the soldering iron` — read back the events
  table. Include the two most recent sightings and a total count.
  Pluralize correctly ("1 sighting", "3 sightings").
- `what's gathering dust` — objects not seen in 14+ days.

### 15. Reasoning router

- Haiku 4.5 (`claude-haiku-4-5-20251001`) default
- Sonnet 5 (`claude-sonnet-5`) for reasoning keywords (why, explain,
  diagnose, troubleshoot, compare, identify, analyze, debug, should I,
  recommend…)
- If Haiku hedges ("I don't know", "I'm not sure", "unclear"), retry
  once on Sonnet
- **Prompt caching** (`cache_control: ephemeral`) on the system prompt
- **Web search** (`web_search_20250305`) for price/availability/news
  keywords, with `user_location` set to **Greece** (`country: "GR"`,
  `timezone: "Europe/Athens"`) so "how much is a refurbished iPhone 13
  Pro Max" returns Greek pricing without the user saying so.
  `max_uses: 3`, larger `max_tokens` for search replies.
- **Lazy client construction.** Build the Anthropic client on first
  use, not at import — otherwise `--help` and every offline command
  break without the SDK or a key. A missing key must produce a clear
  message naming the fix, not a stack trace.

### 16. Single entrypoint

```
python cheddar.py              # vision + voice + feed, spoken replies
python cheddar.py --text       # text only, no camera or mic
python cheddar.py --no-voice   # vision + feed, typed input
python cheddar.py --no-vision  # voice only
python cheddar.py --quiet      # print instead of speak
python cheddar.py --debug      # show everything YOLO sees
```

Vision on a background thread; voice or text on the main thread.
Ctrl+C stops everything cleanly. If voice can't start, fall back to
text input rather than exiting.

### 17. Live feed over HTTP

`stream.py` serves MJPEG at `http://localhost:8000` using only the
standard library — no Flask.

**Do not use `cv2.imshow`.** WSL2 has no X server; it fails with
`Could not load the Qt platform plugin "xcb"`. HTTP streaming sidesteps
the problem entirely and works from the Windows browser. Keep
`--window` as an option for real desktops, but never as the default.

---

## Command surface

```
what's this                        analyse the live frame, say what it is
find my <object>                   crop-scan the live frame, say where
show me my <object>                the frame the answer came from
where is my <object>               last known location
add <object> / remove <object>     manual tracking
what's in the room                 everything tracked
when did I last use <object>       that object's history
what's gathering dust              unseen for 14+ days
remind me about <object>           flag for departure check
is anyone here                     presence
what happened                      recent activity
in the <place> I have <items>      record told memory
where can I find <thing>           search told memory, fall back to seen
what's in the <place>              stash contents
i took <n> <thing>                 decrement a stash count
list my stashes                    known places
ghost mode                         toggle privacy
help / quit
```

Accept natural variants: `where's`, `whats`, `forget`/`delete` for
remove, `find`/`look for`/`scan for`, with and without "my"/"the".

---

## Hard-won environment notes

The target machine is **WSL2 on Windows**, project at `~/cheddar`.
Every item below cost real debugging time.

**Never work under `/mnt/c/`.** The Windows filesystem can't represent
Unix permissions, which breaks `python -m venv` (`Operation not
permitted: activate.csh`) and any package compiling C (`Permission
denied: x86_64-linux-gnu-gcc`). Use the native Linux path.

**System libraries pip cannot install:**
```bash
sudo apt install python3-dev portaudio19-dev libportaudio2 espeak-ng
```
Missing `python3-dev` → `Python.h: No such file or directory` when
building webrtcvad. Missing PortAudio → `OSError: PortAudio library
not found`.

**torch and torchvision must come from the same index**, or you get
`RuntimeError: operator torchvision::nms does not exist`:
```bash
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
```
CPU-only is correct here — it avoids multi-GB CUDA packages that
provide nothing on this hardware.

**Camera passthrough resets on every `wsl --shutdown`:**
```powershell
usbipd list
usbipd attach --wsl --busid <BUSID>
```
Then check `/dev/video*` exists and the user is in the `video` group
(`sudo usermod -aG video $USER`, then restart WSL).

**Microphone input frequently does not work under WSL2 at all.** WSLg
passes speaker output through but usually not a mic, and a laptop's
built-in mic can't be passed through with usbipd because it isn't a
separate USB device. `mictest.py` must diagnose this honestly and
present real options — run on Windows Python instead, pass a USB mic
through, or use `--no-voice` — rather than implying a code fix exists.

**Downloads:** YOLOv8n weights ~6MB (automatic). CLIP ViT-B-32 ~350MB
(automatic, first run). Vosk model is a manual download:
```bash
wget https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
unzip vosk-model-small-en-us-0.15.zip
```

---

## Testing requirements

Do not claim something works without running it. Specifically:

- **Fuzzy matching**: `remove phone` deletes stored `cell phone`;
  `remove unicorn` reports nothing found.
- **Timestamps**: verify each bracket (seconds → minutes → hours →
  yesterday → weekday → date).
- **Stash triggers**: the six positive and eight negative sentences
  listed in feature 9.
- **Stash retrieval**: name, brand, colour, and capacity queries all
  reach the same item; a weak match reports honestly.
- **Crop geometry**: 14 crops, none empty, positions read correctly.
- **Presence debounce**: brief absence doesn't fire; sustained absence
  does and triggers the departure message.
- **Ghost mode**: toggles, persists, blocks writes.
- **Snapshot serving**: returns a real JPEG; `../` is rejected.
- **`--help` works with no API key and no SDK installed.**

Where hardware is unavailable, stub it and test the logic — then say
plainly which parts were tested against real hardware and which
weren't. Do not present untested hardware paths as verified.

---

## Deferred — do not build yet

Listed so the architecture doesn't preclude them.

- **Multi-room.** Schema already has rooms; the command layer assumes
  one. Keep the seam.
- **Fame's house.** A second person (Fame, a craftsman) will run an
  instance in his home. Eventual goal: cross-house queries like "where
  is Tsiv now", "does Fame have people over". Needs secure remote
  access — not before both instances work standalone.
- **Robotic arm.** Fame's interest. Nothing about it now.
- **BLE tag tracking.** Cut for cost. Would give room-level location
  for small objects independent of vision. Design object location so a
  second evidence source can be added.
- **Pickup inference.** "You picked up your earbuds before the
  bathroom" — inferring an object left the room with a person, for
  rooms with no camera. Needs departure correlated with an object
  disappearing from its last known spot. Hardest feature discussed;
  don't attempt until presence and object tracking are both solid.
- **Security mode.** Flag unfamiliar faces/objects. Requires an
  identity decision first.
- **Reading text/labels.** Needs a close-up camera or Claude vision on
  demand; useless at ceiling distance.
- **Ambient sensors, projector overlay, systemd service, web
  dashboard, Telegram/Discord remote access.**

---

## Definition of done

- `python cheddar.py --text` runs with no camera, mic, or API key
  present, and every offline command works.
- `python cheddar.py --help` works without the anthropic SDK installed.
- The live feed runs at camera frame rate, not detection rate.
- Every command in the command surface is implemented and tested.
- Every failure mode above produces a sentence, not a traceback.
- README documents setup, commands, the WSL2 gotchas, and — honestly —
  the known limitations and what remains untested.
