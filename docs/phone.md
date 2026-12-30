# Call my phone

Cheddar can ring your phone like a real call, and your phone can call Cheddar. It goes over Tailscale, straight between your computer and your phone. There is no phone number, no fee, and nobody else's computer in between.

- "call my phone": your phone rings, and you talk with the room Cheddar is in
- "call me at 7 and say get up": Cheddar calls you. If you don't answer it tries again, and then writes
- "ring my phone", "find my phone": it rings loudly, also when it is on silent on Android
- "call Maria's phone": one phone by its name, if you have more than one

On the phone, press Cheddar to talk to it, Home to talk to the room, or a friend's name to call them. Two switches on the Tools page, under My phone: friends' calls ring your phone too, and the guard may call you.

First set up phones as in [phones.md](phones.md), with Tailscale on the phone and on the computer.

## Android

1. Open Cheddar's page on the phone and press **Phone**.
2. Press **Get the app**. Android asks whether your browser may install apps. Allow it.
3. Open the app once. Allow the microphone and the notifications.
4. Go back to the page and press **Connect the app**.

If the app asks for something at the top, press **Fix it**. Some phones (Xiaomi, Huawei, Samsung and others) put apps to sleep, and then it can't ring.

The app comes from your own computer. If you connect the phone to another Cheddar, remove the app first and get it from that one.

## iPhone

Apple lets no app in from a page, so a computer has to put it on. With a free Apple account the app works for **7 days**, then you put it on again. It keeps its settings, and it reminds you the day before. With a paid developer account it is a year.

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
4. Open Cheddar's page in Safari, press **Phone**, then **Connect the app**. Allow the microphone and the notifications.

A free Apple account gets no real push messages, so the app has to stay open in the background to ring. Don't swipe it away. If it was closed, a notification tells you.

## Without an app

Open **Phone** in the phone's browser. It rings while the page is open. When it is closed you get a message instead, if alerts are on for that phone, and pressing it answers.

## Good to know

- The app keeps a line open all day, which costs some battery, more on an iPhone than on Android.
- A call uses about 4 MB a minute.
- The computer has to be on, with Cheddar running.
- Whoever has your phone can call into the room. If you lose it, press Remove next to its name on the Tools page.
- The Android app was tried on a pretend Android 14 phone, the iPhone app on a pretend iPhone. Neither has been on a real phone yet, so tell me what doesn't work.
