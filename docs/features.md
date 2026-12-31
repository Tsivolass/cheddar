# Everything Cheddar can do

166 features. Ask "which features are currently available" and Cheddar shows this list, with what works on your computer right now.

This page is made by `python -m cheddar.abilities`, so change `cheddar/abilities.py` and not this file.

## Finding things

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Where is it** | Remembers where your things were seen last, and looks for them right now. | “where are my keys”, “find my keys”, “show me my keys” | A camera |
| **What you tell it** | Remembers where you say something is, also without a camera. | “my passport is in the safe”, “where is my passport” |  |
| **Drawers and boxes** | Keeps a list of what is in each drawer. | “in the bed drawer I have three HDMI cables and a USB stick”, “where can I find an HDMI cable”, “what's in the bed drawer”, “list my stashes”, “I took two HDMI cables”, “I moved my passport to the desk drawer” |  |
| **Scan a drawer** | Writes down what is in a drawer from a few pictures. | “scan my desk drawer” | A camera, a Claude key |
| **Best guess** | Says where something usually turns up when it can't see it. | “where could my keys be” | A camera |
| **Lost something** | Looks through every camera, then gives you the places to try, the likeliest first, and watches for it. With a camera it looks itself. | “help me find my keys”, “i lost my keys”, “search everywhere for my keys”, “not there”, “found them in the car”, “ask claude to look” |  |
| **What happened here** | Tells you what is in the room, what moved and what changed. | “what's in the room”, “what happened”, “what changed since this morning” | A camera |
| **Rewind** | Shows you the moment something left its place, from the last 24 hours. | “show me when my wallet left the desk”, “go back to 5 pm” | A camera, off at first |
| **Forgotten things** | Shows what you haven't used for a long time. | “when did I last use my camera”, “what's gathering dust” | A camera |
| **Reminders about a thing** | Tells you when you leave something behind. | “remind me about my wallet”, “stop reminding me about my wallet” | A camera |
| **Before you leave** | Learns what you always take, and tells you what is still here. | “I always take my keys and my wallet”, “do I have everything” | A camera |

## Learning what things are

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Teach it a thing** | Hold something up and name it, or draw a box on the page. | “this is my blue mug”, “teach blue mug”, “what have I taught you”, “unlearn blue mug” | A camera |
| **What is this** | Says what you hold up, or reads what is on it. Claude makes it know far more things. | “what's this”, “what does this say” | A camera |
| **Put it right** | Corrects names, and joins things that are one and the same. | “that's not a bottle, it's a lighter”, “that's not a necklace”, “I only have one necklace”, “rename blue mug to Tsiv's mug” | A camera |
| **Sorts of things** | Keeps similar things together. | “Tsiv's mod is a vape”, “where are my vapes”, “what vapes do I have” |  |
| **Name it later** | Takes pictures now, and you name the thing later on the Memory page. | “remember this item” | A camera |
| **Ask Claude when unsure** | Sends only the cut-out of a thing it isn't sure about, with faces hidden. You set how often on the Settings page. |  | A camera, a Claude key |

## People

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Know a face** | Recognises people who asked for it. Faces stay on this computer. | “remember my face”, “forget my face”, “whose faces do you know” | A camera |
| **Who was here** | Says who is here and who was. | “is anyone here”, “who was here today”, “is Maria here” | A camera |
| **Guard mode** | Tells you when somebody it doesn't know comes in. | “guard mode on”, “guard mode off” | A camera |
| **Know a voice** | Knows who is talking, so strangers can't change or delete anything. | “this is Maria, she's trusted”, “who do you trust” |  |
| **Bypass** | Somebody you trust as much as yourself counts as the owner too, by face. For good, or for a while. | “Maria is bypass”, “Maria is bypass for 3 hours”, “Maria is not bypass any more”, “who is bypass” | Your face |
| **About you** | Remembers what you tell it about yourself and others. | “I'm allergic to nuts”, “Fame's birthday is 3 May”, “what do you know about me”, “forget that I'm allergic to nuts” |  |
| **Lending** | Knows what you lent and borrowed, and reminds you when you visit that person. | “I lent Fame my drill”, “what have I lent” |  |

## Music, TV and lights

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **YouTube** | Finds and plays a video on this computer or the TV. | “open youtube and play some vsauce” |  |
| **Spotify** | Plays songs, artists and your playlists. | “play my chill playlist on spotify”, “what song is this” | Spotify |
| **Play and pause** | Works with whatever is playing. | “pause”, “next song”, “turn it up”, “set the volume to 30” |  |
| **LG TV** | Turns it on and off, opens apps and changes the input. | “boot up my TV and play some vsauce”, “open netflix on the TV”, “switch the TV to HDMI 2”, “turn off the TV” | Your LG TV |
| **Lights** | Philips Hue, WiZ and Home Assistant. | “turn off the lights”, “make the lights blue”, “dim the bedroom lights to 20%” | Your lights |

## Your computer

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Programs and websites** | Opens, closes and switches to them. | “open unity”, “close discord”, “switch to chrome”, “open github.com” |  |
| **Turn off and lock** | This computer, and your other ones too. Asks before it turns anything off. | “turn off the main pc”, “turn on the laptop”, “lock my computer”, “take a screenshot” |  |
| **Unlock** | Opens the lock screen from your phone, once you have typed your password into its own window on that computer. | “unlock my computer” | Windows |
| **Type in any app** | Writes messages in Discord, Viber, Claude and other programs, and sends them when you say so. | “message Fame on Discord: dinner is ready”, “message Mike on Discord and say hop on”, “ask my Claude how magnets work”, “type hello”, “send it” |  |
| **Dictation** | Hold a key and talk, and it types what you say into any program. You choose the key on the Settings page. | “dictation on”, “dictation off” |  |
| **Tidy a folder** | Shows you a plan first, and can put everything back. | “clean up my downloads folder”, “put everything back” |  |
| **Undo for your files** | Keeps earlier versions of your files, so a change or a delete can be taken back. | “bring back essay.docx as it was this morning”, “undo my changes to notes.txt”, “what did I change today”, “keep old versions of my files” | Off at first |
| **Sort your photos** | Finds copies, look-alikes, blurry and dark pictures, and removes only what you tick. | “sort my photos”, “find duplicate photos”, “find blurry photos in my pictures” |  |
| **Show it once** | Do something on the screen once, and it can repeat it. | “watch me do this”, “that's it”, “export the video”, “what have you learned” | Windows, your face |
| **Point at it** | Draws a ring around what you have to click. | “where is the export button”, “show me how to rename this layer” | Windows, a Claude key |
| **Set up my desk** | Opens the programs of a task and puts their windows where they were. | “remember this desk as streaming setup”, “what setups do I have” | Windows |
| **Tell me when it's done** | Watches a download, render or build, and tells you. | “tell me when the render is done” |  |
| **Find a file** | Finds files by what is in them, and photos by what they show. | “find the PDF about my rent” | Off at first |
| **Find a game asset** | Finds textures, sounds and models on your disk by a description. | “find a stone texture” | Off at first |
| **What you copied** | Brings back links and text you copied in the last three days. | “paste the link I copied this morning” | Windows, off at first |
| **Screen memory** | Remembers which pages and programs were open, so you find them again. | “what was that site I had open yesterday” | Windows, off at first |
| **Meeting mode** | Pauses music, keeps quiet, puts your private windows away and opens your notes. | “meeting mode”, “I have a meeting”, “meeting is over”, “hide Discord in meetings” |  |
| **Before you send** | Looks over what you wrote for a missing attachment, gaps, a wrong date and secrets. Claude also looks at tone and mistakes. | “check this before I send it”, “is this okay to send”, “fix it” | Windows |
| **Inbox in a minute** | Says who needs something from you, and drafts an answer. It never marks or sends anything. Connect your mail on the Tools page. Claude makes it much better. | “what needs me in my inbox”, “read my important mails”, “draft an answer to Maria” |  |
| **Leaked passwords** | Looks up whether a password has turned up in a leak, without sending the password. | “has my password leaked” |  |
| **Your honest week** | Says how much time went into what. | “how was my week” | Off at first |

## Your day

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Timers and alarms** | As many as you like, with names. | “set a timer for 10 minutes”, “wake me up at 7” |  |
| **What to take along** | You say that you're going, and I tell you what to take. Anywhere, without GPS or a camera. | “when I'm going to the studio, remind me to take my earphones”, “remind me to take my cable as well”, “what do I have to take to the studio”, “delete the last reminder” |  |
| **Reminders** | At a time, or later. | “remind me to call Fame at 6”, “turn off the TV in 30 minutes” |  |
| **Calendar** | Reads your Google, iCloud or Outlook calendar and keeps its own entries. Paste the address of your calendar in Settings to have it read out. | “what do I have tomorrow”, “add dentist to my calendar friday at 5”, “what's next” |  |
| **Ask my life** | Answers about your own life from everything it keeps, and says where from. Claude reads the closest lines when the answer isn't plain. | “when did I last see the dentist”, “how much did I pay for the internet in March”, “how often did I go to the gym this month”, “when did I buy my headphones”, “what did I do last Tuesday” |  |
| **Decide with me** | Asks up to three short questions, says what it would do and why, and can ask later how it went. With Claude the questions fit what you are deciding. | “help me decide”, “should I buy the desk or the chair”, “decide with me: move or stay”, “what did I decide” |  |
| **Travel desk** | Keeps tickets and bookings by day, says when to leave and what is missing. With Claude it reads a ticket from a photo, a PDF or a pasted mail. | “I'm leaving for Athens on Friday”, “my trip to Thessaloniki”, “what time is my train”, “what's the address of the hotel”, “when do I have to leave”, “is everything ready for my trip”, “it takes 40 minutes to the airport” |  |
| **Weather** | Now, today and the next days. | “will it rain today”, “what's the weather tomorrow” | Your town |
| **Morning briefing** | Weather, calendar, birthdays, letters and what waits for you. | “give me the briefing” |  |
| **Coming and going** | Turns things off when you leave, and on when you're back. | “I'm leaving”, “I'm home”, “good night” |  |
| **Your own rules** | Does something by itself when something happens. | “when I sit at my desk after 6, open Unity”, “when I say movie time, turn off the lights”, “what are my rules” |  |
| **Habits** | Asks once whether it should do by itself what you ask for every day. | “what are my habits” |  |
| **Our board** | Dates, shopping and notes that you and a friend both see. | “put the cinema on Friday on our board”, “what's on our board” | Another Cheddar that is linked with this one |

## At home

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Watch this for me** | Keeps an eye on one thing and tells you when something happens. Some things need a Claude key. | “tell me when the water boils”, “watch this and tell me if it moves”, “what are you watching”, “stop watching” | A camera |
| **Step by step** | Takes you through a repair or a build, one step at a time. | “guide me through changing a bike tyre”, “next”, “repeat”, “what do I need”, “stop the guide” | A Claude key |
| **Shopping list** | Everybody in the room can add to it. It's on your phone too. | “add milk to the shopping list”, “what's on the shopping list” |  |
| **Fridge** | Remembers what is in the fridge from one photo. | “look in the fridge”, “what's in the fridge” | A camera, a Claude key |
| **What can I cook** | Suggests something from what you have, and knows what you can't eat. | “what can I cook” | A Claude key |
| **Eat this first** | Knows what goes off when, and says so before dinner. | “what should I eat first”, “the milk goes off on friday” |  |
| **Cook with me** | Reads a recipe one step at a time, offers the timers, changes the amounts, and says so if the stove may be forgotten. With a Claude key it writes and reads recipes, and with a kitchen camera it watches the pan. | “let's cook the lentil soup”, “cook with me”, “next step”, “repeat that”, “how much flour”, “what's left”, “set the timer”, “for six people”, “watch the pan”, “stop cooking” |  |
| **Whose turn is it** | Keeps count of the chores, fairly, and says who is next. | “whose turn is it to do the dishes”, “I did the dishes”, “who does the most”, “dishes are for Tsiv and Maria”, “skip me today” |  |
| **Spare parts** | Knows which bulb, filter or battery things take, when you changed it, and where a spare is. | “the bathroom lamp takes a GU10 bulb”, “which bulb does the bathroom lamp take”, “I changed the vacuum filter today”, “do we have a spare”, “put it on the shopping list” |  |
| **Packing** | You say what goes along. It ticks things off when you say so, or when it sees them go into the bag. With a camera it also notices by itself. | “put my charger on the packing list”, “what's left to pack”, “I packed the charger” |  |
| **Laundry** | Tells you when the machine is done, and again if you forgot it. | “I put a wash on” |  |
| **Something's open** | Notices when a window or a door is still open. | “is the window open”, “what's open” | A camera |
| **How tidy is it** | Compares the room with how you want it, and says what to put away. | “how tidy is my room” | A camera |
| **Will it fit** | Measures things and gaps. | “the desk is 120 by 60 cm”, “will the desk fit next to the fridge”, “how big is this” |  |
| **Furniture in your room** | Shows a sofa or a table at its real size in a photo of your room. Add the photos on the Tools page. | “show this sofa in my room”, “will this table look good there” |  |
| **While you are away** | Puts lights on and off as if somebody was home, after everybody has left. | “pretend i'm home while i'm away”, “i'm away until sunday make it look like somebody is home”, “stop pretending”, “learn my lights” | Your lights |
| **What part is this** | Names screws, cables and batteries, and says where to buy them. | “what part is this”, “do I have another one of these”, “do I already have a hammer” | A camera, a Claude key |
| **Insurance list** | A PDF with pictures of what you own and what it cost. | “make my insurance list” |  |

## Letters, papers and learning

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Papers** | Keeps receipts and warranties, and says when they end. | “remember this receipt”, “is my headset still under warranty” | A camera, a Claude key |
| **Explain a letter** | Says who writes, what they want and until when, and reminds you. | “explain this letter”, “what letters are still open” | A camera, a Claude key |
| **Is this a scam** | Checks the mail, message or shop in front of you. | “is this a scam” | A Claude key |
| **Read or watch it for me** | Sums up a page, a PDF or a video, and finds the place in it. | “sum up this page”, “what does this video say” | A Claude key, Windows |
| **Quiz me** | Makes question cards and asks you again before you forget. | “make a quiz about Greek history”, “quiz me” | A Claude key |
| **Fill in forms** | Puts your name and address into a form. It never sends it. | “fill in this form” | Windows, your face |
| **Read it to me** | Reads out what is on the screen or in front of the camera. | “read this” | A camera, a Claude key |

## Games

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Gaming mode** | Uses less of the computer and doesn't talk over your game. | “gaming mode on”, “gaming mode off” |  |
| **Clip that** | Saves the last seconds of your game as a video. | “clip that”, “what clips do I have”, “start recording my games” | Windows, off at first |
| **A hint** | Gives you a small nudge first, the solution only if you ask. | “give me a hint”, “another hint”, “what's the solution” | A Claude key |
| **Two more games** | Counts along, and tells you when it was the last one. | “two more games”, “how many games left” |  |
| **Game night** | Finds an evening when you're both free, and starts the game. | “plan a game night with Fame”, “when is the game night” | Another Cheddar that is linked with this one |
| **Trailer** | Cuts the best moments of your clips into one video, on the beat of your music. | “make a 30 second trailer from my best clips”, “make a trailer”, “stop the trailer” | Windows |
| **Coach** | Names up to three mistakes in your last clip, and what to do instead. | “what did I do wrong”, “coach me”, “look at my last match”, “what do I keep doing wrong” | Windows, a Claude key |
| **Where was I** | Tells you where you were in a game, from your notes and its last pictures. | “where was I in Elden Ring”, “what was I doing in this game”, “note for this game: the key is in the tower”, “remember where I was in my games” | Windows, off at first |
| **Save keeper** | Keeps copies of the saves of your games, and brings one back. | “back up my saves”, “bring back my save from yesterday”, “always back up my saves”, “what saves do you have” |  |

## Making games

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Unity partner** | Explains what is wrong with a build, and opens the line. | “what's wrong with the build”, “open the error”, “ask claude about this error” |  |
| **Bugs** | Writes a bug down with a picture and the last seconds. | “log that bug: the door doesn't open”, “what bugs are open”, “the door bug is fixed” |  |
| **Play tests** | Records somebody playing your game, and what they had trouble with. | “start a play test”, “how did the play test go” | Windows |
| **Build at night** | Builds your Unity project while nobody is there. | “build my game tonight”, “did the build work” | Windows |
| **What did I break** | Sets what changed since your game last worked against the errors, and against what makes it slow. | “what did I break”, “what made my game slower”, “when did my game break”, “my game works now” |  |
| **Missing pieces** | Finds missing scripts, materials, sounds and colliders in your scenes. | “what's missing in my scene”, “check my project” |  |
| **Translate my game** | Translates the texts of your game and marks the ones that may not fit. | “translate my game into Greek”, “which texts don't fit” | A Claude key, your face |
| **Balance tester** | Plays your level many times at night and counts how it goes. Your game says how to play it. | “test my level tonight”, “how did the balance test go” | Windows, your face |
| **Devlog** | Writes about your week from your commits, notes and clips. | “write a devlog about this week” | A Claude key |
| **Notes for a project** | Keeps an idea with the project that's open. | “note: the menu needs a sound”, “what are my notes” |  |

## Health

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Medicine** | Reminds you, asks again, then sends it to your phone. | “I take vitamin D every morning at 9”, “I took it”, “did I take my vitamins today” |  |
| **When you fall asleep** | Asks if you're awake, then turns off the music, the TV and the lights. | “turn everything off when I fall asleep” | A camera, off at first |
| **Sleep log** | Writes down when you went to bed and got up, and what went with short nights. | “how did I sleep”, “how much did I sleep this week”, “good night”, “I'm up” | Off at first |
| **Posture and breaks** | Tells you when you slump or sat too long. | “watch my posture”, “stop watching my posture” | A camera, off at first |
| **Workouts** | Counts squats, push-ups and more, and knows your best. | “count my squats”, “next set”, “how are my squats going” | A camera |

## Money and orders

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **What you pay for** | Finds subscriptions in your papers and in a file from your bank. | “what am I paying for” |  |
| **Price watch** | Tells you when something gets cheap enough. Finding a shop by itself needs a Claude key. | “tell me when the PS5 drops below 400 euros”, “what prices are you watching” |  |
| **Parcels** | Follows ACS, ELTA, Box Now, Speedex and others. | “track 1234567890 with ACS”, “where is my parcel” |  |

## Your phone

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Call my phone** | Your phone rings, and you talk with this room. | “call my phone” | Your phone, connected |
| **Cheddar calls you** | At a time, or when something happens, and says what you want to hear. You can talk to it on the phone. | “call me at 7 and say get up”, “call me in 10 minutes”, “call me when somebody I don't know comes in” | Your phone, connected |
| **The app** | Talk, photos, places, calls and guard mode on one screen, laid out for a phone. On Android and the iPhone, or in the browser. |  | Your phone, connected |
| **Photos** | Take one or pick one, then press What's that, Remember this or Learn this. On Android and the iPhone also from the Share menu. | “show me the photo of the bike lock”, “what photos did I take” | Your phone, connected |
| **Widgets** | On your home screen: talk, what's that, guard mode, and on Android everything at a glance, the shopping list and your own buttons. |  | Your phone, connected |
| **Your trips** | With GPS it times how long you take to a place and learns it. Your phone tells only your own Cheddar where it is. | “I'm going to Daphne's”, “how long does it take to get to Daphne's”, “where am I”, “this is work” | Your phone, connected |
| **Places from a map** | Paste a link from Google Maps and give it a name, so I know a place before you've been there. | “the studio is at https://maps.app.goo.gl/abc” | Your phone, connected |
| **Time to leave** | Tells you when to leave, from how long it really takes you. | “remind me to leave so I'm at Daphne's at 8”, “remind me to leave for work at the usual time”, “when do I have to leave for work” | Your phone, connected |
| **Leave for your calendar** | If an entry has the name of a place I know, I tell you when to leave. |  | Your phone, connected |
| **Reminders at a place** | When you get there, when you leave, or every time. | “when I'm at the supermarket, remind me of milk”, “whenever I leave work, remind me to clock out”, “what reminders do I have for places” | Your phone, connected |
| **Arrived safely** | Your friend's Cheddar says it when you get there. | “tell Fame when I'm home”, “let Fame know when I get to Daphne's” | Your phone, connected, another Cheddar that is linked with this one |
| **Almost home** | Lights, music or the computer are ready when you arrive. | “when I'm almost home, turn on the lights” | Your phone, connected |
| **Where did I park** | Your phone notices when it leaves the car's Bluetooth. | “where did I park”, “I parked here” | Your phone, connected |
| **Where did I leave it** | Where I last saw it, your last photo of it, and where you were since. | “where did I leave my jacket” | Your phone, connected |
| **SOS** | Hold the button in the app for three seconds: your friend's Cheddar rings and shows where you are. It doesn't replace 112. | “send an SOS” | Your phone, connected, another Cheddar that is linked with this one |
| **Phone as remote** | A mouse, a keyboard and music keys for the computer, and the arrows for the LG TV. |  | Your phone, connected |
| **Send to my computer** | Files, links and text from your phone. Files go to Downloads, Cheddar. |  | Your phone, connected |
| **Notes without internet** | Type it anyway. The list and reminders are done once you're online, and the rest is kept as a note. |  | Your phone, connected |
| **Security with GPS** | Guard mode when every phone has left, a call about strangers while you're away, unlocking only near home, and a face that only counts if its phone is home. Each starts off. |  | Your phone, connected |
| **Call from your phone** | Your phone can call home, a friend, or Cheddar itself. The buttons are on the page called Phone. |  | Your phone, connected |
| **Friends on your phone** | When a friend calls your home, your phone rings too. |  | Your phone, connected, another Cheddar that is linked with this one |
| **Find my phone** | Lets it ring loudly. | “ring my phone”, “find my phone” | Your phone, connected |

## You and a friend

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Calls** | Voice and video between your two Cheddars. | “call Fame”, “video call Fame”, “answer”, “decline”, “hang up” | Another Cheddar that is linked with this one |
| **Spoken messages** | Says it out loud over there. | “tell Fame dinner is ready” | Another Cheddar that is linked with this one |
| **At your friend's** | Who is home, and where a thing is, if they allow it. | “is Fame home”, “is my drill at Fame's” | Another Cheddar that is linked with this one |
| **Watch together** | The same film at the same second in both homes. | “watch Dune with Fame” | Another Cheddar that is linked with this one, Windows |
| **Show your screen** | Shows a friend one window or screen. They can point, not click. | “show Fame my screen”, “show Fame this window”, “stop showing” | Another Cheddar that is linked with this one, Windows |
| **Listen together** | The same song at the same moment in both homes, with one queue. | “listen together with Fame”, “play some jazz for us both”, “add Hotel California to our queue”, “what's next in our queue”, “skip this one”, “stop listening together” | Another Cheddar that is linked with this one, Spotify |
| **Draw on one picture** | During a video call, both of you draw on what the camera sees. The button is on the Home page. |  | Another Cheddar that is linked with this one, a camera |
| **Share what it learned** | Your Cheddars learn from each other what things look like. The switch is in Settings, under Friends. |  | Another Cheddar that is linked with this one |
| **Know the same faces** | What each Cheddar learned about a face counts on all of them. Off until both switch it on in Settings, under Friends. You can leave people out. | “don't share Maria's face”, “share Maria's face” | Another Cheddar that is linked with this one |
| **Safe copy** | A locked copy of its memory at a friend's or on your other computer. | “is my safe copy up to date”, “make a safe copy” | Another Cheddar that is linked with this one |

## Several Cheddars

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Only the nearest answers** | If two of them hear you, one answers. | “only one of you should answer”, “both of you can answer” | Another Cheddar that is linked with this one |
| **Continue over there** | Sends the page, the tabs or a file to another computer. | “continue on my other PC”, “send the newest download to Fame's PC”, “send this page to Fame's PC” | Another Cheddar that is linked with this one |
| **Follow me** | Music and calls move along when you change the room. | “follow me”, “stop following me” | A camera, your face, off at first |

## Languages and notes

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Interpret** | Greek and English between two people in the room. | “interpret for us”, “stop interpreting” | A Claude key |
| **Translate a call** | Subtitles while you talk. | “translate the call” | A Claude key, another Cheddar that is linked with this one |
| **Notes of a talk** | What was agreed, and who promised what. | “take notes of this call”, “take notes”, “what did I promise Fame” | A Claude key |
| **Greek** | Understands and speaks Greek. | “speak greek”, “speak english” |  |

## Cheddar itself

| Feature | What it does | Say | Needs |
|---|---|---|---|
| **Any question** | What it doesn't know itself, it asks Claude. |  | A Claude key |
| **Talk without its name** | After an answer you can go on for 15 seconds without hey Cheddar. It only listens to the voice that began, and that's all ends it. | “conversation mode off”, “conversation mode on” |  |
| **Sees your window** | If you ask about something on your computer, Claude can look at the window in front. It asks you first, once. | “you can look at my screen”, “don't look at my screen” | A Claude key, Windows |
| **Offline brain** | Answers simple questions on your own computer when there is no internet. | “install the offline brain”, “which brain are you using”, “what's 17 percent of 240” |  |
| **How it talks** | Another voice, another manner. | “be more cheeky”, “use another voice” |  |
| **Hand signs** | A palm pauses, a thumb up means yes. |  | A camera |
| **On your phone** | The page, alerts, and your phone as a camera or microphone. Settings shows you how. |  |  |
| **Ghost mode** | Stops looking and writing until you say so. | “ghost mode on”, “ghost mode off” |  |
| **Forget** | One thing, one person, or everything. | “forget passport”, “forget everything” |  |
| **Updates** | Comes by itself, or when you ask. | “are you up to date”, “update yourself” |  |
| **How it is doing** | What works, what doesn't, and what Claude cost. | “status”, “how much have you cost this month” |  |
| **This list** | What it can do, and what still needs something. | “which features are currently available”, “which features need something”, “save the features as a file”, “help”, “quit” |  |
