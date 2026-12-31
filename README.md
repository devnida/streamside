# streamside

[![Release](https://img.shields.io/github/v/release/devnida/streamside)](https://github.com/devnida/streamside/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](https://www.python.org)
[![Platform: Linux | macOS](https://img.shields.io/badge/platform-Linux%20%7C%20macOS-informational.svg)](#requirements)

Watch a Twitch stream and its chat side by side in **one lightweight native window**,
without watching ads.

![streamside showing a Twitch stream with its chat alongside](docs/screenshot.png)

Video is played by [mpv](https://mpv.io) (embedded through libmpv, with hardware
decoding), the stream is fetched by [streamlink](https://streamlink.github.io),
and the chat is a native Qt view connected straight to Twitch IRC. Resize the
window and both video and chat resize together; drag the divider to change the
split.

Compared to watching in a browser tab, CPU usage drops sharply, to
roughly the cost of mpv alone.

## Features

- **No ads**: Twitch ads are never shown. While one is running the video stays
  black, with a notice saying how long it can last, then the stream starts
- Video and chat in a single window, resized together (adjustable divider)
- Rewind what you have already watched and jump back to live (kept in memory,
  up to about 500 MB: roughly ten minutes at 1080p60)
- Hardware-accelerated decoding (`hwdec=auto-safe`: NVDEC, VA-API, VideoToolbox, …)
- Twitch, 7TV, BTTV and FFZ emotes, animated included (global and per channel)
- Twitch badges (moderator, VIP, subscriber, …), with known bots marked;
  hover a badge or emote for its name
- Read-only chat out of the box; send messages when logged in
- Mentions of your name highlighted, clickable links
- Remembers channel, quality, volume, window size and divider position

## Requirements

- Linux (Wayland or X11) or macOS
- Python 3.10+
- `mpv` / `libmpv` (e.g. `pacman -S mpv`, `apt install libmpv2`, `brew install mpv`)
- PySide6, python-mpv and streamlink (installed automatically by pip)

## Install

### Arch Linux / CachyOS / Manjaro

Build a native package from the included PKGBUILD:

```sh
git clone https://github.com/devnida/streamside
cd streamside/packaging/aur
makepkg -si
```

### macOS

Build `streamside.app` (mpv, streamlink and Python are bundled inside it):

```sh
brew install mpv
git clone https://github.com/devnida/streamside
cd streamside
packaging/macos/build.sh
```

Then drag `dist/streamside.app` to Applications.

### From source

```sh
git clone https://github.com/devnida/streamside
cd streamside
python -m venv .venv
.venv/bin/pip install -e .
.venv/bin/streamside xqc
```

On Arch-based distros you can reuse the system packages:
`pacman -S pyside6 streamlink mpv`, then create the venv with
`--system-site-packages`.

Optional desktop entry: copy `packaging/streamside.desktop` to
`~/.local/share/applications/` and make sure `streamside` is on your `PATH`.

## Usage

```sh
streamside                 # reopens the last channel
streamside xqc             # channel name…
streamside https://twitch.tv/xqc -q 480p   # …or link, with a quality
```

| Key / mouse            | Action                       |
|------------------------|------------------------------|
| Mouse wheel, `↑` `↓`, `9` `0` | Volume |
| `m`                    | Mute                         |
| `Space`                | Pause                        |
| `←` `→`                | Back / forward 10 seconds    |
| Move the mouse         | Show the control bar (seek, LIVE, volume) |
| `f`, `F11`, double-click | Fullscreen                 |
| `Esc`                  | Leave fullscreen             |
| `c`                    | Show / hide chat             |
| `Ctrl+L`               | Jump to the channel box      |
| `Ctrl+Q`               | Quit                         |

On macOS use `Cmd` instead of `Ctrl`. Click the video first so it has keyboard
focus.

## Chat login

Without a login the chat is read-only. streamside looks for an account in
this order:

1. Environment variables `STREAMSIDE_USER` and `STREAMSIDE_TOKEN`
2. `~/.config/streamside/account.json`:
   ```json
   { "username": "yourname", "token": "your-oauth-token" }
   ```
3. An existing [Chatterino](https://chatterino.com) login (native or Flatpak),
   read from Chatterino's settings file on your machine

The token needs the `chat:read` and `chat:edit` scopes. It is only sent to
Twitch's chat server.

## Limitations

- No replies or moderation tools (yet)
- No Windows version

## License

MIT
