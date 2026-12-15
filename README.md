# Smart File Organizer

A desktop file organization utility built with **Python** and **pywebview**, featuring a dark glassmorphism UI, dry-run preview, Quick Look file inspection, duplicate detection, custom keyword rules, real-time folder monitoring and multi-batch undo.

## Features

- **Three sorting modes**: by file type, by modified date (`YYYY-MM`), by file size.
- **Dry-Run safe preview**: inspect target folders, file sizes and rename conflicts before anything moves.
- **Conflicts never overwrite**: an existing destination file causes the new one to be renamed `name (1).ext`.
- **Custom keyword rules**: filenames matching a keyword go to a folder you choose, ahead of the default categories.
- **Quick Look**: preview images and text files inside the app, or open them with the system default program.
- **Duplicate detection**: size grouping plus MD5 comparison; unwanted copies go to the system Trash, never deleted outright.
- **Real-time monitoring**: watch a folder in the background and organize new files once their size has been stable for 2 seconds.
- **Multi-batch undo**: keep the last 10 organization batches, restore any of them, and clean up the empty folders created along the way.
- **Eight UI languages**: English, Simplified Chinese, Traditional Chinese, French, Japanese, Korean, Spanish, German.

## Getting Started

```bash
git clone https://github.com/lengyuan1/smart-file-organizer.git
cd smart-file-organizer
py -3.14 -m pip install -r requirements.txt
py -3.14 main.py
```

## Build and code signing

`build.py` runs the whole chain in one command: PyInstaller build → Authenticode signing → signature verification.

```bash
py -3.14 build.py                     # build; signs automatically when a certificate is configured
py -3.14 build.py --self-sign         # build + create/reuse a self-signed certificate and sign (local/testing)
py -3.14 build.py --no-sign           # build only
py -3.14 build.py --pfx cert.pfx --pfx-password SECRET   # sign with a purchased OV/EV certificate exported as pfx
py -3.14 build.py --thumbprint <thumbprint>              # sign with a certificate from the certificate store
py -3.14 build.py --skip-build --exe dist\SmartFileOrganizer.exe   # sign an existing executable
```

Environment variables can replace the flags: `SFO_SIGNTOOL`, `SFO_PFX_PATH`, `SFO_PFX_PASSWORD`, `SFO_CERT_THUMBPRINT`, `SFO_CERT_SUBJECT`, `SFO_TIMESTAMP_URL`.

Notes:

- Every signature carries an RFC 3161 timestamp (DigiCert by default), so signed files stay valid after the certificate expires.
- `--self-sign` writes to `signing/` (git-ignored): `dev-self-signed.pfx` contains the private key — **never distribute it**; `dev-self-signed.cer` is the public certificate recipients can install into "Trusted Root Certification Authorities".
- A self-signed certificate does not remove the SmartScreen "Windows protected your PC" prompt. Only a commercial OV certificate, plus publisher reputation built up release after release, reduces it (EV certificates lost their instant-trust behaviour in 2024).
- Signing needs `signtool.exe` from the Windows SDK; the script looks for it under `Program Files (x86)\Windows Kits` automatically. On macOS use `codesign` instead.

## Behaviour

- Only files in the **top level** of the selected folder are organized; subfolders are not traversed.
- Hidden files, system files (`desktop.ini`, `Thumbs.db`, …), in-progress downloads (`.crdownload`, `.part`, `.tmp`, `.download`, `.partial`) and symlinks are skipped automatically.
- Undo history keeps the last 10 batches. When restoring, a file whose original location is occupied is skipped rather than overwritten.

## Project layout

```
main.py            pywebview entry point and the JS/Python bridge API
organizer.py       scanning, classification, conflict handling, execution, dedupe, undo, folder monitoring
config.py          category map, thresholds, filter rules, path constants
i18n.py            UI strings and folder names for eight languages
build.py           build + sign + verify
web/index.html     single-file frontend, no external dependencies, works offline
test_organizer.py  end-to-end unit tests
```

## Tests

```bash
py -3.14 -m unittest test_organizer -v
```

Covers scan preview, safety filtering, conflict renaming, date/size classification, real-time monitoring, and multilingual folder naming plus undo.

## Data files

Settings and logs live under `.smart_file_organizer/` in the user's home directory: `history.json` (organization records), `rules.json` (custom rules), `settings.json` (language preference).
