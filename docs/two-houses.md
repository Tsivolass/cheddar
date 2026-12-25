# Connecting two homes

Two friends who each run Cheddar can let their Cheddars ask each other two things: **who is home** and **where a thing is**.
Answers are words only, never pictures. Nothing is shared until each of you switches it on, for your own home.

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

In **Settings**, **Friends**, there are two switches next to your friend's name. Both start switched off.

| Switch | Your friend can ask |
|---|---|
| Who is home | "Who is home at your place?" |
| Where things are | "Where is your drill?", for anything your Cheddar remembers |

Your switches decide what your friend can ask you, and theirs decide what you can ask them. They don't have to match.

## What each side can and can't see

* Your friend's Cheddar gets a short answer, such as "on the desk, seen 10 minutes ago". It never gets pictures, video, sound, or a list
  of your things.
* If a switch is off, your friend is told only that you haven't shared it.
* "Where things are" covers everything Cheddar remembers, so your friend can ask about any one thing by guessing its name.
* You can see the last 100 questions your friend asked, and when, in **Settings**, **Friends**.
* What the other Cheddar says is only ever shown or spoken. It can't make yours do anything.
* Tailscale lets your friend's devices contact your computer, not only Cheddar. If you have shared folders on it, for example, they are as
  protected as they would be against somebody on your home network. Tailscale's
  [access rules](https://tailscale.com/docs/features/sharing) can limit this. Cheddar uses port 8765.

## Stopping

* **For a while:** switch off both switches.
* **For good:** in **Settings**, **Friends**, remove your friend. Their Cheddar can't ask yours anything from that moment, and yours can't
  ask theirs.
* **In Tailscale too:** for way A, open the Machines page, the computer's **…** menu, **Share**, and revoke the invite. For way B, remove
  your friend on the Users page.

## If it doesn't work

| Cheddar says | Try |
|---|---|
| Tailscale isn't running on this computer | Open Tailscale and check it says it is connected. Cheddar looks again every half minute |
| Your friend's Cheddar isn't answering | Check that their computer is on and awake, Cheddar is running, and Tailscale is connected on both sides |
| I couldn't reach your friend's Cheddar | With way A, check that you *both* shared your computer. If it still fails, use way B |
| The clocks disagree | On both computers, set the time to be set automatically |
| That code doesn't work | Make a new one. It may be older than 15 minutes, already used, or from before Cheddar restarted |

If it stops after about six months, Tailscale may want you to sign in again. You can
[switch that off](https://tailscale.com/docs/features/access-control/key-expiry) for this computer.

If your computer's firewall asks whether Cheddar (Python) may accept connections, allow it. If it never asked and your friend can't reach
you, allow port 8765 for incoming connections in the firewall settings.
