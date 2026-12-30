# Trailer, coach, where was I, saves

Everything here is also on the Tools page, under Games and projects.

## A trailer from your clips

- "make a trailer", "make a 30 second trailer from my best clips": takes the clips in Videos/Cheddar, and any other video you add on the page
- "how is the trailer going", "stop the trailer"

Cheddar picks the moments that are loud and where much happens, never the same second twice. It uses as many of the strongest moments as fit the length. On the page you can untick a moment or move it, choose a title for the start and the end, and choose a music file. With music, the cuts fall on its beats, short ones where it is loud. The game's sound stays quiet under it. The result is 1920 by 1080, with 30 or 60 pictures a second, called for example "Trailer 30 Dec.mp4", next to your clips. It never writes over a file. It runs quietly in the background and waits while a game runs.

This needs what records your games (on Windows: "start recording my games" fetches it once).

## Coach

- "what did I do wrong", "coach me", "look at my last match"
- "what do I keep doing wrong": counts the kinds of mistakes in the earlier advice

This needs a Claude key. Say "clip that" right after the moment, then ask. Up to 12 small pictures from the clip go to Claude, with faces hidden, only when you ask. It answers with at most three mistakes, each with the time in the video, and the page has a button to watch from there. If the pictures don't show it, it says it can't tell. At most 10 a day. In a game against others it refuses while the game is in front, unless the end of the match is on the screen.

It only sees single pictures, so it can miss what happens between them.

## Where was I?

Off until you say "remember where I was in my games" (or switch it on on the page).

- "where was I in Elden Ring", "what was I doing in this game"
- "note for this game: the key is in the tower"
- "stop remembering where I was in my games"

While a game is in front, a picture of its window is kept every few minutes, faces hidden, and only the last three for each game. They stay on this computer. Asked where you were, Cheddar reads your notes first. With a Claude key it then sends those pictures to Claude and says in two sentences what you were doing. When you start a game again after two weeks, it offers this once.

Hiding faces needs the face finder. If it can't be used, no picture is kept.

## Saves

- "back up my saves", "back up my Elden Ring saves"
- "always back up my saves": from then on, after you play, once the folder has been still for a minute and only if something changed
- "stop backing up my saves"
- "bring back my save from yesterday", "restore my save": only the owner, never while the game runs, and it asks first
- "what saves do you have"

Cheddar looks for saves in the usual places, for the games that Steam has and those you played. If it looks in the wrong place, or not at all, choose the folder on the page. Copies are zip files in Documents/Cheddar/Saves, the last 10 and one for each of the last 4 weeks. Saves over 500 MB are only copied after you say yes. Before a save comes back, the one you have now is copied too.

**Steam Cloud** may put its own copy back over the one you brought back. If that happens, switch Steam Cloud off for that game and bring it back again.

"Forget everything" deletes the pictures, notes, advice and choices. The videos and the copies of your saves are your files, so they stay.
