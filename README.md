# DupGUI

Desktop application in Python 3 to find and manage duplicate files with a GUI.

## Main features

- Scan one or more paths (folders and/or drives)
- Filters: subfolders, symlinks, minimum size, extensions, glob exclusions
- Advanced compare mode: show duplicates across sources only
- Duplicate detection via hashing (blake2b/sha256/md5) with “quick” + “full” passes
- Choose the file to keep: automatic (rules, per-source priority) or manual
- Actions on duplicates (non-keep):
  - Quarantine (move to a dedicated folder + JSON log)
  - Delete: Recycle Bin on Windows / permanent delete on macOS+Linux (+ JSON log)
  - Replace with hardlinks to the keep file (same drive only) (+ JSON log)
- Export CSV report
- Export JSON report
- Undo moves from a JSON log
- Languages: Italiano, English, Español, Français, 中文

## Requirements

- Python 3.10+ (3.11+ recommended)
- Tkinter (usually included with Python on Windows/macOS; on some Linux distros it may require a separate package)

External dependencies: none (standard library only).

## Installation

### Windows

1. Install Python 3 from the official website.
2. Verify from PowerShell:

   ```powershell
   python --version
   ```

3. Open the project folder and run:

   ```powershell
   python main.py
   ```

### macOS / Linux

Run:

```bash
python3 main.py
```

If Tkinter is missing (Linux), install your system package (e.g. `python3-tk`).

## Usage

1. Start the app:
   - `python main.py`
2. Add sources:
   - “Add folder…” for a directory
   - “Add drive…” for a volume root (Windows)
3. Set optional filters:
   - **Extensions**: `jpg,png,mp4` (also accepts `;` and spaces, with or without dot)
   - **Exclude glob**: separate with `;` (e.g. `**/.git/**;**/node_modules/**`)
   - **Across sources only**: only show groups that include files from multiple sources
4. Start scanning with “Start scan”.
5. Review duplicate groups:
   - Double-click a file in the list to mark it as “keep”
   - Or use “Auto-keep” to apply a rule to all groups
   - Use the group filter to quickly search by digest/path
   - Right-click a file to open it or open its folder
6. Run one of the actions:
   - “Quarantine duplicates…”: move non-keep files to a dedicated folder (with log)
   - “Delete duplicates”: Recycle Bin on Windows / permanent delete on macOS+Linux
   - “Hardlink duplicates”: replace non-keep files with hardlinks to keep (same drive only)
7. Export:
   - File menu → “Export report…”
   - File menu → “Export JSON report…”
8. Undo move:
   - File menu → “Undo move from log…” and select the JSON produced by quarantine

## Settings

Settings (currently only the language) are saved in:

- Windows/macOS/Linux: `~/.dupgui/settings.json`

## Important notes

- “Delete duplicates” sends files to the Recycle Bin on Windows; on macOS/Linux it removes files permanently.
- “Hardlink duplicates” only works if keep file and duplicates are on the same volume.
- If some files cannot be read due to permissions/errors, they may be skipped: check the report/log.

## Code structure

- GUI: `dupgui/ui.py`
- Duplicate engine: `dupgui/core.py`
- Models: `dupgui/model.py`
- Operations + log/undo: `dupgui/ops.py`
- I18n + settings: `dupgui/i18n.py`
- Entry point: `main.py`

## Test

Run:

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

## Package as EXE (Windows)

1. Install PyInstaller:

   ```powershell
   python -m pip install --upgrade pyinstaller
   ```

2. Generate the Windows icon (from `assets/icon.png` → `assets/icon.ico`):

   ```powershell
   python -m pip install --upgrade pillow
   python tools\make_icon.py
   ```

3. Build the executable (single-file, no console window):

   ```powershell
   python -m PyInstaller --noconfirm --clean --onefile --windowed --name DupGUI --icon assets\icon.ico main.py
   ```

4. Output location:
   - `dist\DupGUI.exe`
