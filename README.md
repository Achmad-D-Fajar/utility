# Utility

A modular, **100% local & offline** Windows desktop utility suite built with **C# (.NET 8 WPF)** + local Python engines — styled in a crisp retro Windows 95/98 theme system.

> **Take just one app, any custom combo, or all 7 apps + the Utility Desktop Widget.**  
> Every tool runs natively on your machine with zero uploads, zero watermarks, and zero file-size or daily limits.

---

## Included Apps

| App | Icon | What It Does | Python Requirements | Weight |
| --- | --- | --- | --- | --- |
| **Konvert** | `konvert.ico` | Universal offline converter (62+ formats, 1,900+ routes): Docs ↔ PDF, Images ↔ PDF/Merge, Image/Video/Audio conversion, Contact Sheet grids, Watch Folder | `requirements/konvert.txt` | Medium |
| **Grappost** | `grappost.ico` | Multi-platform media & post downloader (`yt-dlp` + `gallery-dl` + FFmpeg): low-res to 4K, clip/section trim, transcripts/subtitles (`.txt`/`.srt`), playlist ranges, 17+ platforms & 1,000+ generic sites | `requirements/grappost.txt` | Light |
| **BgDel** | `bgdel.ico` | Offline AI background remover (`rembg` + ONNX `BiRefNet`/`ISNet`/`U2Net` + PyMatting edge decontamination): sticker outline, soft drop shadow, touch-up brush + undo, transparent PNG clipboard copy | `requirements/bgdel.txt` | Heavy (ONNX models downloaded on demand) |
| **Kompress** | `kompress.ico` | Universal offline compressor: upload-limit presets (`LMS 2 MB`, `Discord 10 MB`, `WA 16 MB`, `Email 25 MB`, `Web 200 KB`), recursive folder compression, keep-if-smaller guard, before/after split preview, ZIP/TAR.XZ pack | `requirements/kompress.txt` | Light |
| **Edid** | `edid.ico` | Lightweight offline editor for video, audio, image & PDF: trim/split/chop, speed (`0.25x–4x`), reframe, overlay/mix/join, volume/fade/normalize, auto-remove silence, censor blur/pixelate, `.srt` burn-in, PDF sign/stamp & AES-256 lock/unlock, **Custom Slate / Pas Foto** (image/video/audio → PNG/JPG/MP4) | `requirements/edid.txt` | Light |
| **Extrak** | `extrak.ico` | Offline extractor: Windows OCR, dominant color palette, signature ink extraction (2-way handoff to **Edid**), QR/barcode reader (**Re-style → Kyuer**), PDF/Office assets & smart data, video keyframes, Faster-Whisper audio/video transcription | `requirements/extrak.txt` | Medium–Heavy (Whisper models on demand) |
| **Kyuer** | `kyuer.ico` | Offline customizable QR code studio: URL/Wi-Fi/vCard/WhatsApp/Email/Phone/SMS/Event/Geo, 7 dot styles, independent eye frame & pupil shapes/colors, solid & gradient fills, transparent BG, center logo cutout, label frames, true vector SVG / high-DPI PNG / PDF / WebP / JPG export, bulk CSV generation, live `zxing-cpp` offline scan check | `requirements/kyuer.txt` | Light |

### Plus the **Utility Desktop Widget** (optional / included with full suite)
- **Drop Anything** area that detects files/URLs and suggests the best action across your enabled apps.
- **Responsive layout** (switches between wide side-by-side and compact stacked views; **`Fit`** snaps neatly to the right edge of your desktop).
- **Pinned**, **Recent**, and **Flow** (1-click cross-app pipelines: `Sticker WebP`, `Pas Foto Red/Blue`, `Compact PDF`, `Sign PDF`, `Silence → 10 MB`).
- **`Ctrl+K` Quick Launcher** and user-scope **Windows Explorer right-click menu** (no admin required).

---

## Requirements (Windows 10/11)

- **.NET 8 SDK**: `winget install Microsoft.DotNet.SDK.8`
- **Python 3.10+**: `winget install Python.Python.3.12`

*(No global FFmpeg needed — `imageio-ffmpeg` bundles it automatically inside `.venv`.)*

---

## Quick Start — Pick What You Want

Clone the repo first:

```powershell
git clone https://github.com/Achmad-D-Fajar/utility.git
cd utility
```

### Option A: Interactive Setup (recommended)
```powershell
.\setup.ps1
```
Prompts you to choose `all` (full Utility suite + widget), a single app (`1–6`), or a comma-separated combo (e.g. `1,4,5`). It installs **only** the Python dependencies needed for what you picked, writes your local `apps.json`, builds `Utility.sln`, and creates the right Desktop/Start Menu shortcut.

### Option B: Install All 7 Apps + Utility Widget
```powershell
.\setup.ps1 -Apps all
```
Launch with `.\start.bat` or the **Utility** Desktop shortcut.

### Option C: Install Just One App (Standalone)
```powershell
.\setup.ps1 -Apps kyuer         # or: konvert, grappost, bgdel, kompress, edid, extrak
```
Runs as a dedicated single-app window with that app's own title, icon, shortcut (e.g. `Grappost.lnk`), and zero extra tabs/widget/tray overhead.

### Option D: Install a Custom Combo
```powershell
.\setup.ps1 -Apps konvert,kompress,edid -WithWidget
```

### Option E: Export a Minimal Standalone Copy
Want to copy **only** one app's backend + launcher into its own folder?
```powershell
.\scripts\export-app.ps1 -Apps grappost -OutDir .\dist\Grappost
```
Then inside `.\dist\Grappost`:
```powershell
.\setup.ps1 -Apps grappost -NoWidget
```

---

## Direct Launchers & CLI Flags

Even with the full suite installed, you can launch any single app directly using the batch files in `apps\`:

- `apps\Konvert.bat`
- `apps\Grappost.bat`
- `apps\BgDel.bat`
- `apps\Kompress.bat`
- `apps\Edid.bat`
- `apps\Extrak.bat`
- `apps\Kyuer.bat`

Supported `Utility.exe` flags:
- `--only <app>` — Launch just one app with its own icon, title, and single-instance mutex
- `--apps <a,b,c>` — Enable a specific subset of apps
- `--with-widget` / `--no-widget` — Force the desktop widget on or off
- `--widget-only` — Start quietly with just the desktop widget and tray icon
- `--tab <app>` — Start with a specific tab active
- `--drop <path>` / `--open <app> <path>` — Send a file straight to the widget or an app

---

## Manual Build & Tests

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt -r requirements\dev.txt
dotnet build Utility.sln --configuration Release
.\.venv\Scripts\pytest.exe tests\test_utility_cli.py -v
```

*(Optional: set `UTILITY_ROOT` environment variable if running `Utility.exe` from outside the repo folder.)*

---

## License

[MIT](LICENSE) © 2026 Achmad D Fajar
