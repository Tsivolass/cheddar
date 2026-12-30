# Meetings, a last look before you send, your inbox, leaked passwords

Everything here is also on the Tools page, under This computer.

## Meeting mode

- "meeting mode", "I have a meeting": it pauses what plays on this computer, stops saying things by itself, puts your private windows away and opens your notes
- "meeting is over": the windows it put away come back, what was playing goes on, and it says how many messages there were meanwhile
- "hide Discord in meetings", "don't hide Discord in meetings", "what do you hide in meetings": your private list. It takes a program or a word in a window's title. The page suggests Discord, WhatsApp, Viber, Steam and Netflix. The list is empty until you fill it
- "start meeting mode by itself", "don't start meeting mode by itself": off at first. It starts when an appointment with a Zoom, Teams, Google Meet or Webex link begins, and ends half an hour after the appointment, once the meeting is no longer the window in front

While it's on, "hey Cheddar" still works, and Cheddar answers in writing only. You can change that on the page.

Messages are written on the Home page. Reminders, alarms and calls also reach your phone, if you have set that up. A friend's call doesn't ring.

Notes are a new text file in Documents, Cheddar, Notes. On the page you can choose a web address or a program instead, or "none".

**It does not switch off the notifications of Windows.** Windows has no way for another program to do that properly. Turn on "Do not disturb" yourself.

Hiding windows and pausing what plays only work on Windows.

## Before you send

On Windows, select what you wrote, or leave the cursor in the box, and say "check this before I send it" or "is this okay to send".

First your computer looks by itself:

- you mention an attachment and it can't see one: it asks whether you attached it
- something like [name], {name}, XXX or "Dear ," is still there
- a word is there twice
- "Monday 5 January" when that day is a Tuesday
- the name in the greeting isn't the one in the address line, if it can read that line
- a password, a key, a card number or a bank account is in the text

Then, if you have a Claude key, Claude looks at the tone, at mistakes and at questions you didn't answer. Secrets are taken out before Claude sees the text. To have an answer checked against the question, select the question too.

It says at most two things, and the rest is on the page. "fix it" shows the new text, asks, and puts it where the old one was. It never presses send. Bold letters and links in the old text are not kept, so look before you send.

In a terminal it doesn't copy anything. In some programs, copying with nothing selected takes the current line, and then that line is what gets checked.

## Your inbox in a minute

On the Tools page, give your mail address and an **app password**, a second password just for this:

- Gmail: myaccount.google.com/apppasswords (you need 2-Step Verification)
- iCloud: account.apple.com, then Sign-In and Security, then App-Specific Passwords
- Yahoo: login.yahoo.com/account/security

Outlook and Hotmail don't work: Microsoft no longer lets programs read mail with a password. A work or school address may not either.

- "what needs me in my inbox", "read my important mails": who needs what, and by when
- "draft an answer to Maria": the draft is on the page, with a Copy button and a link that opens your mail program

It reads the unread mail of the last three days, at most 40. Nothing is marked as read, moved or sent. Newsletters and automatic mails are left out. With a Claude key, the first part of at most 12 mails goes to Claude, which can only report on them. Without a key it guesses from who wrote and whether there is a question or a date, and says "I think".

The app password is kept on your computer, readable only by you, and is not in backups. "forget everything" deletes it. Your mails are not stored.

## Has my password leaked?

Say "has my password leaked" and the page opens. Type the password there. **Never say it out loud.** If you do, Cheddar leaves it out of the conversation.

Your browser works out a fingerprint of the password and sends only its first five letters to Have I Been Pwned (api.pwnedpasswords.com). Many passwords share those. The browser gets the list back and compares by itself, so the password never leaves it.

This works on the computer that runs Cheddar, or with a safe https address.
