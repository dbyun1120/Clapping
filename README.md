# Clap Launcher

A Windows desktop launcher that listens for a double clap, opens a preset group of Chrome pages, starts background audio, and arranges the new windows across a two-monitor workspace.

## What It Does

- Detects a double clap from the default microphone.
- Opens the configured Chrome URLs in separate windows.
- Places windows into left and right monitor slots.
- Starts a configured local audio file in the background.
- Runs once per session after the first double clap, then keeps listening without relaunching.

## Requirements

- Windows
- Python 3
- Two monitors
- Google Chrome
- A working microphone

Python packages:

```bash
pip install numpy sounddevice
```

## Usage

Update the `TARGETS` list in `clap_launcher.py` with the pages, files, or apps you want to launch. Then run:

```bash
python clap_launcher.py
```

Press `Ctrl + C` in the terminal to stop the listener.

## Notes

This project uses Windows APIs through `ctypes`, so it is intended for Windows only.
