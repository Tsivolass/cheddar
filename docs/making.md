# Making games

Four helpers for a game that you make in Unity. They are on the Tools page under Games and projects, and you can ask for each of them out loud.
I find your projects through Unity Hub, and take the one that is open, or else the one you used last. I only read a project. I never write into it.

## What did I break?

"what did I break" or "what made my game slower" or "when did my game break"

I take the files that changed since your game last worked and set them against the errors in Unity. A script that the error names comes first,
then scripts that have the names from the error in them. The page shows the changed lines.

Last worked is the newest of: your last build that succeeded, or the last time you said "my game works now". If I know neither, I take yesterday.
With git I see which lines changed. Without it I only know which files were touched.

For a slow game I look for costly things that were newly added to `Update`, `FixedUpdate` or `LateUpdate` (Find, Instantiate, Debug.Log, LINQ,
GetComponent, building text, Camera.main), and for pictures and models that became much bigger. These are guesses, so I say I think.

After an answer, say "explain it" to send the changed lines and the errors to Claude. Nothing else of this leaves your computer.

## Missing pieces

"what's missing in my scene" or "check my project"

I read your scenes and prefabs: missing scripts, prefabs and scenes, empty materials and meshes, audio sources without a sound, Rigidbodies without
a collider, two audio listeners or none, buttons with nothing in their On Click list, and references to files that are gone.
What a script sets while the game runs can show up although it is fine. If your scenes are saved as binary, set Asset Serialization to Force Text
(Edit, Project Settings, Editor). If Unity shows a compile error, "check my project" tells you that first.

## Translate my game

"translate my game into Greek" or "which texts don't fit"

I look in string tables of Unity Localization, in TextMeshPro and UI Text of scenes and prefabs, and in .csv and .json language files. The source is
English. I say how many texts there are and about what Claude will cost, and ask first if there are more than 200. This needs a Claude key.

On the page you can correct every translation, and keep a list of names: a line with just a name stays as it is, `mana = μάνα` gives the word to use.
A translation that lost `{0}`, `{name}` or a tag like `<b>` is not taken. May not fit is worked out from the size of the text box and the font,
so check those in the game.

A text that is typed straight into a scene gets a key made of the scene and the object. Importing adds it to your table, but the scene goes on
showing its own text until you connect the two in Unity.

The file is `Cheddar texts.csv` in the Cheddar folder of your Documents, with the columns Unity Localization imports. In Unity, open your string
table and choose Import, CSV.

## Balance tester

"test my level tonight" or "how did the balance test go" or "stop the balance test"

I can't play a game. Your game has to bring a way to play it:

1. Say "save the balance helper file" (or press the button on the page). `CheddarBalance.cs` is in your Downloads folder. Put it into your
   project's `Assets` folder.
2. In a script of your level, say how to play: set `CheddarBalance.Player` and `CheddarBalance.Goal` if the player has a NavMeshAgent,
   fill `CheddarBalance.Actions` with things to press at random, or write your own `CheddarBalance.Bot`. Call `CheddarBalance.Win()` and
   `CheddarBalance.Lose("spikes")` where a run ends. The top of the file shows each line.
3. Build the game, and choose its `.exe` on the Tools page.

At night, when nobody is at the computer, I start the game with `-cheddarBalance`, let it play, and end it if it hangs or takes too long. The report
says how often it was won, with the range that the true number is likely in, how long a run takes, and what and where it was lost to. A bot doesn't
play like a person, so use it to compare one version with the next. With few runs the range is wide: 30 runs or more say something.
