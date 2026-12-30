# kumanda

Control the AI coding agents on your Windows PC from your Android phone.

Start a session, send a prompt, watch the agent work and approve or reject each tool call from wherever you are. kumanda uses the agent CLIs and accounts you already have on your PC.

**Supported agents:** Claude Code, Codex, Gemini CLI and Antigravity CLI (`agy`)

## What you can do

- **See it at a glance:** the home screen shows what waits for you, what is working and what finished today.
- **Run sessions:** pick an agent, a model and a project folder, then follow messages and tool calls live.
- **Ready-made tasks:** start common jobs (run the tests, find bugs, explain the project) with one tap, and add your own.
- **Talk instead of typing:** dictate a request and have the answer read aloud, using the phone's own speech services. Approvals are always a tap, never voice.
- **Follow Claude on the PC:** read Claude Code conversations from your allowed folders live, and continue one from the phone. Continuing makes a copy; the conversation on the PC stays as it is.
- **Approve from your phone:** see in plain words what is asked, with the command or a colored diff, then approve, reject with a note, or reject and stop.
- **Choose how much to approve:** ask for everything, auto-approve edits, or auto-approve all for a limited time.
- **Review changes:** browse uncommitted changes, commits and diffs. With file writing turned on at the PC you can also commit chosen files; nothing is pushed. Projects with commit hooks have to be committed on the PC.
- **Separate copies:** let an agent work in its own git worktree so it does not mix with other work.
- **Files:** browse, read, search and download files inside `allowed_roots` by default. Editing, creating, uploading and deleting are off until you turn them on at the PC, and deletes go to the Recycle Bin.
- **Terminal:** open a real PowerShell tab from your phone (Android 11+). It is off until turned on at the PC and paired with its own key, and asks for fingerprint or screen lock again after 10 idle minutes.
- **Proven-done check:** after a completed turn that changes files or runs commands, the bridge runs your project's own test command and shows the result in the session (with a re-run action in the menu).
- **Background notifications:** an Android foreground service keeps the connection open and notifies you about approvals, finished turns, agent errors and failed checks.
- **Desktop app:** a tray icon to start and stop the bridge, show the pairing QR, choose folders and turn the file and terminal switches on or off.
- **Island programs:** a program on the PC can connect to the bridge to show sessions and answer approvals ([guide, Turkish](bridge/ADA.md)). kumanda does not include one yet.
- **Connect from anywhere:** use Tailscale over TLS, or a USB cable at your desk.
- **Open on PC:** open the project in VS Code, Antigravity IDE or Cursor.

## How it works

```
Android app  <-- WebSocket -->  bridge on your PC  <-->  agent CLIs
```

| Folder | What it is |
|---|---|
| [`bridge/`](bridge/) | Python service that runs on Windows and talks to the agents |
| [`app/`](app/) | Flutter app for Android |

## Getting started

You need Windows 10 or 11, Python 3.11+, Flutter 3.44+, an Android 7.0+ phone and at least one supported agent that is installed and signed in.

**1. Install the bridge**

```powershell
git clone https://github.com/erenbezgin/kumanda.git
cd kumanda\bridge
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy config.example.toml config.toml
```

**2. Choose the folders agents may start in**

Edit `config.toml`. No session can start while this list is empty.

```toml
allowed_roots = ["C:/Users/you/projects"]
```

**3. Start the bridge**

```powershell
.venv\Scripts\python -m kumanda_bridge
```

It prints a QR code for pairing.

**4. Install the app**

Connect your phone with USB debugging on, then run this in a second terminal from the `kumanda` folder:

```powershell
adb reverse tcp:8765 tcp:8765
cd app
flutter pub get
flutter run
```

Scan the QR code in the app and start a session.

For access away from your desk, follow the Tailscale steps in the [bridge guide](bridge/README.md).

## Security

- The bridge listens only on `127.0.0.1` by default.
- Every connection needs a random 256-bit token.
- Approvals you don't answer are rejected after 10 minutes by default.
- `allowed_roots` limits where a session starts. It is **not** a sandbox: what an agent can reach after that depends on its own permission rules.
- **Files:** read-only by default inside `allowed_roots`. Writing, uploading and deleting stay off until turned on at the PC, work only over loopback/Tailscale (and never when the bridge runs elevated), and send deletes to the Recycle Bin. Secret files (`.env`, keys, credentials), `.git` internals and bridge files stay blocked.
- **Terminal:** off until turned on at the PC and paired with its own key. It needs fingerprint or screen lock on the phone (asked again after 10 idle minutes, 60 s in the background or screen off) and requires Android 11+. It is a real PowerShell that is **not** limited to `allowed_roots` and can do anything your Windows account can, even while the PC is locked.
- **Proven-done check:** runs only the test command you set at the PC. An agent cannot change that command through the protocol, **but it can change the test files the command runs**. Output is bounded and never logged, and `KUMANDA_*` environment variables are stripped.

Never share the QR code or the token. Read the [bridge guide](bridge/README.md) before you open the bridge to a network.

## Current limits

- Background notifications use an Android foreground service instead of push (FCM); exempting the app from battery optimization helps keep the connection alive.
- The phone terminal needs Android 11 or newer.
- The app is in Turkish and English. The desktop app, messages that come from the bridge and the detailed guides are in Turkish.
- The app pairs with one PC at a time.

## Documentation

- [Bridge guide](bridge/README.md) (Turkish)
- [App guide](app/README.md) (Turkish)
- [Protocol](bridge/SCHEMA.md)
