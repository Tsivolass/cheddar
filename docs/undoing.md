# Getting files back, and sorting photos

Everything here is also on the Tools page, under This computer. None of it uses Claude, and no file or photo leaves the computer.

## Undo for your files

This is off until you switch it on. While it is on, Cheddar keeps earlier versions of the files in the folders you choose. To begin with those are Documents, Desktop and the Assets of your Unity projects.

- "keep old versions of my files", "turn file history on": switches it on
- "what did I change today", "which files did I edit yesterday", "show me my changes"
- "bring back essay.docx as it was this morning", "bring back notes.txt as it was at 3 pm", "restore notes.txt from yesterday"
- "undo my changes to notes.txt": back to how it was when the day began
- "bring back essay.docx", "undelete notes.txt": the version before, or the file you deleted
- "undo that": right after bringing something back, it goes back to how it was
- "show me the versions of notes.txt", "undo my day": opens the list on the page
- "turn off file history", "delete the old versions"

Cheddar asks before it brings a file back, and says from what time. Only the owner can. The version that is there now is kept first. If the file is open in a program, close it and ask again.

On the page you can see the versions of a file, compare a text file with how it is now, open a read-only copy, or bring a version back.

**What to expect**

- The first copies are made slowly in the background, documents first. A file that changes before it has its first copy can't be taken back to before that.
- Cheddar looks for changes every few minutes, and every half minute at files you just changed. Several saves in between leave one version.
- It waits during games and in ghost mode.
- Left out: files over 50 MB, files that are only online (OneDrive), links, folders like node_modules, Library, Temp and .git, and files with "password", "secret" and the like in their name.
- Versions go after 14 days. You can set how much room the copies may take (5 GB to begin with). When it is full, the oldest go first, but never the version a file had before today.
- The copies lie in Cheddar's own folder. They are not in backups. "Forget everything" empties them.

This is not a backup. If the disk breaks, the copies go with it.

## Sorting photos

- "sort my photos", "find duplicate photos", "find blurry photos in my downloads"
- "how is the photo sorting going", "stop sorting my photos"
- "delete the duplicate photos": only exact copies, and it asks first

It looks in Pictures, or in the folder you name. The page shows what it found with small pictures:

- **The same picture**: exact copies, smaller or saved-again ones, slightly cut ones, and pictures taken a moment apart. The first one is the one it would keep, with the reason.
- **Blurry**, **very dark**, **almost empty**, and **screenshots** older than three months.

Only exact copies are ticked. Everything else you tick yourself. Removed photos go to the Windows recycle bin. Where there is none (a USB stick, a network drive, or not Windows), they go to a folder called "Cheddar removed" next to them.

A raw file goes with its JPEG, and a Live Photo's video with its picture. iPhone pictures in HEIC can't be looked at, only exact copies of them are found; Cheddar says how many it couldn't read.

It judges by the pixels alone, so look before you delete. Two different shots of the same place can end up together, and a picture that is soft on purpose can be called blurry.
