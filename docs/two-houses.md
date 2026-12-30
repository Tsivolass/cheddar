# Connecting two homes

Two friends who each run Cheddar can **call each other**, with voice and video, and send messages that are said out loud. Their Cheddars can ask
each other **who is home** and **where a thing is**; those answers are words only, never pictures. They can also **learn from each other what things look like**. Nothing is shared until each of you switches it on, for your own home.

The two computers talk through [Tailscale](https://tailscale.com), a free app that makes a private, encrypted connection
between them. You don't change anything on your router, and nothing is opened to the internet.

Below, "you" and "your friend" both do every step, unless it says otherwise.

## 1. Install Tailscale

1. On the computer that runs Cheddar, download Tailscale from <https://tailscale.com/download> and install it.
2. Sign in, each with your **own** account (Google, Microsoft, Apple and others work).
3. On Windows, right-click the Tailscale icon near the clock and, under Preferences, switch on **Run unattended**. Then it also works
   when nobody is signed in to Windows. ([More about this](https://tailscale.com/docs/how-to/run-unattended))

The free Personal plan is enough. In 2026 it covers up to 6 people and is for non-commercial use
([current limits](https://tailscale.com/pricing)).

## 2. Let the two computers see each other

Pick one way.

### Way A: share only the Cheddar computer (recommended)

You each keep your own Tailscale network and share one computer. **You both have to do this.** A shared computer can be
contacted but can't start a conversation, so sharing in one direction only is not enough.

1. Open the [Machines page](https://login.tailscale.com/admin/machines) and find the computer that runs Cheddar.
2. Open its **…** menu, choose **Share**, and copy an invite link (or enter your friend's email address). Leave "reusable" off.
3. Send the link to your friend, privately. Whoever opens it first gets the access.
4. Open the link your friend sent you and accept it.

Your friend's computer now appears in your Tailscale list. Tailscale's own guide:
[Share your machines with other users](https://tailscale.com/docs/features/sharing).

### Way B: one network for both

One of you invites the other into their network: on the [Users page](https://login.tailscale.com/admin/users), choose **Invite external
users**. The other accepts and signs in to that network on the Cheddar computer. Tailscale's guide:
[Invite any user to your tailnet](https://tailscale.com/docs/features/sharing/how-to/invite-any-user).

This is simpler, but unless you change its rules, every device in that network can contact every other one, not just the two that run
Cheddar.

## 3. Pair the two Cheddars

Only one of you creates the code. Start Cheddar on both computers first.

1. **Both of you:** on Cheddar's web page, open **Settings** and switch on **Connect to friends' Cheddars**.
2. **You:** on Cheddar's web page, open **Settings**, then **Friends**, and press **Invite a friend**. Send the code to your friend.
3. **Your friend:** open **Settings**, **Friends**, press **Enter a code**, and paste it.

You now see each other's names. The code works once and only for 15 minutes. An old code left in your chat is useless.

If your friend is told the code doesn't work, but somebody new appears in *your* list, somebody else used it first. Remove them and make a
new code. They have learned nothing: sharing starts switched off.

## 4. Choose what you share

In **Settings**, **Friends**, there are eight switches next to your friend's name. All start switched off.

| Switch | Your friend can ask |
|---|---|
| Who is home | "Who is home at your place?" |
| Where things are | "Where is your drill?", for anything your Cheddar remembers |
| Call you, and speak out loud here | "Call Fame", "video call Fame", "tell Fame dinner is ready"; see below |
| What things look like | Nothing in words. Their Cheddar can learn what you taught yours; see below |
| Do things together | Share a board, a film, a queue on Spotify, a game night, or a window of your screen. [Films, board](sharing.md), [screen, music](jointly.md) |
| Know the same faces | Nothing in words. Both Cheddars recognise the same people; see below |
| Play and open things here | "Play some vsauce on Fame's PC". Programs, well-known sites, videos, music and volume, never your files. It is said out loud on your computer each time |
| Turn this computer off and on | "Turn off Fame's PC". Also lock, sleep, restart, and closing programs. Whoever sits there has 15 seconds to stop it |

Your switches decide what your friend can ask you, and theirs decide what you can ask them. They don't have to match.

## 5. Share what you taught

So that a lighter taught in one home is recognised in the other:

1. **Whoever taught it** switches on **What things look like**.
2. **Whoever wants to use it** switches on **Learn from it what things look like**. For both directions, both do both.

It is fetched at once, and again every ten minutes while both Cheddars run. What was fetched keeps working when the other computer is
off. Changes and deletions follow. The Memory page shows it under **Taught names**, **Learned from other Cheddars**.

* **What is sent:** the names, their categories, and for each example its recognition numbers and the part of the picture inside the box you
  drew, made small. Faces in it are hidden. Never the rest of the picture. If Cheddar can't look for faces, the picture stays home.
* **What is not sent:** things marked private, pictures you haven't named, and what came from somebody else.
* **Names:** your friend's "wallet" becomes "Fame's wallet" for you, so it is never confused with yours. Sorts of things, such as "lighter",
  keep their name. What you taught yourself always goes first.
* **Between two computers of your own**, also switch on **This is another computer of mine**. A wallet is then the same wallet on both.
* **To stop:** switch off either switch. When the other side stops learning, everything it fetched is deleted there. When you stop sharing, it
  is deleted the next time their Cheddar asks yours, but you can't check that, so share only what you don't mind them having.

### The same faces

If your friend's Cheddar has five looks at a face and yours has three, both can use all eight.

1. **Both of you** switch on **Know the same faces** next to the other's name. You both need version 3.1.9.
2. It starts at once, and looks for changes every ten minutes.

* **What is sent:** the 128 numbers that a face is turned into, and the name. Never a picture.
* **To leave somebody out:** say "don't share Maria's face", or untick them in Settings, under **People I know**. Then nothing about them is sent or taken.
* **Who is who:** if you both know a Maria, but they look different, they are not mixed up.
* **Being the owner** isn't sent along. But it is recognised by the face, so better looks at your face count there too. Only do this with somebody you trust.
* **To stop:** switch it off. Theirs is deleted at yours at once, and yours at theirs within ten minutes, if both are running. Ask the people whose faces you share.

## 6. Call each other

1. Both of you need version 3.1.3 or newer: **Settings**, **Updates**.
2. Whoever wants to **be called** switches on **Call you, and speak out loud here** next to the other's name. For both directions, both do it.

Then:

* "Hey Cheddar, call Fame", or "video call Fame". There are buttons on the Control page too.
* At Fame's it rings, and Cheddar says "Tsiv is calling. Say answer to answer, or decline to decline." Fame says "answer" or "decline", without
  "hey Cheddar", or gives a thumbs up or down, or presses a button.
* During the call: "hey Cheddar, mute me", "unmute me", "camera off", "louder", "hang up". Anything else waits until after the call.
* "Hey Cheddar, tell Fame dinner is ready" is said out loud at Fame's. No call needed.

* On a video call, press **Freeze their picture** or say "freeze the picture". Both of you see the same still picture and can draw on it with a finger or the
  mouse. "Wipe it" clears the lines, "unfreeze" goes back. Point a camera at your desk and it works as a shared workbench. You both need 3.1.4.
* "I lent Fame my drill" is written down at both homes, if the same switch is on.

You talk through the computer where Cheddar runs, with its microphone, speaker and camera, also when you press the button on a phone. In quiet
hours it doesn't ring unless somebody was in view in the last ten minutes; the call is noted instead. If you hear yourself, turn the speakers down a little
at the *other* end, or use headphones there.

A film, music or a screen that a friend wants to share with you is asked about in the quiet hours only if somebody used the computer or talked to
Cheddar in the last ten minutes.

## 7. When you're visiting

Your friend's Cheddar can treat your face like your friend's own. You then may turn off their computer, close programs and open files there by voice, while a camera sees you.

1. Your friend says "remember Tsiv's face", with your name. You look at the camera and say "yes, remember my face". Do that three times.
2. Your friend says "Tsiv is bypass", or for one evening "Tsiv is bypass tonight". The switch is also in Settings, under **People I know**.

"Tsiv is not bypass any more" ends it. This needs your friend's yes on their own Cheddar; yours can't switch it on from outside.

## What each side can and can't see

* To a question, your friend's Cheddar gets a short answer, such as "on the desk, seen 10 minutes ago". It never gets pictures of your rooms,
  video or sound, except in a call that one of you answered. With **What things look like** it also gets the names you taught.
* If a switch is off, your friend is told only that you haven't shared it.
* "Where things are" covers everything Cheddar remembers, so your friend can ask about any one thing by guessing its name.
* You can see the last 100 questions your friend asked, and when, in **Settings**, **Friends**.
* What the other Cheddar says is only ever shown or spoken. It can't make yours do anything.
* Tailscale lets your friend's devices contact your computer, not only Cheddar. If you have shared folders on it, for example, they are as
  protected as they would be against somebody on your home network. Tailscale's
  [access rules](https://tailscale.com/docs/features/sharing) can limit this. Cheddar uses port 8765.

## Stopping

* **For a while:** switch off all switches.
* **For good:** in **Settings**, **Friends**, remove your friend. Their Cheddar can't ask yours anything from that moment, and yours can't
  ask theirs. What yours learned from theirs is deleted.
* **In Tailscale too:** for way A, open the Machines page, the computer's **…** menu, **Share**, and revoke the invite. For way B, remove
  your friend on the Users page.

## If it doesn't work

| Cheddar says | Try |
|---|---|
| Tailscale isn't running on this computer | Open Tailscale and check it says it is connected. Cheddar looks again every half minute |
| Your friend's Cheddar isn't answering | Check that their computer is on and awake, Cheddar is running, and Tailscale is connected on both sides |
| I couldn't reach your friend's Cheddar | With way A, check that you *both* shared your computer. If it still fails, use way B |
| Your friend hasn't allowed calls from you | The switch is on *their* side: Settings, Friends, **Call you, and speak out loud here** |
| I need a microphone on this computer for calls | Choose one in **Settings**, **Microphone of this computer** |
| The clocks disagree | On both computers, set the time to be set automatically |
| That code doesn't work | Make a new one. It may be older than 15 minutes, already used, or from before Cheddar restarted |

If it stops after about six months, Tailscale may want you to sign in again. You can
[switch that off](https://tailscale.com/docs/features/access-control/key-expiry) for this computer.

If your computer's firewall asks whether Cheddar (Python) may accept connections, allow it. If it never asked and your friend can't reach
you, allow port 8765 for incoming connections in the firewall settings.
