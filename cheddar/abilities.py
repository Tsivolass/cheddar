"""Everything Cheddar can do, once: "help", "which features are available", the Tools page and docs/features.md are all made from this list.

A test says every example to Cheddar, so a feature that isn't here, or a sentence that stopped working, shows up there.
"""

from dataclasses import dataclass

NEEDS = {"camera": "a camera", "claude": "a Claude key", "friend": "another Cheddar that is linked with this one", "windows": "Windows", "spotify": "Spotify",
         "tv": "your LG TV", "lights": "your lights", "city": "your town", "owner": "your face", "phone": "your phone, connected"}
# Where to get it: a sentence, and the page.
HOW = {"camera": ("Add a camera on the Settings page.", "settings#cameras"), "claude": ("Put in a key on the Settings page.", "settings#claude"), "friend": ("Link it on the Settings page, under Friends.", "settings#friends"),
       "windows": ("This only works on Windows.", ""), "spotify": ("Connect it on the Control page.", "control"),
       "tv": ("Connect it on the Control page.", "control"), "lights": ("Connect them on the Control page.", "control"), "city": ("Say: my city is Athens.", "control"),
       "phone": ("Connect it on the Tools page, under My phone.", "tools#myphone"),
       "owner": ("Say: remember my face. Then choose yourself in Settings, under People I know.", "settings#faces")}


@dataclass(frozen=True)
class Feature:
    name: str
    does: str
    say: tuple                 # examples, each one is understood
    needs: tuple = ()          # keys of NEEDS: without them it doesn't work
    switch: tuple = ()         # (state of the store, is it on from the start, what to say or do to switch it on)
    better: str = ""           # what works better with something, in words


def _f(name, does, say, needs="", switch=(), better=""):
    return Feature(name, does, tuple(say.split(" / ")), tuple(needs.split()), switch, better)


TOPICS = {
    "Finding things": [
        _f("Where is it", "Remembers where your things were seen last, and looks for them right now.", "where are my keys / find my keys / show me my keys", "camera"),
        _f("What you tell it", "Remembers where you say something is, also without a camera.", "my passport is in the safe / where is my passport"),
        _f("Drawers and boxes", "Keeps a list of what is in each drawer.", "in the bed drawer I have three HDMI cables and a USB stick / where can I find an HDMI cable / what's in the bed drawer / list my stashes / I took two HDMI cables / I moved my passport to the desk drawer"),
        _f("Scan a drawer", "Writes down what is in a drawer from a few pictures.", "scan my desk drawer", "camera claude"),
        _f("Best guess", "Says where something usually turns up when it can't see it.", "where could my keys be", "camera"),
        _f("Lost something", "Looks through every camera, then gives you the places to try, the likeliest first, and watches for it.",
           "help me find my keys / i lost my keys / search everywhere for my keys / not there / found them in the car / ask claude to look", better="With a camera it looks itself."),
        _f("What happened here", "Tells you what is in the room, what moved and what changed.", "what's in the room / what happened / what changed since this morning", "camera"),
        _f("Rewind", "Shows you the moment something left its place, from the last 24 hours.", "show me when my wallet left the desk / go back to 5 pm", "camera", ("rewind", False, "rewind on")),
        _f("Forgotten things", "Shows what you haven't used for a long time.", "when did I last use my camera / what's gathering dust", "camera"),
        _f("Reminders about a thing", "Tells you when you leave something behind.", "remind me about my wallet / stop reminding me about my wallet", "camera"),
        _f("Before you leave", "Learns what you always take, and tells you what is still here.", "I always take my keys and my wallet / do I have everything", "camera"),
    ],
    "Learning what things are": [
        _f("Teach it a thing", "Hold something up and name it, or draw a box on the page.", "this is my blue mug / teach blue mug / what have I taught you / unlearn blue mug", "camera"),
        _f("What is this", "Says what you hold up, or reads what is on it.", "what's this / what does this say", "camera", better="Claude makes it know far more things."),
        _f("Put it right", "Corrects names, and joins things that are one and the same.", "that's not a bottle, it's a lighter / that's not a necklace / I only have one necklace / rename blue mug to Tsiv's mug", "camera"),
        _f("Sorts of things", "Keeps similar things together.", "Tsiv's mod is a vape / where are my vapes / what vapes do I have"),
        _f("Name it later", "Takes pictures now, and you name the thing later on the Memory page.", "remember this item", "camera"),
        _f("Ask Claude when unsure", "Sends only the cut-out of a thing it isn't sure about, with faces hidden. You set how often on the Settings page.", "", "camera claude"),
    ],
    "People": [
        _f("Know a face", "Recognises people who asked for it. Faces stay on this computer.", "remember my face / forget my face / whose faces do you know", "camera"),
        _f("Who was here", "Says who is here and who was.", "is anyone here / who was here today / is Maria here", "camera"),
        _f("Guard mode", "Tells you when somebody it doesn't know comes in.", "guard mode on / guard mode off", "camera"),
        _f("Know a voice", "Knows who is talking, so strangers can't change or delete anything.", "this is Maria, she's trusted / who do you trust"),
        _f("Bypass", "Somebody you trust as much as yourself counts as the owner too, by face. For good, or for a while.", "Maria is bypass / Maria is bypass for 3 hours / Maria is not bypass any more / who is bypass", "owner"),
        _f("About you", "Remembers what you tell it about yourself and others.", "I'm allergic to nuts / Fame's birthday is 3 May / what do you know about me / forget that I'm allergic to nuts"),
        _f("Lending", "Knows what you lent and borrowed, and reminds you when you visit that person.", "I lent Fame my drill / what have I lent"),
    ],
    "Music, TV and lights": [
        _f("YouTube", "Finds and plays a video on this computer or the TV.", "open youtube and play some vsauce"),
        _f("Spotify", "Plays songs, artists and your playlists.", "play my chill playlist on spotify / what song is this", "spotify"),
        _f("Play and pause", "Works with whatever is playing.", "pause / next song / turn it up / set the volume to 30"),
        _f("LG TV", "Turns it on and off, opens apps and changes the input.", "boot up my TV and play some vsauce / open netflix on the TV / switch the TV to HDMI 2 / turn off the TV", "tv"),
        _f("Lights", "Philips Hue, WiZ and Home Assistant.", "turn off the lights / make the lights blue / dim the bedroom lights to 20%", "lights"),
    ],
    "Your computer": [
        _f("Programs and websites", "Opens, closes and switches to them.", "open unity / close discord / switch to chrome / open github.com"),
        _f("Turn off and lock", "This computer, and your other ones too. Asks before it turns anything off.", "turn off the main pc / turn on the laptop / lock my computer / take a screenshot"),
        _f("Unlock", "Opens the lock screen from your phone, once you have typed your password into its own window on that computer.", "unlock my computer", "windows"),
        _f("Type in any app", "Writes messages in Discord, Viber, Claude and other programs, and sends them when you say so.", "message Fame on Discord: dinner is ready / message Mike on Discord and say hop on / ask my Claude how magnets work / type hello / send it"),
        _f("Dictation", "Hold a key and talk, and it types what you say into any program. You choose the key on the Settings page.", "dictation on / dictation off"),
        _f("Tidy a folder", "Shows you a plan first, and can put everything back.", "clean up my downloads folder / put everything back"),
        _f("Undo for your files", "Keeps earlier versions of your files, so a change or a delete can be taken back.", "bring back essay.docx as it was this morning / undo my changes to notes.txt / what did I change today / keep old versions of my files", "", ("undo on", False, "keep old versions of my files")),
        _f("Sort your photos", "Finds copies, look-alikes, blurry and dark pictures, and removes only what you tick.", "sort my photos / find duplicate photos / find blurry photos in my pictures"),
        _f("Show it once", "Do something on the screen once, and it can repeat it.", "watch me do this / that's it / export the video / what have you learned", "windows owner"),
        _f("Point at it", "Draws a ring around what you have to click.", "where is the export button / show me how to rename this layer", "windows claude"),
        _f("Set up my desk", "Opens the programs of a task and puts their windows where they were.", "remember this desk as streaming setup / what setups do I have", "windows"),
        _f("Tell me when it's done", "Watches a download, render or build, and tells you.", "tell me when the render is done"),
        _f("Find a file", "Finds files by what is in them, and photos by what they show.", "find the PDF about my rent", "", ("file search", False, "switch on file search")),
        _f("Find a game asset", "Finds textures, sounds and models on your disk by a description.", "find a stone texture", "", ("file search", False, "switch on file search")),
        _f("What you copied", "Brings back links and text you copied in the last three days.", "paste the link I copied this morning", "windows", ("copied", False, "remember what I copy")),
        _f("Screen memory", "Remembers which pages and programs were open, so you find them again.", "what was that site I had open yesterday", "windows", ("screen memory", False, "screen memory on")),
        _f("Meeting mode", "Pauses music, keeps quiet, puts your private windows away and opens your notes.", "meeting mode / I have a meeting / meeting is over / hide Discord in meetings"),
        _f("Before you send", "Looks over what you wrote for a missing attachment, gaps, a wrong date and secrets.", "check this before I send it / is this okay to send / fix it", "windows", better="Claude also looks at tone and mistakes."),
        _f("Inbox in a minute", "Says who needs something from you, and drafts an answer. It never marks or sends anything.", "what needs me in my inbox / read my important mails / draft an answer to Maria",
           better="Connect your mail on the Tools page. Claude makes it much better."),
        _f("Leaked passwords", "Looks up whether a password has turned up in a leak, without sending the password.", "has my password leaked"),
        _f("Your honest week", "Says how much time went into what.", "how was my week", "", ("honest week", False, "Switch it on on the Records page")),
    ],
    "Your day": [
        _f("Timers and alarms", "As many as you like, with names.", "set a timer for 10 minutes / wake me up at 7"),
        _f("What to take along", "You say that you're going, and I tell you what to take. Anywhere, without GPS or a camera.",
           "when I'm going to the studio, remind me to take my earphones / remind me to take my cable as well / what do I have to take to the studio / delete the last reminder"),
        _f("Reminders", "At a time, or later.", "remind me to call Fame at 6 / turn off the TV in 30 minutes"),
        _f("Calendar", "Reads your Google, iCloud or Outlook calendar and keeps its own entries.", "what do I have tomorrow / add dentist to my calendar friday at 5 / what's next", better="Paste the address of your calendar in Settings to have it read out."),
        _f("Ask my life", "Answers about your own life from everything it keeps, and says where from.", "when did I last see the dentist / how much did I pay for the internet in March / how often did I go to the gym this month / when did I buy my headphones / what did I do last Tuesday", better="Claude reads the closest lines when the answer isn't plain."),
        _f("Decide with me", "Asks up to three short questions, says what it would do and why, and can ask later how it went.", "help me decide / should I buy the desk or the chair / decide with me: move or stay / what did I decide", better="With Claude the questions fit what you are deciding."),
        _f("Travel desk", "Keeps tickets and bookings by day, says when to leave and what is missing.", "I'm leaving for Athens on Friday / my trip to Thessaloniki / what time is my train / what's the address of the hotel / when do I have to leave / is everything ready for my trip / it takes 40 minutes to the airport", better="With Claude it reads a ticket from a photo, a PDF or a pasted mail."),
        _f("Weather", "Now, today and the next days.", "will it rain today / what's the weather tomorrow", "city"),
        _f("Morning briefing", "Weather, calendar, birthdays, letters and what waits for you.", "give me the briefing"),
        _f("Coming and going", "Turns things off when you leave, and on when you're back.", "I'm leaving / I'm home / good night"),
        _f("Your own rules", "Does something by itself when something happens.", "when I sit at my desk after 6, open Unity / when I say movie time, turn off the lights / what are my rules"),
        _f("Habits", "Asks once whether it should do by itself what you ask for every day.", "what are my habits", "", ("habits", True, "")),
        _f("Our board", "Dates, shopping and notes that you and a friend both see.", "put the cinema on Friday on our board / what's on our board", "friend"),
    ],
    "At home": [
        _f("Watch this for me", "Keeps an eye on one thing and tells you when something happens.", "tell me when the water boils / watch this and tell me if it moves / what are you watching / stop watching", "camera", better="Some things need a Claude key."),
        _f("Step by step", "Takes you through a repair or a build, one step at a time.", "guide me through changing a bike tyre / next / repeat / what do I need / stop the guide", "claude"),
        _f("Shopping list", "Everybody in the room can add to it. It's on your phone too.", "add milk to the shopping list / what's on the shopping list"),
        _f("Fridge", "Remembers what is in the fridge from one photo.", "look in the fridge / what's in the fridge", "camera claude"),
        _f("What can I cook", "Suggests something from what you have, and knows what you can't eat.", "what can I cook", "claude"),
        _f("Eat this first", "Knows what goes off when, and says so before dinner.", "what should I eat first / the milk goes off on friday", "", ("eat first", True, "")),
        _f("Cook with me", "Reads a recipe one step at a time, offers the timers, changes the amounts, and says so if the stove may be forgotten.",
           "let's cook the lentil soup / cook with me / next step / repeat that / how much flour / what's left / set the timer / for six people / watch the pan / stop cooking",
           better="With a Claude key it writes and reads recipes, and with a kitchen camera it watches the pan."),
        _f("Whose turn is it", "Keeps count of the chores, fairly, and says who is next.", "whose turn is it to do the dishes / I did the dishes / who does the most / dishes are for Tsiv and Maria / skip me today"),
        _f("Spare parts", "Knows which bulb, filter or battery things take, when you changed it, and where a spare is.",
           "the bathroom lamp takes a GU10 bulb / which bulb does the bathroom lamp take / I changed the vacuum filter today / do we have a spare / put it on the shopping list"),
        _f("Packing", "You say what goes along. It ticks things off when you say so, or when it sees them go into the bag.", "put my charger on the packing list / what's left to pack / I packed the charger", better="With a camera it also notices by itself."),
        _f("Laundry", "Tells you when the machine is done, and again if you forgot it.", "I put a wash on"),
        _f("Something's open", "Notices when a window or a door is still open.", "is the window open / what's open", "camera"),
        _f("How tidy is it", "Compares the room with how you want it, and says what to put away.", "how tidy is my room", "camera"),
        _f("Will it fit", "Measures things and gaps.", "the desk is 120 by 60 cm / will the desk fit next to the fridge / how big is this"),
        _f("Furniture in your room", "Shows a sofa or a table at its real size in a photo of your room. Add the photos on the Tools page.",
           "show this sofa in my room / will this table look good there"),
        _f("While you are away", "Puts lights on and off as if somebody was home, after everybody has left.",
           "pretend i'm home while i'm away / i'm away until sunday make it look like somebody is home / stop pretending / learn my lights", "lights"),
        _f("What part is this", "Names screws, cables and batteries, and says where to buy them.", "what part is this / do I have another one of these / do I already have a hammer", "camera claude"),
        _f("Insurance list", "A PDF with pictures of what you own and what it cost.", "make my insurance list"),
    ],
    "Letters, papers and learning": [
        _f("Papers", "Keeps receipts and warranties, and says when they end.", "remember this receipt / is my headset still under warranty", "camera claude"),
        _f("Explain a letter", "Says who writes, what they want and until when, and reminds you.", "explain this letter / what letters are still open", "camera claude"),
        _f("Is this a scam", "Checks the mail, message or shop in front of you.", "is this a scam", "claude"),
        _f("Read or watch it for me", "Sums up a page, a PDF or a video, and finds the place in it.", "sum up this page / what does this video say", "claude windows"),
        _f("Quiz me", "Makes question cards and asks you again before you forget.", "make a quiz about Greek history / quiz me", "claude"),
        _f("Fill in forms", "Puts your name and address into a form. It never sends it.", "fill in this form", "windows owner"),
        _f("Read it to me", "Reads out what is on the screen or in front of the camera.", "read this", "camera claude"),
    ],
    "Games": [
        _f("Gaming mode", "Uses less of the computer and doesn't talk over your game.", "gaming mode on / gaming mode off", "", ("gaming by itself", True, "")),
        _f("Clip that", "Saves the last seconds of your game as a video.", "clip that / what clips do I have / start recording my games", "windows", ("recording", False, "start recording my games")),
        _f("A hint", "Gives you a small nudge first, the solution only if you ask.", "give me a hint / another hint / what's the solution", "claude"),
        _f("Two more games", "Counts along, and tells you when it was the last one.", "two more games / how many games left"),
        _f("Game night", "Finds an evening when you're both free, and starts the game.", "plan a game night with Fame / when is the game night", "friend"),
        _f("Trailer", "Cuts the best moments of your clips into one video, on the beat of your music.", "make a 30 second trailer from my best clips / make a trailer / stop the trailer", "windows"),
        _f("Coach", "Names up to three mistakes in your last clip, and what to do instead.", "what did I do wrong / coach me / look at my last match / what do I keep doing wrong", "windows claude"),
        _f("Where was I", "Tells you where you were in a game, from your notes and its last pictures.", "where was I in Elden Ring / what was I doing in this game / note for this game: the key is in the tower / remember where I was in my games", "windows",
           ("where was i", False, "remember where I was in my games")),
        _f("Save keeper", "Keeps copies of the saves of your games, and brings one back.", "back up my saves / bring back my save from yesterday / always back up my saves / what saves do you have"),
    ],
    "Making games": [
        _f("Unity partner", "Explains what is wrong with a build, and opens the line.", "what's wrong with the build / open the error / ask claude about this error"),
        _f("Bugs", "Writes a bug down with a picture and the last seconds.", "log that bug: the door doesn't open / what bugs are open / the door bug is fixed"),
        _f("Play tests", "Records somebody playing your game, and what they had trouble with.", "start a play test / how did the play test go", "windows"),
        _f("Build at night", "Builds your Unity project while nobody is there.", "build my game tonight / did the build work", "windows"),
        _f("What did I break", "Sets what changed since your game last worked against the errors, and against what makes it slow.", "what did I break / what made my game slower / when did my game break / my game works now"),
        _f("Missing pieces", "Finds missing scripts, materials, sounds and colliders in your scenes.", "what's missing in my scene / check my project"),
        _f("Translate my game", "Translates the texts of your game and marks the ones that may not fit.", "translate my game into Greek / which texts don't fit", "claude owner"),
        _f("Balance tester", "Plays your level many times at night and counts how it goes. Your game says how to play it.", "test my level tonight / how did the balance test go", "windows owner"),
        _f("Devlog", "Writes about your week from your commits, notes and clips.", "write a devlog about this week", "claude"),
        _f("Notes for a project", "Keeps an idea with the project that's open.", "note: the menu needs a sound / what are my notes"),
    ],
    "Health": [
        _f("Medicine", "Reminds you, asks again, then sends it to your phone.", "I take vitamin D every morning at 9 / I took it / did I take my vitamins today"),
        _f("When you fall asleep", "Asks if you're awake, then turns off the music, the TV and the lights.", "turn everything off when I fall asleep", "camera", ("notice sleep", False, "turn everything off when I fall asleep")),
        _f("Sleep log", "Writes down when you went to bed and got up, and what went with short nights.", "how did I sleep / how much did I sleep this week / good night / I'm up",
           "", ("sleep log", False, "start the sleep log")),
        _f("Posture and breaks", "Tells you when you slump or sat too long.", "watch my posture / stop watching my posture", "camera", ("posture", False, "watch my posture")),
        _f("Workouts", "Counts squats, push-ups and more, and knows your best.", "count my squats / next set / how are my squats going", "camera"),
    ],
    "Money and orders": [
        _f("What you pay for", "Finds subscriptions in your papers and in a file from your bank.", "what am I paying for"),
        _f("Price watch", "Tells you when something gets cheap enough.", "tell me when the PS5 drops below 400 euros / what prices are you watching", better="Finding a shop by itself needs a Claude key."),
        _f("Parcels", "Follows ACS, ELTA, Box Now, Speedex and others.", "track 1234567890 with ACS / where is my parcel"),
    ],
    "Your phone": [
        _f("Call my phone", "Your phone rings, and you talk with this room.", "call my phone", "phone"),
        _f("Cheddar calls you", "At a time, or when something happens, and says what you want to hear. You can talk to it on the phone.",
           "call me at 7 and say get up / call me in 10 minutes / call me when somebody I don't know comes in", "phone"),
        _f("The app", "Talk, photos, places, calls and guard mode on one screen, laid out for a phone. On Android and the iPhone, or in the browser.", "", "phone"),
        _f("Photos", "Take one or pick one, then press What's that, Remember this or Learn this. On Android and the iPhone also from the Share menu.", "show me the photo of the bike lock / what photos did I take", "phone"),
        _f("Widgets", "On your home screen: talk, what's that, guard mode, and on Android everything at a glance, the shopping list and your own buttons.", "", "phone"),
        _f("Your trips", "With GPS it times how long you take to a place and learns it. Your phone tells only your own Cheddar where it is.",
           "I'm going to Daphne's / how long does it take to get to Daphne's / where am I / this is work", "phone"),
        _f("Places from a map", "Paste a link from Google Maps and give it a name, so I know a place before you've been there.", "the studio is at https://maps.app.goo.gl/abc", "phone"),
        _f("Time to leave", "Tells you when to leave, from how long it really takes you.", "remind me to leave so I'm at Daphne's at 8 / remind me to leave for work at the usual time / when do I have to leave for work", "phone"),
        _f("Leave for your calendar", "If an entry has the name of a place I know, I tell you when to leave.", "", "phone"),
        _f("Reminders at a place", "When you get there, when you leave, or every time.", "when I'm at the supermarket, remind me of milk / whenever I leave work, remind me to clock out / what reminders do I have for places", "phone"),
        _f("Arrived safely", "Your friend's Cheddar says it when you get there.", "tell Fame when I'm home / let Fame know when I get to Daphne's", "phone friend"),
        _f("Almost home", "Lights, music or the computer are ready when you arrive.", "when I'm almost home, turn on the lights", "phone"),
        _f("Where did I park", "Your phone notices when it leaves the car's Bluetooth.", "where did I park / I parked here", "phone"),
        _f("Where did I leave it", "Where I last saw it, your last photo of it, and where you were since.", "where did I leave my jacket", "phone"),
        _f("SOS", "Hold the button in the app for three seconds: your friend's Cheddar rings and shows where you are. It doesn't replace 112.", "send an SOS", "phone friend"),
        _f("Phone as remote", "A mouse, a keyboard and music keys for the computer, and the arrows for the LG TV.", "", "phone"),
        _f("Send to my computer", "Files, links and text from your phone. Files go to Downloads, Cheddar.", "", "phone"),
        _f("Notes without internet", "Type it anyway. The list and reminders are done once you're online, and the rest is kept as a note.", "", "phone"),
        _f("Security with GPS", "Guard mode when every phone has left, a call about strangers while you're away, unlocking only near home, and a face that only counts if its phone is home. Each starts off.", "", "phone"),
        _f("Call from your phone", "Your phone can call home, a friend, or Cheddar itself. The buttons are on the page called Phone.", "", "phone"),
        _f("Friends on your phone", "When a friend calls your home, your phone rings too.", "", "phone friend"),
        _f("Find my phone", "Lets it ring loudly.", "ring my phone / find my phone", "phone"),
    ],
    "You and a friend": [
        _f("Calls", "Voice and video between your two Cheddars.", "call Fame / video call Fame / answer / decline / hang up", "friend"),
        _f("Spoken messages", "Says it out loud over there.", "tell Fame dinner is ready", "friend"),
        _f("At your friend's", "Who is home, and where a thing is, if they allow it.", "is Fame home / is my drill at Fame's", "friend"),
        _f("Watch together", "The same film at the same second in both homes.", "watch Dune with Fame", "friend windows"),
        _f("Show your screen", "Shows a friend one window or screen. They can point, not click.", "show Fame my screen / show Fame this window / stop showing", "friend windows"),
        _f("Listen together", "The same song at the same moment in both homes, with one queue.",
           "listen together with Fame / play some jazz for us both / add Hotel California to our queue / what's next in our queue / skip this one / stop listening together",
           "friend spotify"),
        _f("Draw on one picture", "During a video call, both of you draw on what the camera sees. The button is on the Home page.", "", "friend camera"),
        _f("Share what it learned", "Your Cheddars learn from each other what things look like. The switch is in Settings, under Friends.", "", "friend"),
        _f("Know the same faces", "What each Cheddar learned about a face counts on all of them. Off until both switch it on in Settings, under Friends. You can leave people out.",
           "don't share Maria's face / share Maria's face", "friend"),
        _f("Safe copy", "A locked copy of its memory at a friend's or on your other computer.", "is my safe copy up to date / make a safe copy", "friend"),
    ],
    "Several Cheddars": [
        _f("Only the nearest answers", "If two of them hear you, one answers.", "only one of you should answer / both of you can answer", "friend"),
        _f("Continue over there", "Sends the page, the tabs or a file to another computer.", "continue on my other PC / send the newest download to Fame's PC / send this page to Fame's PC", "friend"),
        _f("Follow me", "Music and calls move along when you change the room.", "follow me / stop following me", "camera owner", ("follow me", False, "follow me")),
    ],
    "Languages and notes": [
        _f("Interpret", "Greek and English between two people in the room.", "interpret for us / stop interpreting", "claude"),
        _f("Translate a call", "Subtitles while you talk.", "translate the call", "claude friend"),
        _f("Notes of a talk", "What was agreed, and who promised what.", "take notes of this call / take notes / what did I promise Fame", "claude"),
        _f("Greek", "Understands and speaks Greek.", "speak greek / speak english"),
    ],
    "Cheddar itself": [
        _f("Any question", "What it doesn't know itself, it asks Claude.", "", "claude"),
        _f("Talk without its name", "After an answer you can go on for 15 seconds without hey Cheddar. It only listens to the voice that began, and that's all ends it.", "conversation mode off / conversation mode on"),
        _f("Sees your window", "If you ask about something on your computer, Claude can look at the window in front. It asks you first, once.", "you can look at my screen / don't look at my screen", "claude windows"),
        _f("Offline brain", "Answers simple questions on your own computer when there is no internet.", "install the offline brain / which brain are you using / what's 17 percent of 240"),
        _f("How it talks", "Another voice, another manner.", "be more cheeky / use another voice"),
        _f("Hand signs", "A palm pauses, a thumb up means yes.", "", "camera", ("gestures", True, "Switch it on on the Settings page")),
        _f("On your phone", "The page, alerts, and your phone as a camera or microphone. Settings shows you how.", ""),
        _f("Ghost mode", "Stops looking and writing until you say so.", "ghost mode on / ghost mode off"),
        _f("Forget", "One thing, one person, or everything.", "forget passport / forget everything"),
        _f("Updates", "Comes by itself, or when you ask.", "are you up to date / update yourself"),
        _f("How it is doing", "What works, what doesn't, and what Claude cost.", "status / how much have you cost this month"),
        _f("This list", "What it can do, and what still needs something.", "which features are currently available / which features need something / save the features as a file / help / quit"),
    ],
}
FEATURES = [f for rows in TOPICS.values() for f in rows]


def listing():
    """All of it as text, for a file and for people without the page."""
    out = []
    for topic, rows in TOPICS.items():
        out += ["", topic.upper()]
        for f in rows:
            out.append(f"* {f.name}: {f.does}")
            if any(f.say):
                out.append("  Say: " + " / ".join(f.say))
            if f.needs:
                out.append("  Needs " + _all([NEEDS[n] for n in f.needs]) + ".")
            if f.switch and not f.switch[1]:
                out.append(f"  Off at first. {_how(f.switch[2])}")
    return "\n".join(out).strip()


def _how(words):
    return f"{words}." if words[0].isupper() else f"To switch it on, say: {words}."


def _all(parts):
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]


def page():
    """docs/features.md"""
    out = ["# Everything Cheddar can do", "", f"{len(FEATURES)} features. Ask \"which features are currently available\" and Cheddar shows this list, with what works on your computer right now.", "",
           "This page is made by `python -m cheddar.abilities`, so change `cheddar/abilities.py` and not this file."]
    for topic, rows in TOPICS.items():
        out += ["", f"## {topic}", "", "| Feature | What it does | Say | Needs |", "|---|---|---|---|"]
        for f in rows:
            needs = [NEEDS[n] for n in f.needs] + (["off at first"] if f.switch and not f.switch[1] else [])
            needs = ", ".join(needs)
            out.append(f"| **{f.name}** | {f.does}{' ' + f.better if f.better else ''} | {', '.join(f'“{s}”' for s in f.say if s)} | {needs[:1].upper() + needs[1:]} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(page(), end="")


# Where a feature has its place on a page. The others are only said, so the list has a button that fills in an example.
AT = {
    "Where is it": "memory#things", "Drawers and boxes": "memory#drawers", "Teach it a thing": "memory#taught", "Name it later": "memory#later", "Ask Claude when unsure": "settings#asking", "Put it right": "memory#unsure",
    "Rewind": "rewind", "What happened here": "rewind", "Know a face": "settings#faces", "Bypass": "settings#faces", "About you": "memory#you", "Lending": "records#lending",
    "Spotify": "control#connections", "LG TV": "control#connections", "Lights": "control#connections", "Unlock": "tools#unlocking", "Type in any app": "settings#typing", "Dictation": "settings#typing",
    "Undo for your files": "tools#file-history", "Sort your photos": "tools#photo-sort", "Show it once": "tools#showing", "Point at it": "tools#pointing", "Set up my desk": "tools#desks", "Find a file": "tools#finding",
    "Find a game asset": "tools#finding", "What you copied": "tools#copied", "Screen memory": "settings#keeping", "Meeting mode": "tools#meeting", "Before you send": "tools#proofread", "Inbox in a minute": "tools#inbox",
    "Leaked passwords": "tools#password", "Your honest week": "records#week", "What to take along": "tools#going", "Calendar": "settings#calendar",
    "Ask my life": "tools#my-life", "Decide with me": "tools#decide", "Travel desk": "tools#trips", "Your own rules": "control#rules", "Coming and going": "control#rules", "Our board": "tools#our-board",
    "Watch this for me": "tools#watches", "Step by step": "tools#guide", "What can I cook": "tools#cooking", "Cook with me": "tools#cooking", "Eat this first": "tools#fresh", "Whose turn is it": "tools#chores",
    "Spare parts": "tools#spares", "Packing": "tools#packing", "Laundry": "tools#laundry", "Something's open": "tools#openings", "How tidy is it": "tools#tidy", "Will it fit": "tools#fit", "Furniture in your room": "tools#furnish",
    "While you are away": "tools#pretend", "Insurance list": "tools#insurance", "Papers": "records#papers", "Explain a letter": "tools#letters", "Is this a scam": "tools#scam", "Read or watch it for me": "tools#gist",
    "Quiz me": "tools#quiz", "Fill in forms": "tools#forms", "Clip that": "tools#clips", "A hint": "tools#hints", "Two more games": "tools#more-games", "Game night": "tools#game-night", "Trailer": "tools#trailer",
    "Coach": "tools#coach", "Where was I": "tools#wherewas", "Save keeper": "tools#saves", "Bugs": "tools#bugs", "Play tests": "tools#playtests", "Build at night": "tools#night-build", "What did I break": "tools#broke",
    "Missing pieces": "tools#missing", "Translate my game": "tools#translate", "Balance tester": "tools#balance", "Devlog": "tools#devlogs", "Notes for a project": "records#notes", "Medicine": "tools#medicine",
    "When you fall asleep": "tools#asleep", "Sleep log": "tools#sleeplog", "Workouts": "records#exercise", "What you pay for": "tools#paying", "Price watch": "tools#prices", "Parcels": "tools#parcels", "Call my phone": "tools#myphone",
    "Cheddar calls you": "tools#myphone", "The app": "pocket", "Photos": "pocket#photos", "Widgets": "pocket#more", "Your trips": "pocket#places", "Places from a map": "tools#pocket", "Reminders at a place": "pocket#places",
    "Where did I park": "pocket#places", "Phone as remote": "pocket#remote", "Security with GPS": "pocket#places", "Find my phone": "tools#myphone", "Calls": "phone", "Watch together": "tools#film", "Show your screen": "tools#show-screen",
    "Listen together": "tools#our-music", "Draw on one picture": "tools#screen", "Share what it learned": "settings#friends", "Know the same faces": "settings#friends", "Safe copy": "tools#safe-copy",
    "Only the nearest answers": "tools#one-answers", "Continue over there": "tools#hand-over", "Follow me": "tools#follow-me", "Interpret": "tools#interpreter", "Notes of a talk": "tools#call-notes",
    "Offline brain": "tools#offline", "How it talks": "settings#manner", "On your phone": "settings#phones", "Updates": "settings#update", "How it is doing": "settings#computer", "Talk without its name": "settings#hearing",
}
