# Setting up Undertone on your own computer

This guide takes you from nothing to a working Undertone on **Windows**, **macOS** or **Linux**, with optional local AI (Claude Code, Ollama or LM Studio), a local music folder and your phone on the same Wi-Fi. Everything here stays on your computer; the security model is the same as in the README (loopback only, launch link, pairing codes for phones).

Undertone checks most of this for you: **Settings → AI provider → On this computer** shows each local AI tool as *Detected*, *Not running* or *Not installed*, with the exact fix and a copy button, and **Settings → Music sources → Local files → Check folder** tells you how many songs it can read.

---

## 1. Install Python and Undertone

You need Python 3.10 or newer.

**Windows**
1. Install Python from [python.org/downloads](https://www.python.org/downloads/) and tick *Add python.exe to PATH*.
2. Open *Terminal* (or PowerShell) and run:
   ```powershell
   py -m pip install --user pipx
   py -m pipx ensurepath
   ```
   Close and reopen the terminal.
3. Install Undertone:
   ```powershell
   pipx install "undertone[keyring,local] @ git+<this repository's URL>"
   ```

**macOS**
1. Install [Homebrew](https://brew.sh), then:
   ```bash
   brew install python pipx
   pipx ensurepath
   ```
2. Reopen the terminal and install Undertone:
   ```bash
   pipx install "undertone[keyring,local] @ git+<this repository's URL>"
   ```

**Linux** (Debian/Ubuntu; use your distribution's package manager elsewhere)
```bash
sudo apt install python3 pipx
pipx ensurepath
pipx install "undertone[keyring,local] @ git+<this repository's URL>"
```

The extras: `keyring` keeps keys in your OS keychain, `local` reads tags and embedded lyrics from music files. Add `lyrics` for YouTube Music lyrics (unofficial, off until you turn it on) and `apple` for Apple Music.

## 2. Start it

```bash
undertone web
```

The terminal prints a **launch link** (`http://127.0.0.1:8888/?token=…`) and opens it. That link signs your browser in. If the browser didn't open, copy the link from the terminal. The welcome wizard asks where your music is and walks you through each platform.

---

## 3. Local AI (optional, nothing leaves your computer)

Pick **one**. After installing, open **Settings → AI provider**: the *On this computer* panel should say *Detected*; press **Use …** to switch to it.

### Claude Code (no API key; uses your Claude subscription)

| | Windows | macOS | Linux |
|---|---|---|---|
| 1. Install Node.js 18+ | [nodejs.org](https://nodejs.org) installer | `brew install node` | `sudo apt install nodejs npm` (or [nodejs.org](https://nodejs.org)) |
| 2. Install Claude Code | `npm install -g @anthropic-ai/claude-code` | same | same (no `sudo`: set an npm prefix in your home if needed) |
| 3. Sign in once | run `claude` in a terminal and follow the sign-in | same | same |

Undertone checks the CLI with `claude --version` and `claude auth status --json` (no prompts; only the signed-in flag is kept, never your e-mail). Analysis with Claude Code works through the `/playlist` skill: export batches, let Claude Code analyse them, import (see the README, *Command line and Claude Code*).

### Ollama

1. Install: Windows and macOS from [ollama.com/download](https://ollama.com/download); Linux:
   ```bash
   curl -fsSL https://ollama.com/install.sh | sh
   ```
   (read the script first if you prefer, or use your distribution's package).
2. Start it: open the Ollama app (Windows/macOS), or run `ollama serve`.
3. Pull a model. A good small multilingual one for Arabic and English:
   ```bash
   ollama pull qwen3:8b
   ```
   Machines with 8 GB of RAM or less: try `qwen3:4b`.
4. Undertone talks to `http://127.0.0.1:11434/v1` by default.

### LM Studio

1. Install from [lmstudio.ai/download](https://lmstudio.ai/download) (Windows, macOS, Linux AppImage).
2. Download a model in the app (search for *Qwen3 8B*).
3. Open **Developer → Start server** (or run `lms server start`), and load the model (`lms load <model>`).
4. Undertone talks to `http://127.0.0.1:1234/v1` by default. *Not running* means the server isn't started; *load a model* means it's running with nothing loaded.

**Changing the address.** Local servers on another machine of your network work too: set the provider's server URL in Settings. Undertone only accepts this computer's address for the Ollama and LM Studio presets, LAN addresses for local servers, and refuses cloud metadata and link-local addresses (see the README, *Server URLs and keys*).

**Hosted Undertone.** On a server, local AI tools must run on that server. A hosted Undertone never looks for them on your computer and never probes your network; it says so in Settings.

---

## 4. A local music folder (optional)

1. Settings → Music sources → **Local files**.
2. Enter the folder's **full path**, or press the suggested *Use …/Music* button:
   - Windows: `C:\Users\<you>\Music` (in File Explorer, right-click the folder → *Copy as path*, then remove the quotes);
   - macOS: `/Users/<you>/Music` (in Finder, hold Option and choose *Copy … as Pathname*);
   - Linux: `/home/<you>/Music`.
3. Press **Check folder**. You see how many songs Undertone can read (by type), how many `.lrc` lyrics files there are, files in formats it can't read, and subfolders it can't open.
4. **Save**, then **Scan now**. Later, **Rescan** picks up new files.

Supported: MP3, FLAC, M4A/AAC/ALAC, OGG/Opus, WAV, WMA, AIFF. With the `local` extra, titles, artists, albums, ISRCs and embedded lyrics come from tags; otherwise `Artist - Title.ext` file names are used. A `Song.lrc` next to `Song.mp3` gives synced lyrics.

Problems:
- *That folder doesn't exist*: the path must exist on the computer running Undertone (not on your phone).
- *Undertone can't open that folder*: check permissions. macOS may ask to allow the terminal to access the Music folder (System Settings → Privacy & Security → Files and Folders).
- Network drives work if they're mounted with a path.

---

## 5. Your phone on the same Wi-Fi (optional)

1. Start Undertone in LAN mode:
   ```bash
   undertone web --lan
   ```
   Windows may ask to allow Python through the firewall: allow it for **Private** networks only.
2. On the computer, open **Settings → Phone**. You see a QR code, the address and a pairing code.
3. On the phone (same Wi-Fi): scan the QR code with the camera, or type the address.
4. Enter the pairing code. Codes are single-use and expire after 5 minutes; *New code* makes another one.
5. Optional: *Add to Home screen* installs Undertone like an app.

Platform sign-ins (Spotify, YouTube, TIDAL) happen on the computer, because their redirect address is `127.0.0.1`. For HTTPS on your LAN see the README, *Using it on your phone*.

---

## 6. Check everything

- **Status** shows lyrics and analysis coverage and the background jobs.
- **Settings → AI provider** shows what's detected; *Test connection* re-checks one tool.
- Something odd? The terminal running `undertone web` logs errors (never keys or lyrics).
