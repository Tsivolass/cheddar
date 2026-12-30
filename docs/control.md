# Controlling things

Cheddar can work this computer, your other computers, an LG TV, Spotify and your lights, by voice, by typing, or on the **Control** page.
Opening programs, websites and YouTube on this computer works at once. The rest is connected once, on the Control page.

## What you can say

| | |
|---|---|
| Programs and websites | "open Unity", "close Discord", "switch to Chrome", "open github.com", "google desk lamps", "open YouTube and play some vsauce" |
| TV | "boot up my TV and play some vsauce", "open Netflix on the TV", "switch the TV to HDMI 2", "turn off the TV" |
| Music | "play my drizzy playlist on Spotify", "play Passionfruit by Drake on Spotify", "play my liked songs", "what song is this" |
| While it plays | "pause", "next song", "turn it up", "set the volume to 30", "mute the TV" |
| Lights | "turn off the lights", "make the lights blue", "dim the bedroom lights to 20%" |
| Computers | "turn off the main PC", "turn on the laptop", "restart my computer", "lock my computer", "take a screenshot", "how is my computer doing" |
| Everything | "turn everything off" |
| Timers | "set a timer for 10 minutes", "wake me up at 7", "remind me to call Fame at 6", "turn off the TV in 30 minutes" |
| Rules | "when I sit at my desk after 6 pm, open Unity", "when I say movie time, dim the lights and turn on the TV", "every weekday at 8 turn on the lights" |
| Games | "when a game starts, turn off the lights", "gaming mode", "gaming mode off" |
| Friends | "call Fame", "video call Fame", "tell Fame dinner is ready". [Allow it first](two-houses.md#6-call-each-other) |
| Coming and going | "when everyone leaves turn off the TV", "I'm leaving", "I'm home", "good night" |
| Morning | "give me the briefing", "will it rain today", "my city is Athens" |

If it doesn't understand a sentence and you have a Claude login, Claude picks from the same list of actions. Claude can't run commands of
its own, and the questions below are asked all the same.

## Who may ask

* **Anyone** may ask for music, videos, websites, programs and lights.
* **Only the owner** may turn off a computer, close programs or open your files and projects. Cheddar has to see the owner's face, or it has to be
  typed or pressed on a device of theirs. Choose the owner in **Settings**, under **People I know**. There is a switch there to let your voice be enough;
  it is off, because a recording of you would pass.
* **Somebody with bypass** may do what the owner may. "Tsiv is bypass", said by the owner, makes Tsiv's face count as the owner's; "for 3 hours" makes it end by itself,
  and "Tsiv is not bypass any more" takes it back. Cheddar has to know that face first: "remember Tsiv's face".
* It asks "are you sure?" before turning off or restarting a computer, and before closing a program. Then there are 15 seconds to say "cancel".

## Spotify

Needs Premium. Do this once, on the computer where Cheddar runs, at the address `http://127.0.0.1:8000`:

1. Open <https://developer.spotify.com/dashboard>, sign in with your Premium account and press **Create app**. Any name will do.
2. As **Redirect URI** enter `http://127.0.0.1:8000/spotify`. It has to be exactly this; `localhost` is not allowed.
3. Tick **Web API**, save, and copy the **Client ID**. The secret isn't needed.
4. In Cheddar: **Control**, **Connections**, Spotify, **Connect**. Paste the Client ID.

Spotify has to be open somewhere: on the computer, a phone or the TV.

## LG TV

1. Turn the TV on. It has to be in the same network as the computer.
2. **Control**, **Connections**, LG TV, **Add**. Then choose **Accept** on the TV with its remote.
3. To let Cheddar turn it *on*: on the TV, look in the settings for **Turn on via Wi-Fi** or **TV On With Mobile**, and switch it on. The
   name and place differ from model to model.

If the YouTube app opens but no video plays, press **Videos don't open** on the Control page and try again. LG has changed how that works
several times, and there are four ways to try.

## Lights

**Philips Hue**: press the round button on the bridge, then **Add**. **WiZ**: switch on **Allow local communication** in the WiZ app.
**Any other brand**: if Home Assistant knows the lamp, Cheddar can use it through Home Assistant. All three stay inside your network.

## Your other computers

Each computer runs its own Cheddar, and they are linked once as in [Connecting two homes](two-houses.md).

1. Give each a name: **Control**, **Connections**, **This computer**, **Rename**, for example "main pc".
2. Link them in **Settings**, **Friends**. For two computers of yours, switch on **This is another computer of mine**.
3. On the computer that is to be controlled, switch on **Play and open things here** and, if you want, **Turn this computer off and on**.
   Both are off until somebody sitting there switches them on. The same goes for a friend's computer.

A computer that is off can't run Cheddar, so turning one *on* works differently: another Cheddar in the same home network sends it a wake-up
message. That has to be allowed in the computer's BIOS (**Wake on LAN**) and in Windows (Device Manager, the network card, Power
Management). It works best with a cable. It doesn't work from another house.

## Rules

Say them or write them on the Control page, where you can also try, switch off and delete them. Cheddar repeats each one in its own words, so
check that it understood. At night it stays quiet unless you talk to it, an alarm goes off, or it sees a stranger; the hours are on the
Control page. "Everyone has left" means that no camera has seen anybody for 10 minutes; you can change that too.
