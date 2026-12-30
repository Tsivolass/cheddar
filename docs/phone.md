# Cheddar on your phone

The app has five parts: **Home** (talk, photo, guard mode, your own buttons), **Places**, **Photos**, **Calls** and **More**, where all other pages are. The same screen opens in a browser under `/pocket`, without GPS and widgets.

## Calls

Cheddar can ring your phone like a real call, and your phone can call Cheddar. It goes over Tailscale, straight between your computer and your phone. There is no phone number, no fee, and nobody else's computer in between.

- "call my phone": your phone rings, and you talk with the room Cheddar is in
- "call me at 7 and say get up": Cheddar calls you. If you don't answer it tries again, and then writes
- "ring my phone", "find my phone": it rings loudly, also when it is on silent on Android
- "call Maria's phone": one phone by its name, if you have more than one

On the phone, press Talk to talk to Cheddar. Under Calls you find the room and your friends. Two switches on the Tools page, under Phones: friends' calls ring your phone too, and the guard may call you.

## Photos

Press **Photo**, take one or pick one, and choose:

- **What's that?** I say what I know. If I don't, Claude looks at it, if you allowed that.
- **Remember this** keeps it, with your words and the place. Later: "show me the photo of the bike lock".
- **Learn this** teaches me the thing, as if you had held it in front of a camera.

From another app: on Android press Share and choose Cheddar. On an iPhone press Share and choose Cheddar there, if iOS lists it.

## Files, links and text

- **From the app:** under More, press **Send a file to my computer** or **Send a link or text to my computer**.
- **From another app:** Share, then Cheddar. An iPhone offers that for files and photos. For links, copy and paste them, because Apple keeps the rest of the Share menu from apps like this one.

Files go to Downloads, Cheddar, up to 20 MB. I never open them. A link I open in your browser, copy, or keep as a note, whichever you press.

## Places and trips

Under Places, switch on **GPS on this phone**. Go home, press **Save this place** and call it home. Then:

- "I'm going to Daphne's": I time it. If I don't know the place yet, I learn it when you stay there.
- "remind me to leave so I'm at Daphne's at 8", "remind me to leave for work at the usual time"
- "how long does it take to get to Daphne's", "when do I have to leave for work", "where am I"

Android asks for the position twice: first while you use the app, then **Allow all the time**. Without the second, trips are only timed while the app is open. On an iPhone choose **Always** when it asks again.

**When to leave, from your calendar.** If an entry or its place has the name of a place I know, like "Dentist" and a place called dentist, I tell you when to leave.

**Things at a place:**

- "when I'm at the supermarket, remind me of milk". I don't have to know the place yet: say "I'm at the supermarket" once you're there
- "whenever I leave work, remind me to clock out"
- "tell Fame when I'm home", "tell Fame when I get to Daphne's". Fame's Cheddar says it out loud. If it is off I keep trying for two hours
- "when I'm almost home, turn on the lights". That is about a kilometre away, or when you arrive if the phone was silent

They are listed under Places, where you can cancel them.

**The car:** when your phone leaves the car's Bluetooth, I keep that spot. Many cars say themselves that they are one. If yours doesn't, choose it once under Places, **Which one is my car?** Without Bluetooth, press **I parked here**. Then ask "where did I park", or open the map under Places. In a garage the spot can be off.

**What you left somewhere:** "where did I leave my jacket" gives you where I last saw it, the last photo you took of it, and where you were since.

Your phone tells only your own Cheddar where it is, over Tailscale. A friend hears of it only in the messages you ask for, and in an SOS. I keep your places, your trips between them (when, and how many minutes) and where you parked, but not the path. When the phone has no internet, it tells me later.

## SOS

Under More, choose who gets it. That friend has to allow calls from you, in their Cheddar under Settings, Friends. Then there is a red button on the first screen. Hold it for three seconds:

- their Cheddar rings and says it, also in quiet time, until somebody says stop, and sends their phones a message
- it shows where you are, with a button for the map
- your phone calls them

**It isn't an emergency service.** It needs internet on your phone, and both computers on. In an emergency call 112 first.

## Without internet

Type it anyway. The app keeps it and I get it when you're back online. Things for the shopping list and reminders are done then. Anything else I keep as a note, so that no light goes off hours later.

## Remote

Under More, **Phone as remote**:

- **Computer** (Windows): the big field moves the mouse, two fingers scroll, a tap clicks. Below it you type, and there are keys for music and volume. Windows lets nobody press anything on its lock screen or in its questions about administrator rights.
- **TV**: the arrows, OK, Back, volume and channels, for an LG TV that you added on the Control page.

**Security with GPS**, all off at first, and only once I know where home is:

- Guard follows the phones: on when every phone has left, off when one is back.
- Call me about strangers, while every phone is away.
- Unlock only near home: the unlock button does nothing for a phone that is somewhere else.
- Check my face with my phone: if my face is at home and my phone isn't, the face alone doesn't count.

It is a second look, not a lock: a phone can be left at home, and GPS can be wrong or faked.

## Widgets

**Android:** in the app, under More, press the one you want. Talk, What's that?, Guard, At a glance (who is home, what's next, and all three buttons), Shopping list, and My buttons: the first four from the app's first screen, where you change them. Guard mode is also among the quick settings: swipe down twice, press the pencil, and pull it in.

**iPhone:** hold an empty place on the home screen, press Edit, Add Widget, and search Cheddar. There are small ones for the lock screen too. They open the app and do it there, and can't show whether guard mode is on: Apple doesn't let an app from a free account share that with its widgets.

## Setting it up

First set up phones as in [phones.md](phones.md), with Tailscale on the phone and on the computer.

## Android

1. Open Cheddar's page in the phone's browser and press **Phone** at the top.
2. Press **Get the app**. Android asks whether your browser may install apps. Allow it.
3. Open the app once. Allow the microphone and the notifications.
4. Go back to the page and press **Connect the app**.

If the app asks for something at the top, press **Fix it**. Some phones (Xiaomi, Huawei, Samsung and others) put apps to sleep, and then it can't ring.

The app comes from your own computer. If you connect the phone to another Cheddar, remove the app first and get it from that one.

## iPhone

Apple lets no app in from a page, so a computer has to put it on. With a free Apple account the app works for **7 days**, then you put it on again. It keeps its settings, and it reminds you the day before. With a paid developer account it is a year.

If you had the app before, put the new one over it. It keeps its connection.

Download [Cheddar.ipa](https://github.com/Tsivolass/cheddar/releases/latest/download/Cheddar.ipa) on the computer and plug the iPhone in. Then use one of these. Neither is mine, and both ask for your Apple account, because Apple signs the app for it. You can make a second Apple account just for this.

**Sideloadly, the easier one on Windows.** Install it from sideloadly.io, and iTunes from Apple's website, not from the Microsoft Store. Choose your iPhone, drag Cheddar.ipa in, enter the Apple account, press Start.

**xtool, on Linux, a Mac, or Windows with WSL.** On a PC:

```
curl -fL "https://github.com/xtool-org/xtool/releases/latest/download/xtool-$(uname -m).AppImage" -o xtool
chmod +x xtool
./xtool auth login
./xtool install Cheddar.ipa
```

WSL doesn't see the iPhone by itself: it also needs usbipd-win on Windows and usbmuxd in WSL. If that is new to you, take Sideloadly.

Then on the iPhone:

1. Settings, General, VPN & Device Management: trust your Apple account.
2. Settings, Privacy & Security, Developer Mode: switch it on. The phone restarts.
3. Open the app once.
4. Open Cheddar's page in Safari, press **Phone** at the top, then **Connect the app**. Allow the microphone and the notifications.

A free Apple account gets no real push messages, so the app has to stay open in the background to ring. Don't swipe it away. If it was closed, a notification tells you.

## Without an app

Open **Phone** in the phone's browser. It rings while the page is open. When it is closed you get a message instead, if alerts are on for that phone, and pressing it answers.

## Good to know

- The app keeps a line open all day, which costs some battery, more on an iPhone than on Android.
- A call uses about 4 MB a minute.
- The computer has to be on, with Cheddar running.
- Whoever has your phone can call into the room. If you lose it, press Remove next to its name on the Tools page, under Phones.
- GPS costs some battery: exact while you move, seldom while you stay in one place.
- The Android app was tried on a pretend Android 14 phone, the iPhone app on a pretend iPhone. Neither has been on a real phone or with a real car yet, so tell me what doesn't work.
