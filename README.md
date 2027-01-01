# Cheddar

Cheddar watches your rooms through cameras and remembers where your things are. Ask "hey Cheddar, where are my keys?" and it
tells you where it last saw them. Tell it what is in a drawer and it remembers that too. It also does things: "open YouTube and play some
vsauce", "turn off the lights", "when everyone leaves, turn off the TV". Seeing, listening and speaking all run on your own computer; only
general questions, looks you ask for, and small cut-outs of things it isn't sure about go to Claude.

Its answers are short: *"Your keys are on the desk."* If it isn't sure, it says so: *"I think your keys are on the desk."* If they are gone, it
says where and when it last saw them.

## Install

### Windows

Download [Cheddar-Setup.exe](https://github.com/Tsivolass/cheddar/releases/latest/download/Cheddar-Setup.exe) and open it. Nothing else is needed.
Windows may warn that it doesn't know the program, because it isn't signed: choose **More info**, then **Run anyway**. Cheddar then opens in
your browser and sits next to the clock, where you can also quit it. The first start downloads about 1.3 GB.

Uninstalling leaves what Cheddar remembers in the folder `.cheddar` in your user folder. Delete that too if you want it gone.

### Everything else, and with Python

You need Python 3.11 or newer. Any computer from the last few years with 8 GB of memory will do. A graphics card is not needed, but it makes the seeing better: see below.

```
pip install .
cheddar
```

Then open <http://localhost:8000>. The first start downloads the models (about 1.3 GB, once, kept in `~/.cheddar/models`).

Other ways to start:

| Command | What it does |
|---|---|
| `cheddar --text` | Typing only. No camera, microphone or downloads |
| `cheddar --camera browser` | Uses no camera of this computer, only phones and other devices that join on the page |
| `cheddar --camera 1` or `--camera logitech` | Picks a camera by number or by part of its name |
| `cheddar --small` | A lighter detector for a slow computer, about 1.8 times as fast but worse at small things |
| `cheddar --camera bedroom/desk=0 --camera bedroom/door=1 --camera kitchen=2` | Several cameras, as `ROOM/NAME=CAMERA`. Easier on the Settings page. Each extra one costs more processor time |
| `cheddar --quiet`, `--no-voice` | Prints replies instead of speaking them; leaves the microphone alone |

### Updates

Cheddar looks at this project's releases on GitHub every few hours. It updates itself when it starts, or at night while nobody needs it, and
goes back to the version before if the new one doesn't start. On the Settings page, under **Updates**, there is a button to do it now and a
switch to turn the automatic part off. `cheddar update` does it from the command line. GitHub sees your internet address then, nothing else.

### With a graphics card

A more accurate detector is too slow for a processor (a second for each look), but not for a graphics card. Press **Use the graphics card** on the
Settings page, or run this once with Cheddar stopped:

```
cheddar gpu
```

It finds the card, downloads what is needed (about 1.3 GB for an NVIDIA card), tries it, and puts everything back if it doesn't work. From
then on Cheddar uses the bigger detector by itself. On Windows, cards of other makers can work too, through DirectML. `cheddar gpu off` goes
back to the processor. Updates keep it. After `pip install .` or installing again, do it once more.

### Setting it up to stay

| Command | What it does |
|---|---|
| `cheddar --save` and your other options | Uses those options from now on, so next time `cheddar` alone is enough. The ones saved before stay. `cheddar --save` by itself forgets them all, cameras too |
| `cheddar phones` | Lets your phones open the page, through Tailscale. The Settings page has a button for it |
| `cheddar doctor` | Checks models, camera, microphone, Claude login and the rest, and says what to fix |
| `cheddar autostart on` | Starts Cheddar when you sign in to the computer. `off` undoes it |
| `cheddar backup` | Puts everything it remembers into one file, also while it runs. `cheddar restore FILE` brings it back, and keeps what was there |

Cameras and the microphone chosen on the Settings page are kept too. A camera password is kept in `~/.cheddar/settings.json`, readable only by you.

### Claude (optional)

Without it, everything about your things still works. Claude adds general questions, "what's this?" and a second look for
things the local models can't find.

Enter an API key on the **Settings** page, under **Claude**. It is kept in `~/.cheddar/claude-key`, readable only by you, and backups leave it
out. Without a key there, Cheddar uses a login of the computer's own:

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
* **Your phone through Camo, or another app that pretends to be a camera** (OBS, DroidCam): open the app first and check that it shows
  your picture. Then `cheddar cameras` lists it, and `cheddar --camera camo` picks it by name. Leave out `--format`, `--width` and
  `--height`. On Windows such an app may have a number from 700 on. Not tested with Camo itself.
* **Network cameras**: give an address, `--camera rtsp://user:password@192.168.1.20/stream1`, or a shorthand:
  `tapo:user:password@192.168.1.20`. Also `reolink`, `hikvision`, `dahua`, `amcrest` and `eufy`. RTSP usually has to be
  switched on in the camera's own app first.
* **Phones and other computers**: they open Cheddar's page and press **Use this device**. [How to set it up](docs/phones.md).
* **Several cameras in one room** show the same things from different sides. You say which cameras share a room, on the Settings page, and
  a mug that three of them see is one mug.

A high corner, looking down at the desk or bed, works best. Small things need pixels: at 1080p, keys 3 metres away are only about 35
pixels wide, which is near the limit, so put the camera closer or use a sharper one if small things get missed.

### If it doesn't hear you well

1. The usual microphone is often the wrong one. Choose another on the Settings page, under **Microphone of this computer**, and watch the
   bar move while you speak. `cheddar mics` and `--mic` do the same without the page.
2. `cheddar mictest` listens for 15 seconds and tells you what it understood and whether the microphone is too quiet or the room too
   noisy. `--keep` saves the recording so you can listen to it yourself. Delete it afterwards.
3. On the web page, the talk button takes your next sentence without "hey Cheddar". Typing always works.

## Controlling things

It can open programs and websites, play YouTube and Spotify, work an LG TV, lights and your other computers, set timers, and follow rules of
your own. Programs, websites and YouTube work at once; the rest is connected on the **Control** page.
[Everything you can say, and how to connect things](docs/control.md).

### At your computer and around the room

On Windows it types messages into Discord, Viber, your Claude and 20 other programs, or any you add, and sends them after your yes. Hold a key to
dictate in any window. It keeps receipts and warranties, who has your drill, notes for each project, and the last 24 hours of your cameras. It lists what's in a drawer you
film, tells you when a render is done, tidies a folder and can put it all back, and counts your push-ups.
[Everything about that](docs/computer.md).

## Teaching it your things

Out of the box it knows 365 *sorts* of things, and sometimes the wrong one: a lighter may be called a bottle. You fix that by showing it.

* **Right-click a wrong label** on the live picture and choose **Edit**. Say what it is, whether it is one particular thing ("Tsiv's
  lighter") or any of its sort ("lighter"), and which category it belongs to. Cheddar learns from that picture. **Not a thing** makes it
  ignore whatever looks like that; you can undo it on the Memory page.
* **Draw a box** around something on the live picture and name it.
* **Go on talking**: for 15 seconds after an answer you don't need "hey Cheddar". Only the voice that began counts, and "that's all" ends it. In recordings
  of 37 real people 8 in 10 sentences of the same person were let in at first and 9 in 10 later on, and 1 to 3 in 100 of somebody else.
* **"Hey Cheddar, remember this item"**: hold the thing up in any room. It takes three pictures, a second apart, so turn the thing slowly.
  Later, at the computer, open **Memory**, then **To name later**, draw a box around it on each picture and give it a name.
* Teach the same thing **several times**, from different sides. Each picture helps (87% found with one, 97% with three, in a test), and
  there is no limit.
* **Teach from all angles** takes one picture from every camera in the room at the same moment, finds the thing in each, and learns from all
  the ones you tick.
* **Not sure**, on the Memory page, lists things that look like something you taught, but not clearly enough, and things whose word it doubts.
  Your answer teaches it. If you have a Claude login, Claude gets to look at these first: at most 20 a day, only the part inside the box, with
  faces hidden, and nothing marked private. Change the number, or switch it off, in **Settings**.
  **Check for mix-ups**, under Taught names, shows which names look alike and need more pictures.
* **Categories** group things: *vape* can hold *father's blu pod*, *Tsiv's mod* and *Tsiv's Veev pod*. "Where are my vapes" answers for
  all of them. If Cheddar sees one but can't tell which, it says so instead of guessing.
* If it thinks one necklace is four, say "I only have one necklace", or select them on the Memory page and join them.

The **Memory** page shows everything it remembers with every saved picture (the newest 20 for each thing), its history, and the pictures it
learned from. You can rename, move, join and delete there.

## What you can say

Start with "hey Cheddar", or type without it.

| | |
|---|---|
| Finding | "where are my keys", "find my wallet" (looks right now), "what's on the desk", "what happened" |
| Telling | "in the bed drawer I have three HDMI cables and a green USB stick", "what's in the bed drawer", "my passport is in the safe", "add my passport" |
| Teaching | Hold something up: "this is my blue mug". Or draw a box around it on the web page. Three angles work best |
| Correcting | "that's not a bottle, it's a lighter", "that's not a necklace", "rename blue mug to Tsiv's mug", "Tsiv's mod is a vape" |
| Asking | "what's this?", "what does this say?" (reads a label, using Claude), "is anyone here", "status", or any general question |
| Who was here | "remember my face", "who was here today", "is Maria here", "guard mode on" |
| A friend's home | "is Fame home", "is my drill at Fame's", "call Fame", "video call Fame", "tell Fame dinner is ready" |
| Being out | "what changed while I was out", "I always take my keys and my wallet", "do I have everything" |
| About you | "remember that I'm allergic to nuts", "Maria's birthday is May 3", "what do you know about me" |
| Your day | "what do I have tomorrow", "add dentist to my calendar tomorrow at 5", "what's next" |
| Kitchen | "add milk to the shopping list", "we're out of eggs", "what's in the fridge", "what can I cook" |
| How it is | "gaming mode", "be more cheeky", "use another voice", "speak Greek" |
| Watching | "tell me when the water boils", "watch this and tell me if it moves", "I take vitamin D every morning at 9". [More](docs/noticing.md) |
| Step by step | "guide me through changing a bike tyre", "next", "is this right?" [More](docs/noticing.md) |
| On your screen | "watch me do this", then "export the video"; "where is the export button?" [More](docs/showing.md) |
| Your things | "will the desk fit next to the fridge", "what part is this", "make my insurance list". [More](docs/belongings.md) |
| Prices, parcels | "tell me when the PS5 drops below 400 euros", "track 1234567890 with ACS". [More](docs/errands.md) |
| Languages, notes | "interpret for us", "translate the call", "take notes of this call". [More](docs/talking.md) |
| Two Cheddars | "only one of you should answer", "follow me", "continue on my other PC". [More](docs/nearby.md) |
| Games, projects | "clip that", "log that bug", "build my game tonight", "give me a hint", "two more games". [More](docs/recording.md), [and more](docs/playing.md) |
| Reading | "is this a scam", "explain this letter", "sum up this page", "quiz me", "fill in this form". [More](docs/explaining.md) |
| Files | "find the PDF about my rent", "find a stone texture", "paste the link I copied this morning". [More](docs/searching.md) |
| Around the house | "put my charger on the packing list", "I put a wash on", "what should I eat first", "is the window open", "how tidy is my room". [More](docs/household.md) |
| Money | "what am I paying for". [More](docs/costs.md) |
| With a friend | "put the cinema on Friday on our board", "watch Dune with Fame", "plan a game night with Fame". [More](docs/sharing.md) |
| Phone, lock screen | "call my phone", "call me at 7 and say get up", "ring my phone", "unlock my computer". [Phone](docs/phone.md), [unlocking](docs/unlock.md) |
| Making a game | "what did I break", "what's missing in my scene", "translate my game into Greek", "test my level tonight". [More](docs/making.md) |
| After a game | "make a 30 second trailer", "what did I do wrong", "where was I in Elden Ring", "back up my saves". [More](docs/replays.md) |
| Work | "I have a meeting", "check this before I send it", "what needs me in my inbox", "has my password leaked". [More](docs/working.md) |
| Going back | "bring back essay.docx as it was this morning", "what did I change today", "sort my photos". [More](docs/undoing.md) |
| Every day | "cook with me", "whose turn is it to do the dishes", "how did I sleep". [More](docs/cooking.md) |
| Together | "show Fame this window", "listen together with Fame". [More](docs/jointly.md) |
| Your rooms | "help me find my keys", "show this sofa in my room", "pretend I'm home until Sunday". [More](docs/rooms.md) |
| Your life | "when did I last see the dentist", "help me decide", "is everything ready for my trip". [More](docs/living.md) |
| Without Claude | "install the offline brain", "what's 17 percent of 240". [More](docs/offline.md) |
| Doing | "open Unity", "play my chill playlist on Spotify", "turn off the lights", "wake me up at 7". [More](docs/control.md) |
| Privacy | "ghost mode", "ghost mode off", "forget my keys", "forget everything" |
| People | "this is Maria, she's trusted", "Tsiv is bypass" (see below) |
| Everything else | "which features are currently available", "is there a feature for parcels", "save the features as a file" |

**[Every feature on one page](docs/features.md).** On your own computer, "which features are currently available" shows the same list with what is ready, what is switched off, and what still needs something.

### Who may do what

Typing is always trusted. By voice, until you introduce somebody, anyone can use it but nobody can switch on ghost mode or delete.
Say "this is Alex, Alex is bypass" to become the first person who can. After that, strangers can still ask questions but cannot change
anything. To add someone else, say "this is Maria, she's trusted"; Maria then says "hey Cheddar, this is my voice, please remember me".
Very short sentences don't carry enough voice to tell who is talking, so say a few more words when it asks. Recognising voices is a convenience, not a lock: a recording of you would pass.

Turning off a computer, closing programs and opening files is only for the **owner**, whose face Cheddar has to see. You can give somebody
the same right: once Cheddar knows their face, say "Tsiv is bypass". From then on their face counts as yours.

* "Tsiv is bypass for 3 hours", or "until Sunday": ends by itself.
* "Tsiv is not bypass any more" takes it back, and so does "forget Tsiv's face". "Who is bypass?" tells you who has it.
* Only the owner can give it or take it away: seen by the camera, typed, or in Settings under **People I know**. Somebody with bypass can't pass it on.
* It counts on that one Cheddar. For your face to count at a friend's, your friend says it to theirs.

### Faces

Faces are off until somebody asks to be remembered: "remember my face", or on the Settings page. Say it three times from slightly different
angles, including a little from the left and the right. For someone else, say "remember Maria's face"; Maria then has to agree out loud.
"Forget my face" undoes it, and hides that face in the pictures kept so far.

* People it doesn't know are "someone I don't know". Nothing about their face is stored, and their faces are hidden in every picture it
  saves. So is yours, until it knows you.
* "Guard mode on": it says so out loud, and notes the time, when someone it doesn't know comes in. It doesn't keep a picture. It can
  also send a message to your phone, if you switch that on in Settings.
* Once you have introduced somebody by voice, voices it doesn't know can't ask who is or was here.
* Somebody whose face it can't see at the moment is "probably" there, not simply there.
* If something disappears while somebody was right next to it, it says they *probably* took it. That is a guess, and it says so.
* Like voices, this is a convenience and not a lock: a photo of you could pass. Only the owner's face gives permissions, and the faces the owner gave bypass.

### Hand signs

Hold a hand up to a camera for a moment. An open palm pauses the music and stops an alarm. Thumbs up means yes and answers a call, thumbs down means
no. Cheddar only looks for hands while one of these could mean something, and keeps nothing of it. The switch is in Settings, under **How I am**.

### Before you leave

Tell it "I always take my keys and my wallet". It also learns by itself what you usually take. If one of them is still in view when you say "I'm
leaving", or when a camera in a hall or by a door sees you, it says so. If you are gone already, it goes to your phone, if alerts are on.

### Habits

When you ask for the same thing around the same time on four days in two weeks, it asks once whether it should do that by itself. It never does
so without your yes.

### Calendar

In Settings, under **Calendar**, paste the secret address of your Google, iCloud or Outlook calendar; the page says where to find it. Cheddar
only reads it. What you add by voice stays in Cheddar and doesn't appear in your real calendar.

### Kitchen

The shopping list is on the **Control** page, so you have it on your phone in the shop. For the fridge, take a photo with the door open, or
say "look in the fridge" with a camera that sees it. Claude says what is in it, so that needs a key.

### While you play

When a game starts, Cheddar uses much less of the graphics card and doesn't talk over it. Calls, alarms and timers still come through. It
knows a game by its folder (Steam, Epic and so on) or by it filling the screen. If it misses one, say "gaming mode".

### Greek

Say "speak Greek", or choose it in Settings. "Hey Cheddar" stays the same, and after it you can use Greek or English. With synthetic voices it
understood about 39 of 42 common commands by itself; for the rest it asks Claude, if you have entered a key. The pages stay in English.

### Two homes

Two people who each run Cheddar can call each other with voice and video, and send messages that are said out loud. Their Cheddars can also
answer each other's questions (who is home, where a thing is) and learn from each other what things look like. Each person chooses what to share, and everything starts switched off. It uses Tailscale, a free private network, so nothing is opened to the internet.
[How to set it up](docs/two-houses.md).

### From your phone

With [Tailscale](https://tailscale.com) on both the computer and the phone, press **Let my phones open this page** on the Settings page and
scan the code. The phone can then show the page, be a camera, listen, and get alerts. The code has a key in it, so keep it to yourself.
[All the steps](docs/phones.md).

## Privacy

* Ghost mode stops the camera and all writing to disk, at the database level, and stays on after a restart.
* "Forget my wallet" also deletes its history, pictures and what you taught about it. It can still appear in the background of pictures
  of other things; "forget everything" deletes those too, and the faces it knows. Only the voices you introduced stay.
* Sound is never saved. Sentences that don't start with "hey Cheddar" are forgotten again. The page shows the last one while it is open,
  so you can see what the microphone understands; it is never written down or sent to Claude. (`--debug` prints them
  to the terminal.)
* Pictures go to Claude when you ask something that needs one, and small cut-outs when it isn't sure what a thing is (at most 20 a day, faces
  hidden; 0 in Settings switches it off). `--no-cloud-pictures` forbids both.
* What you told it about yourself goes along with general questions to Claude, and so do your next two weeks from the calendar and the shopping
  list. Never to a friend's Cheddar. **Memory**, **About you** shows it and forgets it.
* A photo of the fridge goes to Claude and is not kept.
* Rewind, screen memory, the week and the posture reminder are off until you switch them on, stay on this computer and stop in ghost mode. Rewind is
  deleted after 24 hours, screen memory after 14 days, the week after five weeks. None of it is ever sent to Claude, except the pictures of a guarded visit below.
* With a key, Claude gets the photo of a paper you show, a few pictures of a drawer you scan, up to 10 times a day a few pictures of a visit while the guard is on, and
  the names of the files in a folder if you ask for a special way of tidying.
* A picture of a spot you ask it to watch goes to Claude when something changes there, at most 90 a day, faces hidden. So does one of your work when a guide looks along,
  after you agreed, and one of a part you ask about. A photo you measure with stays here.
* Pointing at the screen sends Claude a picture of that one window, after you agreed. Private windows, banks and password managers never. What you showed it once stays here.
* Interpreting and translating send the words to Claude, never the sound. Notes of a call need your friend's yes, and only the summary uses Claude.
* A price is looked up at the shop's own page, and a parcel at the courier, who gets the number and nothing else.
* A safe copy is locked before it leaves your computer. Whoever keeps it can't open it. Files, pages and calls that move to another computer are encrypted on the way.
* What it notices when you fall asleep and your list of medicines stay on this computer, and are never sent to a friend. If you speak Greek with it, what you say about medicine is
  translated by Claude.
* Clips, bugs and play tests stay on this computer. Recording is off until you switch it on, never touches private windows or your microphone, and what you don't clip is gone after a
  minute. A play test at a friend's is only sent after they saw it and said yes.
* A hint, a check for a scam, a letter, a summary and question cards go to Claude, after you agreed to pictures. What forms are filled with never does, and backups leave it out.
* Finding files by what's inside happens on this computer, and so does what you copied. Both are off until you switch them on, and passwords are left out.
* The packing list, the laundry, dates on food and pictures of windows and of your tidy room stay on this computer. A picture of your open bag only goes to Claude if you switch that on, faces hidden.
* Your phone rings over Tailscale, straight from your computer. The app holds the key to your Cheddar, so remove a lost phone on the Tools page.
* The password for unlocking is kept by Windows, encrypted, for a small service apart from Cheddar. Cheddar never sees it. [More](docs/unlock.md)
* If you and a friend both switch on **Know the same faces**, each gets the numbers that the other's Cheddar made of a face, never a picture. You can leave anybody out.
* Older versions of your files, copies of game saves, and pictures of your games for "where was I" are off until you switch them on, and stay on this computer.
* When Claude reads a ticket, a recipe, a message you are about to send, or a moment of a game, it is because you asked. Passwords, keys and card numbers are taken out of the message first.
* "When did I last…" sends Claude a few lines only if the answer isn't clear. Never payments, medicine or who was here.
* For a leaked password, your browser asks haveibeenpwned.com about the first five characters of its fingerprint. The password itself goes nowhere, not even to Cheddar.
* A window you show a friend goes straight to their computer, after they say yes, and is not saved.
* Subscriptions are worked out on this computer. A file from your bank is read and not kept.
* What you dictate, and what you have typed into other programs, is not kept.
* A call goes from one Cheddar to the other through Tailscale, which encrypts it. It is never recorded, and nobody sees or hears anything before
  somebody answers. Your camera is only shown in a video call, or when you say "camera on".
* Your calendar's address is a secret, so backups leave it out, like the key for Claude.
* What you ask to play goes to YouTube or Spotify, as if you had typed it there. The weather comes from open-meteo.com, which gets the town you
  set and nothing else. The TV and the lights are reached inside your own network.
* Alerts, if you switch them on, go to your phone through its browser's message service (Google, Apple, Mozilla or Microsoft), encrypted so
  that the service can't read them.
* If you share your training with a friend, their computer gets the names, and for each example the part of the picture inside the box, with
  faces hidden. Never the rest of the picture, and nothing marked private.
* Snapshots, memory, voiceprints and faceprints are in `~/.cheddar`, not encrypted. Delete the folder and they are gone. Backups hold all of
  it, too.
* The web page is only reachable from the same computer. `--host 0.0.0.0` opens it to your network behind a key in the address, but
  without encryption: use it only on a network you trust. If you put another web server or tunnel in front of it, start Cheddar with
  `--address`, so that it knows visitors may come from elsewhere.

## How well it works

Measured on a 4-core cloud machine without a graphics card. These are photos and synthetic voices, not your room.

| What | Result |
|---|---|
| Household objects in 213 photos (LVIS) | Average precision 0.59 (IoU 0.5) with one look; 0.64 with the detector for graphics cards. On half of them, looking closely raised the first from 0.58 to 0.61, and from 0.66 to 0.70 for small things |
| Wrong words, same photos | Of the things both could be scored on, 15 in 100 had a wrong word; 12 with the detector for graphics cards |
| Doubting its own words, 767 things in the same photos | It doubts 74 in 100 of the wrong words and 18 in 100 of the right ones. Of the words it states as a fact 95 in 100 are right, instead of 86 |
| The usual 80-class kind of detector, same 213 photos | 0.36 (RF-DETR Medium). It has no word for keys, wallet or glasses |
| Finding 20 taught objects in 76 new scenes | 87% found after one example picture, 94% after two, 97% after three. With three, nothing was given a wrong taught name; with fewer, 0.4% of scenes had one. The limit is a little stricter now, because in a second test (21 other things, 80 scenes) lookalikes got a taught name in 4 scenes; now that is 1, and it finds 76 instead of 78 |
| Hearing "hey Cheddar" (23 commands in synthetic, mostly accented voices) | 22 at a normal distance, 20 from far away with echo and noise. No false alarms in 21 similar sentences |
| Knowing a voice again, 37 real people in meetings and with accents | 6 to 7 in 10 sentences after one sentence, 8 in 10 once it has heard more. 1 to 5 in 1000 sentences of somebody else are taken for them |
| Words wrong, 11 real Greek speakers of English | 3 in 100; 26 in 100 with added echo and noise. The model used before got 11 and 64 |
| Naming a face from one look, 10 people known | 97% at 100 pixels wide, 91% at 60, 77% at 40, 41% at 30. No wrong names, and none for 220 strangers. It takes three looks that agree before it says a name |
| Speed | 0.4 s for a glance, 2 s for a close look, about half a core while the room is still |

The taught-object limit was chosen on those same scenes, so expect a little worse at home. The faces were published photos of
celebrities, made small and blurry, which probably flatters it too. In a very small test it recognised people from African countries less
often, and relatives were not tested. The settings for hearing its name were chosen on the same voices, so that will be a little worse too.

### Known limits

* It sees the surface of things. It can't see into drawers, and it can't tell two identical chargers apart.
* Small or half-covered things are missed, or called something similar. Teaching them helps a lot.
* It doesn't listen while it talks, so wait for it to finish.
* English and Greek only, and Greek less well. The hearing model knows 25 languages; pieces of words in other alphabets are switched off.
* Two Cheddars in one room both hear "hey Cheddar", and both answer, unless you say "only one of you should answer" at both. They recognise each other's voice and don't answer that, except very short sentences
  such as "Yes?" and sometimes in a room with a lot of echo.
* On a call it takes the friend's voice out of what your microphone hears. With loud speakers close to the microphone a little may be left; headphones
  solve that.
* It can't follow a thing from room to room unless you have taught it; an untaught cup in the kitchen is simply another cup.

### Not tested yet

There was no hardware where this was built. It was tested with photos, generated video, synthetic speech, and a real Chromium
browser with a pretend camera and microphone. The automatic tests also run on Windows and macOS; on Windows the installed program and its
models are tried too. **Not** tested:

* typing into the real programs: it was tried on Windows in a window of its own. The keys for Discord, Slack, Teams, Telegram, Signal and ChatGPT come from their makers'
  pages, the others from guides, so some may need correcting in Settings
* dictation with a real key and microphone, real receipts, a real Unity project, a real render
* counting exercises on people in a real room. It was tried on a few published videos
* watching, guides, part names and pointing with the real Claude: a pretend one stood in for it. Real boiling water and real people asleep neither
* the real pages of shops and couriers, which may refuse programs or look different
* two computers with real microphones in one room, music that moves between real speakers, and reading the address out of a real browser
* recording with a graphics card, and with sound: on GitHub's Windows machine, which has neither, only the plain way could be tried
* hints and counted matches in real games, a real build at night, a real play test at a friend's
* the checks for scams, letters, summaries and hints with the real Claude, and real forms other than a page made for it
* finding files on somebody's own computer, and on a graphics card. In a test with 40 documents among 640 the right one came first for 9 in 10 questions in English and 8 in 10 in Greek
* Netflix, VLC and a real LG TV for films together, and files from real banks
* packing, windows, dates on food and tidiness with real cameras in a real home
* the offline brain on a graphics card. Without one it was tried on Windows
* interpreting between real people. Short Greek sentences are often misheard
* a real microphone or speaker, or real human voices. One webcam on one Windows computer is confirmed to work
* faces of people who move about in a real room: the face numbers come from published photos
* Tailscale, or two real homes: the link, calls and the training were tested between two copies on one computer. For calls, a pretend sound card
  with an echo stood in for a room
* Greek spoken by real people
* hand signs on a real camera (photos were used), and gaming mode with real games
* a real Google, iCloud or Outlook calendar: files in the same format stood in for them
* a real phone as a camera, and alerts arriving on one: a Chromium browser with a pretend camera stood in for it, and the messages were
  checked against the example in the standard
* one room seen by several real cameras. How alike a thing looks from two sides was measured on photos
* starting at sign-in on real Windows and macOS
* the installer and the updates on somebody's own computer. They are tried on a Windows machine of GitHub's for every version
* any network camera (the addresses follow the makers' documentation)
* a live Claude account (a pretend server stood in for it)
* a graphics card. Installing for one, and going back when it doesn't work, was tried on a computer without one
* a real LG TV, real lamps, Spotify, YouTube and the weather service: pretend ones that follow the documentation stood in for them
* opening programs, changing the volume and turning off on somebody's own Windows computer, and waking one up over the network
* the whole program, with its models, on macOS or WSL

Start with `cheddar doctor`, `cheddar camtest` and `cheddar mictest`.

## Changing it

```
pip install -e ".[dev]"
pytest          # add the real models with: cheddar download
ruff check .
```

To publish a version, change `__version__` in `cheddar/__init__.py`, describe it in `NEWS.md`, and get it onto `main`. When the tests have
passed there on Linux and Windows, GitHub builds the installer and publishes it, and every Cheddar finds it. The tests on a Mac run too, but don't hold it up.

| File | Job |
|---|---|
| `camera.py` | Gets pictures from any kind of camera |
| `detect.py` | Finds objects; turns a crop into numbers for recognising taught things |
| `world.py` | Decides what is really there, where, and what moved |
| `watcher.py` | Runs the above when something changes |
| `house.py` | Everything about more than one room: teaching, correcting, joining, pictures to name later |
| `faces.py`, `visits.py` | Recognising people who agreed to it, and who was here when |
| `store.py` | The database, snapshots and ghost mode |
| `commands.py`, `inventory.py`, `text.py` | Understanding what you say |
| `brain.py` | Claude, and its budget |
| `asking.py` | The second look by Claude at what it isn't sure about |
| `actions.py`, `pc.py`, `music.py`, `tv.py`, `lights.py`, `lan.py` | Doing things: what is said for them, and each thing that can be controlled |
| `routines.py`, `when.py`, `weather.py` | Timers, reminders, rules, who is home, the briefing |
| `graphics.py` | Using a graphics card |
| `internet.py` | Safe connections, and saying what is wrong with one |
| `voice.py`, `letters.py` | Wake phrase, speech, who is speaking; keeping the hearing to English and Greek |
| `server.py`, `api.py`, `control.py`, `web/` | The web pages |
| `link.py`, `friends.py`, `training.py` | Talking to a friend's Cheddar, what it is told, and learning from it |
| `calls.py`, `sound.py` | Calls and spoken messages between friends, and taking the echo out |
| `daily.py`, `changes.py`, `habits.py`, `agenda.py`, `everyday.py` | What changed, leaving, habits, about you, calendar, kitchen, and their part of the pages |
| `messages.py`, `keys.py`, `dictation.py` | Typing into other programs, the keyboard, dictation |
| `atdesk.py`, `desk.py`, `screens.py`, `unity.py`, `waiting.py`, `jobs.py` | What is said at the computer; the week and notes, screen memory, Unity, "it's done", tidying |
| `athome.py`, `papers.py`, `reading.py`, `lending.py`, `scan.py`, `rewind.py`, `body.py` | What is said around the room; papers, reading text, lending, scanning, Rewind, exercise and posture |
| `more.py`, `records.py` | Putting those together, and their part of the pages |
| `tools.py`, `*_page.py` | The frame that the parts below plug into, and their sections of the Tools page |
| `noticing.py`, `lookout.py`, `spot.py`, `guide.py`, `dozing.py`, `medicine.py` | Watching a spot, step by step, falling asleep, medicine |
| `showing.py`, `learned.py`, `steps.py`, `repeating.py`, `finding.py`, `desktop.py`, `pointing.py` | Doing again what was shown once, and pointing at the screen |
| `belongings.py`, `measure.py`, `fitting.py`, `owned.py`, `insurance.py`, `pdf.py` | Measuring, what fits where, parts, what is there already, the insurance list |
| `errands.py`, `prices.py`, `parcels.py` | Prices and parcels |
| `talking.py`, `interpret.py`, `oncall.py`, `minutes.py` | Interpreting, words on a call, notes of what was said |
| `nearby.py`, `nearest.py`, `handover.py`, `clipboard.py`, `follow.py`, `safecopy.py`, `recoverywords.py` | Only the nearest answers, pages and files that move on, following, the safe copy |
| `recording.py`, `recorder.py`, `ffmpeg.py`, `monitors.py`, `loopback.py`, `clips.py`, `bugs.py`, `unitylog.py`, `playtests.py`, `playtest.py`, `devlog.py` | The last minute of a game, bugs, play tests, the devlog |
| `playing.py`, `hints.py`, `ingame.py`, `counting.py`, `gamenight.py`, `nightbuild.py`, `desks.py`, `places.py` | Hints, counting matches, game nights, building at night, setups of windows |
| `explaining.py`, `scam.py`, `office.py`, `gist.py`, `quiz.py`, `forms.py`, `infront.py`, `structured.py` | Scams, letters, summaries, question cards, forms |
| `household.py`, `packing.py`, `bagwatch.py`, `laundry.py`, `eatfirst.py`, `packet.py`, `opened.py`, `tidy.py`, `forecast.py` | Packing, laundry, dates on food, open windows, tidiness |
| `searching.py`, `files.py`, `index.py`, `indexer.py`, `gather.py`, `contents.py`, `filereader.py`, `meaning.py`, `pieces.py`, `copied.py` | Finding files and assets by what is in them, and what was copied |
| `costs.py`, `paying.py`, `statement.py` | What you pay for again and again |
| `sharing.py`, `board.py`, `film.py`, `players.py` | The board and the film with a friend |
| `offline.py`, `ownbrain.py` | Sums, and the AI on this computer |
| `gestures.py`, `gaming.py`, `greek.py` | Hand signs, gaming mode, Greek |
| `phones.py`, `alerts.py` | The page's private address for phones, and messages to them |
| `update.py`, `keeper.py` | New versions: finding, installing, going back. The keeper is the process that starts Cheddar again |
| `windows/` | `Cheddar.exe`, the installer, and how both are tried |
| `computer.py`, `cli.py` | Commands, saved options, autostart, backups |

`CHEDDAR_MODEL` and `CHEDDAR_VISION_MODEL` choose other Claude models; `CHEDDAR_HOME` and `CHEDDAR_MODELS` move the folders.
After changing the detector's words, run `tools/make_words.py`. `CHEDDAR_BUILD_SPEC.md` is the original plan. Where it and this file differ, this file is right.

## Licences

Cheddar is Apache-2.0. The models it downloads have their own: D-FINE is Apache-2.0 in its original repository (the converted copy
doesn't state one), SigLIP 2 Apache-2.0, Parakeet Ultra by Moondream (hears English), made from NVIDIA's Parakeet TDT 0.6b v3, both CC BY 4.0, Silero VAD MIT, Supertonic: see its repository, 3D-Speaker Apache-2.0,
YuNet (finds faces) MIT, SFace (tells them apart) Apache-2.0, MediaPipe's palm and hand models Apache-2.0,
PP-OCRv5 (reads text) Apache-2.0, RTMPose (finds joints) Apache-2.0. The offline brain is Gemma 4 (Apache-2.0), run by llama.cpp (MIT). File search uses EmbeddingGemma 2 (Apache-2.0).
Recording games uses ffmpeg, a program of its own under the GPL, which is downloaded from the Jellyfin project when you switch it on.
The insurance list is set in DejaVu Sans, whose licence is in `cheddar/print-licence.txt`.
