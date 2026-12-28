# Phones and laptops as cameras

Any phone or computer with a web browser can be a camera for Cheddar. It needs no app from Cheddar, only
[Tailscale](https://tailscale.com), because browsers lend their camera only to a page with a private `https` address, and Tailscale
gives it one. Only your own devices, and people you share the computer with in Tailscale, can reach that address, and it asks for a key.
It works on the same Wi-Fi and anywhere else.

## Once

1. **On the computer that runs Cheddar**, install Tailscale from <https://tailscale.com/download> and sign in.
2. **On each phone**, install the Tailscale app from its app store, sign in **with the same account**, and switch it on.
3. On Cheddar's page, open **Settings**, **Phones**, and press **Let my phones open this page**. The first time, Tailscale may want you
   to allow https: open the link that is shown, allow it, and press the button again.
4. A square code appears. Point the phone's own camera app at it and open the link.

Instead of step 3 you can also run `cheddar phones` while Cheddar is not running.

The code has your key in it. Don't post it or send it to anybody: whoever has it and is in your Tailscale network can see and change
everything on the page.

## As an app on the phone

Cheddar isn't in an app store. Its page goes on the Home Screen instead, and then opens like an app.

* **iPhone:** open the link in Safari, press **Share**, **Add to Home Screen**, and **Add**. If it offers **Open as Web App**, leave that on.
* **Android:** open the link in Chrome, open the **⋮** menu, and choose **Add to Home screen**.

Open **Control** in it and write what you want under **Tell me what to do**, or press the microphone on the phone's keyboard and say it. For a
friend's computer or another one of yours, add its name: "play some vsauce on Fame's PC". The computer that runs Cheddar has to be on, and
Tailscale has to be on on the phone.

## Each time, for the camera

1. Open the page on the phone and press **Use this device**.
2. Give it a name and a room, and press **Start**. The browser asks for permission to use the camera.
3. Stand the phone somewhere it can see, plugged in, with the page open and the screen on.

The phone keeps its name and room. If you open the camera page again later, it starts by itself. A phone stops its camera when you switch
to another app or lock it, and goes on when you come back.

The laptop's own camera needs none of this: **Settings**, **Cameras**, **Add a camera**.

## Rooms

You decide which cameras are in the same room, in **Settings**, **Cameras**. Cameras in one room look at the same place, so:

* a mug that three of them see is one mug, and it is gone only when none of them sees it any more;
* people are counted once;
* when one camera recognises something, the others know it too.

If two cameras show two different things that look the same, and Cheddar takes them for one, right-click it in the large picture and
choose **This is another one than the other cameras see**.

More cameras are more work for the computer. Up to 8 are possible; three or four are more realistic on a laptop. With more, it takes
longer to notice things.

## Teaching from all angles

Press **Teach from all angles** on the Home page while somebody holds the thing where all cameras see it. Every camera's picture from that
moment appears. Check the boxes, tick the good pictures, give the thing a name, and press **Teach**. Turn the thing, press **New
pictures**, and do it again: 3 or 4 rounds with three cameras are plenty.

## Alerts

On the phone, open **Settings**, **Alerts on your phone**, and press **Send alerts to this device**. You get a message when someone
Cheddar doesn't know comes in (guard mode has to be on), or when everybody has left and something you want to be reminded about is still there. With the guard on, the message opens a short clip of what happened. It also says when something you asked
about is done.

On an iPhone, first press **Share**, **Add to Home Screen**, and open Cheddar from the Home Screen. Apple allows messages only there.

Messages go through the message service of your browser's maker (Google, Apple, Mozilla or Microsoft). They are encrypted on your
computer, so the service learns that a message was sent and when, but not what it says.

## If it doesn't work

| What happens | Try |
|---|---|
| The phone can't open the link | Check that the Tailscale app on the phone is switched on, and signed in to the same account |
| "This browser only lends its camera to a private https address" | Open the page through the code, not through an address starting with `http://` |
| No question about the camera | Allow it with the icon in the browser's address bar, or in the phone's settings for that browser |
| The page says the address is used for something else | You use `tailscale serve` for another program. `tailscale serve reset` frees the address |
| Pictures are slow | Both devices should be on the same Wi-Fi. Fewer cameras help too |
