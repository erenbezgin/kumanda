# kumanda

Control the AI coding agents on your Windows PC from your Android phone.

Start a session, send a prompt, watch the agent work and approve or reject each tool call from wherever you are. kumanda uses the agent CLIs and accounts you already have on your PC.

**Supported agents:** Claude Code, Codex, Gemini CLI and Antigravity CLI (`agy`)

## What you can do

- **Run sessions:** pick an agent, a model and a project folder, then follow messages and tool calls live.
- **Approve from your phone:** see the command or a colored diff first, then approve, reject with a note, or reject and stop.
- **Choose how much to approve:** ask for everything, auto-approve edits, or auto-approve all for a limited time.
- **Review changes:** browse uncommitted changes, commits and diffs. This view is read-only.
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

Never share the QR code or the token. Read the [bridge guide](bridge/README.md) before you open the bridge to a network.

## Current limits

- No notifications while the app is in the background.
- The app's interface and the detailed guides are in Turkish.
- The app pairs with one PC at a time.

## Documentation

- [Bridge guide](bridge/README.md) (Turkish)
- [App guide](app/README.md) (Turkish)
- [Protocol](bridge/SCHEMA.md)
