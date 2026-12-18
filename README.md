# iPhone Bridge

Text and call from a Windows PC through your iPhone. It is a small local app that replaces the iPhone side of Microsoft Phone Link. It talks to the phone over Bluetooth. It needs no Mac, no cloud service and no account.

This is a personal project shared as is. It is not affiliated with or endorsed by Apple or Microsoft. iPhone and iMessage are trademarks of Apple Inc.

## What it does

- Send and receive one-to-one texts, with contact names and photos from the phone
- Place calls, answer or decline incoming calls from a Windows pop-up, with call audio on the PC's speaker and microphone
- Call history from the phone (missed, received, dialed)
- Pin, mute, hide and block conversations, unread counts, message search, drafts, saved replies
- Schedule a text for later
- Copy a verification code out of a text with one click
- Send the PC clipboard to your own phone as a text
- Open `sms:` and `tel:` links from web pages in the app
- File drop between the phone and the PC over your home network, using a QR code
- Export one conversation or all of them

## What it cannot do

These limits come from what iOS shares over Bluetooth. Phone Link has the same ones.

- No group conversations
- No pictures or other attachments in messages
- No texts that you sent from the phone itself
- No history from before the app first ran. The phone hands over only its 10 most recent incoming texts, and the app keeps its own copy from then on.

Full iMessage on Windows needs a Mac in the loop, for example with [BlueBubbles](https://bluebubbles.app/).

## Requirements

- Windows 11 with Bluetooth (written and tested on one Windows 11 PC)
- An iPhone paired with the PC in Windows Bluetooth settings
- On the iPhone, under Settings, Bluetooth, the (i) next to your PC: turn on the switches for sharing notifications and syncing contacts (their names vary by iOS version)
- Python 3.13 from python.org, with "Add python.exe to PATH" ticked during install
- Microsoft Edge or Google Chrome, which draws the app window

## Easy install

Download [`install.bat`](https://raw.githubusercontent.com/geographerj/iphone-bridge/main/install.bat) and double-click it. It installs Python 3.13 if you do not have it, downloads the latest code from this repository, installs the packages and creates the Start menu and Desktop shortcuts. Run it again later to update. Your contacts and messages are never touched. When it finishes, pair your iPhone and close Phone Link as described under Setup, step 3.

The installer is two short readable files, `install.bat` and `install.ps1`. Open them in Notepad first if you want to see what they do. They download only from `github.com/geographerj/iphone-bridge`.

## Setup by hand

1. Download or clone this repository.
2. Double-click `setup.bat`. It installs the Python packages listed in `requirements.txt` and creates Start menu and Desktop shortcuts.
3. Close Phone Link. The phone gives out one message connection at a time, so the two cannot run together. To keep Phone Link from coming back, turn it off under Settings, Bluetooth & devices, Mobile devices, and turn off its entry under Task Manager, Startup apps.
4. Open **iPhone Bridge** from the Start menu.

To start the app quietly each time you sign in, run `powershell -ExecutionPolicy Bypass -File make_shortcuts.ps1 -Startup`.

## Using it

The app opens in its own window and puts an icon by the clock. Closing the window leaves the app running so texts keep arriving. Right-click the icon and choose Quit to stop it.

- **Ctrl+Alt+M** opens the window from anywhere
- **Ctrl+B** collapses the conversation list
- **Ctrl+Alt+S** offers to text the clipboard to your own phone. Enter your number under Settings first.
- Hover over a conversation for Pin, Mute, Hide and Block
- Pop-ups for new texts say only "New message". Settings can switch on the sender, the text and a reply box.
- Call sound uses the Windows default communication device. Change it under Settings, System, Sound, More sound settings.

To pin the app to the taskbar, right-click its taskbar button while the window is open and choose Pin to taskbar.

For a console with error output, run `start.bat` and open the address it prints.

## Privacy and security

- Everything stays on your PC. The app makes no internet connections.
- Contacts, messages, logs and settings are stored unencrypted in `app/data`. Anyone who can read that folder can read your texts. That folder is excluded from git.
- The interface is a web server bound to `127.0.0.1`, so other computers cannot reach it. Each run creates a new access key, and every request must carry it.
- Requests are also checked against the address and origin they come from, so a web page open in your browser cannot talk to the app. Responses are marked not to be cached or framed.
- The code in this repository contains no personal data. Phone and PC Bluetooth addresses, contacts, messages and logs are kept out of it. The `spike_*.py` scripts use placeholder addresses (`0x000000000000`) that you fill in yourself, and `.gitignore` excludes `app/data` and any personal icon.
- A second AI model reviewed the early code for security problems before it was published, and the valid findings were fixed. The later code (calls, notifications, file drop) has not had that review.
- A text is attempted exactly once and never retried, so a dropped connection cannot send it twice.
- The app asks before texting an international number, a premium-rate number or a short code.
- File drop is the one feature that opens a port to your network. It runs only while you switch it on, uses plain HTTP at a long random address, and turns itself off after 15 idle minutes. Use it on a network you trust. Windows Firewall may ask for permission the first time.

## What has been tested

Tested by one person on one PC with one iPhone in December 2026.

| Piece | State |
|---|---|
| Send and receive texts | Working |
| Contacts, photos, call history | Working |
| Outgoing call with two-way audio on the PC | Working |
| Incoming-call pop-up and Answer on PC | Working |
| Hide, unread counts, search, taskbar pin | Working |
| Mark as read on the phone | The phone accepts the command. The badge on the phone was not checked. |
| Mute, keypad and moving audio back to the phone during a call | Built, not yet tried on a live call |
| Scheduled send | Scheduling and cancelling work. No scheduled text has been left to fire. |
| Saved replies, export, block, copy-code button, clipboard send, reply from a pop-up | Built, lightly tested or untested |
| `sms:` and `tel:` links | The app side works. The Windows "choose an app" step was not checked. |
| File drop | A full round trip passed from the PC. Not yet tried from a phone. |

Expect rough edges. Bug reports are welcome as GitHub issues.

## How it works

The iPhone offers a few standard Bluetooth services to a paired computer, and the app uses three of them.

- **Message Access Profile (MAP)** for sending texts, reading the inbox and marking messages read
- **Phone Book Access Profile (PBAP)** for contacts, photos and call history
- **Hands-Free Profile**, through the Windows calling interface (`Windows.ApplicationModel.Calls`), for dialing, answering and call audio

## Layout

- `install.bat`, `install.ps1` one-step installer and updater
- `app/launch.pyw` windowless launcher, tray icon, hotkeys, link handling
- `app/server.py` local web server, storage and API
- `app/phone.py` contacts, send, inbox, call history
- `app/obex.py` OBEX client used for messages and contacts
- `app/calls.py` call control
- `app/toast.py` Windows notifications
- `app/drop.py` file drop
- `app/static/index.html` the interface
- `app/data/` your contacts, messages and settings (created on first run, never committed)
- `spike_*.py` the numbered experiments that led here, kept for reference. Each needs your phone's Bluetooth address filled in where it says `0x000000000000`.

To use your own icon, put `icon.png` and `icon.ico` in `app/static`. They override the default and are excluded from git.

## License

No license has been chosen yet. Until one is added, you may read and run the code for yourself, and all other rights are reserved.
