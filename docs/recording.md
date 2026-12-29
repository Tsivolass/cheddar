# Clips, bugs, play tests and a devlog

Everything here is also on the Tools page, under Games and projects.

## Clip that

Cheddar can keep the last minute of your game in mind. When something good happens, you ask for it, and it becomes a video. If you don't ask, it's gone. This is off until you switch it on, and it works on Windows.

- "remember the last half minute of my games", "start recording my games": switches it on
- "clip that", "save the last 30 seconds", "clip the last minute"
- "play my last clip", "what clips do I have", "show me my clips", "open the clips folder"
- "send that clip to Fame": Fame has to allow files from you first, on the Tools page over there
- "delete the last clip"
- "stop recording my games": switches it off

The first time, Cheddar downloads ffmpeg, a free program that records (60 MB). It only runs while a game, Unity or a program made with Unity is in front, and it records the part of the screen where that is. What lies on top of it, such as a notification or an overlay, is in the picture too. If you go to another window, it stops at once. The last minute then stays for two more minutes, so you can still ask for it.

The minute is held in memory and never written to the disk. That takes up to 170 MB. Your graphics card does the work in a part that games don't use, so you shouldn't notice it. Without such a part, your processor does it, with a smaller picture.

The sound is what comes out of your speakers. **That can be your music, or the voices of friends on Discord**, so listen to a clip before you send it. Your microphone is never recorded. You can switch the sound off on the page.

Your videos are ordinary files in Videos, in a folder called Cheddar. "Forget everything" empties Cheddar's list, but leaves the videos there. Delete them on the page or in the folder.

Never recorded: anything in ghost mode, private windows, and the programs that you left out of the screen memory. If your screen is set to HDR, the colours can look too bright. Some games with strict copy protection give a black picture.

## Bugs

For your own game, while you test it in Unity or as a finished build.

- "log that bug: the door doesn't open", "log that bug", "that's a bug"
- "how many bugs are open", "what bugs are open", "read me the bugs"
- "the door bug is fixed", "bug 3 is fixed", "the door bug is back"

Cheddar keeps what you said, the last half minute as a video, a picture, and the errors and warnings that Unity wrote down in the last three minutes. If you only say "log that bug", it asks what happened. If you don't answer, the rest is kept anyway. If the recording is off, you get everything but the video.

"That's a bug" only counts while your game or Unity is open. On the page you can edit, filter and delete bugs, and copy them as text for GitHub or Trello.

## Play tests

See where somebody gets stuck in your game.

- "start a play test": on the computer where it's played, then start the game
- "ask Fame to play test Cheese Game": asks over there. You both need "do things together" switched on for each other
- "stop the play test": closing the game does the same
- "how did the play test go"

For an exact report, put a small script into your Unity project. You find it on the page, and there is nothing to set up. Then Cheddar knows the scenes, where somebody died, and where they stood still or went back and forth. Two lines of your own make it better: `CheddarPlaytest.Died();` and `CheddarPlaytest.Event("found the key");`.

Without the script there is only what can be seen from outside: how long somebody played, when nothing moved, and errors.

Before it starts, Cheddar asks whether it should also write down what's said. That happens on the computer where the game is played, and the sound isn't kept. It writes down everybody in the room, not only the player.

**Nothing is sent before the player says yes.** A report has the times, up to 8 small pictures of the game's window, and what was said if they agreed. The player sees all of it on their own page, can take lines out, and is asked once more. There is never a picture of the room.

With a Claude key you can have a report summed up in five lines. The pictures don't go to Claude.

## Devlog

- "write a devlog about this week", "make a devlog for Cheese Game", "write a devlog for Cheese Game about last month"

Cheddar collects what was done: the messages of your git commits, the bugs you fixed, your notes for that project, your hours if the honest week is on, and your clips. Claude writes a short draft from that, in English or Greek, and only says what is in there. Read it before you use it. Without a key you get the list.

It never posts anything. You edit and copy it on the page.
