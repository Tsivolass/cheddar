# Cheddar

Cheddar watches one room through a camera and remembers where your things are. Ask "hey Cheddar, where are my keys?" and it
tells you where it last saw them. Tell it what is in a drawer and it remembers that too. Seeing, listening and speaking all
run on your own computer; only general questions, and looks you ask for, go to Claude.

It always says how it knows: *"your keys are on the desk, I can see them now"* is different from *"you told me they're in the
drawer"* and from *"I haven't seen them"*.

## Install

You need Python 3.11 or newer. Any computer from the last few years will do; no graphics card is needed.

```
pip install .
cheddar
```

Then open <http://localhost:8000>. The first start downloads the models (about 780 MB, once, kept in `~/.cheddar/models`).

Other ways to start:

| Command | What it does |
|---|---|
| `cheddar --text` | Typing only. No camera, microphone or downloads |
| `cheddar --camera browser` | Uses the camera of whatever browser opens the page |
| `cheddar --camera 1` or `--camera logitech` | Picks a camera by number or by part of its name |
| `cheddar --small` | A lighter detector for a slow computer, about 1.8 times as fast but worse at small things |
| `cheddar --quiet`, `--no-voice` | Prints replies instead of speaking them; leaves the microphone alone |

### Claude (optional)

Without a login, everything about your things still works. Claude adds general questions, "what's this?" and a second look for
things the local models can't find.

```
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Estimated from list prices, a question costs well under a cent and a picture about one cent. Cheddar stops asking Claude when it has spent $5 in
a month; change that with `--budget 2`. This is Cheddar's own count, so set a limit in the Claude Console too if it matters.

### Windows and WSL

Run Cheddar in ordinary Windows Python (PowerShell), not in WSL: WSL hides cameras and microphones. If you must use WSL, run
`cheddar --camera browser --no-voice`, open the page in your Windows browser, and press **Use this device**. The browser then
supplies the camera and microphone, with nothing to pass through.

### Cameras

* **Webcams**: Cheddar asks for 1080p first, then falls back through smaller sizes and other formats, skipping any that give a
  green or black picture. If yours still misbehaves, `cheddar camtest` tries every combination, saves a picture from each, and prints the
  options to use.
* **Network cameras**: give an address, `--camera rtsp://user:password@192.168.1.20/stream1`, or a shorthand:
  `tapo:user:password@192.168.1.20`. Also `reolink`, `hikvision`, `dahua`, `amcrest` and `eufy`. RTSP usually has to be
  switched on in the camera's own app first.
* **A phone**: browsers only allow camera access on `localhost` or `https`, so use an RTSP or MJPEG camera app and give its address.

A high corner, looking down at the desk or bed, works best. Small things need pixels: at 1080p, keys 3 metres away are only about 35
pixels wide, which is near the limit, so put the camera closer or use a sharper one if small things get missed.

## What you can say

Start with "hey Cheddar", or type without it.

| | |
|---|---|
| Finding | "where are my keys", "find my wallet" (looks right now), "what's on the desk", "what happened" |
| Telling | "in the bed drawer I have three HDMI cables and a green USB stick", "what's in the bed drawer", "add my passport" |
| Teaching | Hold something up: "this is my blue mug". Or draw a box around it on the web page. Three angles work best |
| Asking | "what's this?", "is anyone here", "status", or any general question |
| Privacy | "ghost mode", "ghost mode off", "forget my keys", "forget everything" |
| People | "this is Maria, she's trusted", "Maria is bypass" (by voice, see below) |

"Help" lists the rest.

### Who may do what

Typing is always trusted. By voice, until you introduce somebody, anyone can use it but nobody can switch on ghost mode or delete.
Say "this is Alex, Alex is bypass" to become the first person who can. After that, strangers can still ask questions but cannot change
anything. To add someone else, say "this is Maria, she's trusted"; Maria then says "hey Cheddar, this is my voice, please remember me".
Very short sentences don't carry enough voice to tell who is talking, so say a few more words when it asks. Recognising voices is a convenience, not a lock: a recording of you would pass.

## Privacy

* Ghost mode stops the camera and all writing to disk, at the database level, and stays on after a restart.
* "Forget my wallet" also deletes its history, pictures and what you taught about it. It can still appear in the background of pictures
  of other things; "forget everything" deletes those too.
* Sound is never saved. Sentences that don't start with "hey Cheddar" are dropped as soon as they are recognised. (`--debug` prints them
  to the terminal.)
* Pictures go to Claude only when you ask something that needs one. `--no-cloud-pictures` forbids it entirely.
* Snapshots, memory and voiceprints are in `~/.cheddar`, not encrypted. Delete the folder and they are gone.
* The web page is only reachable from the same computer. `--host 0.0.0.0` opens it to your network behind a key in the address, but
  without encryption: use it only on a network you trust.

## How well it works

Measured on a 4-core cloud machine without a graphics card. These are photos and synthetic voices, not your room.

| What | Result |
|---|---|
| Household objects in 213 photos (LVIS) | Average precision 0.59 (IoU 0.5) with one look. On half of them, looking closely raised it from 0.58 to 0.61, and from 0.66 to 0.70 for small things |
| The usual 80-class kind of detector, same 213 photos | 0.36 (RF-DETR Medium). It has no word for keys, wallet or glasses |
| Finding 17 taught objects in 64 new scenes, 3 example photos each | 63 found, and no other object given a taught name |
| Hearing "hey Cheddar" (synthetic voices) | 19 of 20 in quiet; no false alarms in 34 similar sentences |
| Speed | 0.4 s for a glance, 2 s for a close look, about half a core while the room is still |

The taught-object limit was chosen on those same scenes, so expect a little worse at home.

### Known limits

* It sees the surface of things. It can't see into drawers, and it can't tell two identical chargers apart.
* Small or half-covered things are missed, or called something similar. Teaching them helps a lot.
* It doesn't listen while it talks, so wait for it to finish.
* English only. One room, one camera.

### Not tested yet

There was no hardware where this was built. It was tested with photos, generated video, synthetic speech, and a real Chromium
browser with a pretend camera and microphone. The automatic tests also run on Windows. **Not** tested:

* a real webcam, microphone or speaker, or real human voices
* any network camera (the addresses follow the makers' documentation)
* a live Claude account (a pretend server stood in for it)
* the whole program on Windows, macOS or WSL

Start with `cheddar camtest` and `cheddar mictest`.

## Changing it

```
pip install -e ".[dev]"
pytest          # add the real models with: cheddar download
ruff check .
```

| File | Job |
|---|---|
| `camera.py` | Gets pictures from any kind of camera |
| `detect.py` | Finds objects; turns a crop into numbers for recognising taught things |
| `world.py` | Decides what is really there, where, and what moved |
| `watcher.py` | Runs the above when something changes |
| `store.py` | The database, snapshots and ghost mode |
| `commands.py`, `inventory.py`, `text.py` | Understanding what you say |
| `brain.py` | Claude, and its budget |
| `voice.py` | Wake phrase, speech, who is speaking |
| `server.py`, `web/` | The web page |

`CHEDDAR_MODEL` and `CHEDDAR_VISION_MODEL` choose other Claude models; `CHEDDAR_HOME` and `CHEDDAR_MODELS` move the folders.
`CHEDDAR_BUILD_SPEC.md` is the original plan. Where it and this file differ, this file is right.

## Licences

Cheddar is Apache-2.0. The models it downloads have their own: D-FINE is Apache-2.0 in its original repository (the converted copy
doesn't state one), SigLIP 2 Apache-2.0, Moonshine (English) MIT, Silero VAD MIT, Supertonic: see its repository, 3D-Speaker Apache-2.0.
