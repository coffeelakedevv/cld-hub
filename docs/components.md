# Shared components: guide for app developers

CLD Hub installs programs, runtimes and models that several Lumina apps use (yt-dlp, FFmpeg, Deno,
speech engines, voice and AI models) into one shared folder. Each component is downloaded once and
shared by every app that needs it. This page explains how an app finds these components, how it asks
CLD Hub for a missing one, and what it must do while it uses one.

Apps must keep working without CLD Hub. If the registry file is missing or unreadable, the app falls
back to its own copy, as it does today.

## 1. Declare what the app needs (catalog)

In `catalog.json`, the app entry lists its components under `requires`. The admin panel has a
"Shared components" section for this.

```json
"requires": [
  { "component": "ffmpeg", "min": "7.1" },
  { "component": "audiocpp", "version": "0.9.5" },
  { "component": "trendyol-tts", "version": "2026-11-20", "optional": true,
    "reason": { "en": "Turkish voice", "tr": "Türkçe ses" } }
]
```

- `min`: the lowest acceptable version. Use this for programs. CLD Hub keeps them up to date: it
  updates FFmpeg when a new series comes out (9.0 → 9.1, not every daily rebuild), and it updates
  yt-dlp within hours of a new stable release.
- `version`: one exact version. Use this for models and runtimes, which the app was measured with.
  CLD Hub never replaces an exact version on its own; another version is installed only when an app
  asks for it.
- `variant`: optional, for a specific build (for example `portable` for older CPUs). If you leave it
  out, CLD Hub picks the first variant the CPU supports.
- `optional: true`: the user chooses whether to install it.
- Components whose license is non-commercial or must be accepted are never installed without asking
  the user, and should always be `optional`.

## 2. Find a component (registry file)

| System | Registry file | Default component folder |
|---|---|---|
| Windows | `%LOCALAPPDATA%\Lumina\components.json` | `%LOCALAPPDATA%\Lumina\Components\<id>\<version>\` |
| Linux | `$XDG_DATA_HOME/lumina/components.json` (default `~/.local/share/lumina/`) | `…/lumina/Components/<id>/<version>/` |

Only CLD Hub writes the registry file. It writes the whole file atomically, by writing a temporary
file and renaming it. Readers should:

1. read the whole file at once and close it immediately (do not keep it open);
2. ignore the file if `schema_version` is not a number they know (today `1`), or if the JSON is
   invalid, and fall back to their own copy;
3. pick a version that satisfies their own requirement. For exact versions, also compare the
   `sha256` of each file with the value built into the app, and do not use the file if it differs;
4. read the file again when it changes (compare its modification time), for example when a window
   gains focus or before starting a new job.

**Comparing versions.** To check `min`, compare versions the way CLD Hub does: take every run of digits
in the text as a number, in order, and compare the lists from left to right. `9.1-20261128` becomes
9, 1, 20261128 and `2026.11.23` becomes 2026, 11, 23. So `9.10` is newer than `9.1`, and `9.1-20261128`
satisfies `min` `9.1`. Exact versions (`version`) are compared as text.

```json
{
  "schema_version": 1,
  "updated_at": "2026-11-28T12:00:00+00:00",
  "last_checked": "2026-11-28T11:58:10+00:00",
  "hub": { "version": "1.0.0", "path": "C:\\Users\\…\\CLD Hub\\CLD Hub.exe" },
  "root": "C:\\Users\\…\\AppData\\Local\\Lumina\\Components",
  "components": {
    "ffmpeg": {
      "kind": "tool",
      "name": "FFmpeg",
      "license": { "name": "LGPL-3.0-or-later", "url": "https://ffmpeg.org/legal.html", "commercial": true },
      "current": "9.1-20261128",
      "versions": {
        "9.1-20261128": {
          "series": "9.1",
          "variant": "standard",
          "dir": "C:\\Users\\…\\Lumina\\Components\\ffmpeg\\9.1-20261128",
          "tools": { "ffmpeg": "ffmpeg.exe", "ffprobe": "ffprobe.exe" },
          "files": [
            { "path": "ffmpeg.exe", "sha256": "…", "size": 123 },
            { "path": "ffprobe.exe", "sha256": "…", "size": 123 }
          ],
          "sources": [
            { "url": "https://github.com/…/ffmpeg-n9.1-…-win64-lgpl-9.1.zip", "sha256": "…", "size": 178485301,
              "unpack": "zip" }
          ],
          "size": 201326592,
          "installed_at": "2026-11-28T12:00:00+00:00",
          "pinned_by": ["CLD-MK-01012027"]
        }
      }
    }
  }
}
```

| Field | Meaning |
|---|---|
| `current` | The newest installed version. Programs with a `min` requirement normally use this one. |
| `versions.<v>.dir` | Absolute folder. Program paths are `dir` + `tools[name]`. |
| `tools` | Program name → path relative to `dir`. FFmpeg and FFprobe are in the same folder, so `dir` can be passed to yt-dlp as `--ffmpeg-location`. |
| `files` | Plain files and program files, each with its SHA-256 and size. Models are listed here with the exact hash from the catalog. |
| `sources` | What was downloaded: address, SHA-256 and size of each file or archive. A runtime that comes as a zip can compare the archive's hash here. |
| `channel` | yt-dlp only: always `stable`. Apps that want nightly or master builds keep using their own copy. |
| `license.accepted` | `{ "by_user": true, "at": "…" }` if the user accepted the license in CLD Hub. |
| `pinned_by` | Apps that keep this version from being removed (installed apps and link requests). |
| `last_checked` | When CLD Hub last checked yt-dlp's official release. If this is old, the app may check by itself. |
| `hub.path` | CLD Hub's program. If it exists, CLD Hub is installed. |

## 3. While a component is in use

An app that uses a version keeps the lock file `<dir>/.cld-lock` open until it no longer needs that
version (create the file if it is missing):

- **Windows:** open it normally (without `FILE_SHARE_DELETE`). While any file in the folder is open,
  Windows refuses to rename the folder. CLD Hub tries to rename a folder before deleting or replacing
  it, and leaves it alone if that fails. A running `.exe` from the folder has the same effect.
- **Linux:** hold a shared lock on it (`flock(fd, LOCK_SH)`). CLD Hub tries an exclusive lock and
  leaves the folder alone if the lock is taken.

The lock is released automatically when the process exits, even if it crashes. Several windows of
the same app can hold it at the same time.

**Take the lock before you rely on the path.** CLD Hub may be removing a version while you read the
registry: it moves the folder away first and updates the registry file afterwards. On Windows it also
renames an idle folder for a moment to see whether it is in use. A path from the registry can
therefore be missing for a short time. Use this order:

1. read the registry and pick a version;
2. open `<dir>/.cld-lock` and take the lock. Create only this file, never the folder. If the folder is
   missing, the open fails;
3. check that the program or model file is still at its path;
4. if step 2 or 3 fails, close the lock, wait briefly (for example 300 ms) and start again from step 1.
   After a few failed attempts, use your own copy.

New versions are always installed into a new folder, so files in use never change. After an update,
switch to the new `current` when no job is running on the old version, and then close the lock on
the old version.

## 4. Ask CLD Hub (`cldhub://component/…`)

Open the link with the system (for example `os.startfile` or `xdg-open`). CLD Hub starts if it is
closed. Every value is URL-encoded.

| Link | What CLD Hub does |
|---|---|
| `cldhub://component/ffmpeg?app=CLD-MK-01012027&min=7.1` | Asks the user to install it (size and license shown) and remembers that this app uses it. |
| `cldhub://component/trendyol-tts?app=…&version=2026-11-20` | Same for an exact version. |
| `cldhub://component/audiocpp?app=…&version=0.9.5&variant=portable` | Same for a specific build. |
| `cldhub://component/yt-dlp?app=…&check=1` | Checks yt-dlp's official release now and remembers that this app uses it. If there is a newer one, it is installed without asking. If yt-dlp is not installed yet, CLD Hub asks the user to install it. See below. |
| `cldhub://component/voice?app=…&version=…&adopt=C%3A%5C…%5Cvoice.gguf` | Moves a model the app already downloaded into the shared folder without downloading it again. `adopt` is the model file, or a folder if the model has several files; in a folder, each file must be at the `path` the catalog gives it. This works only if the size and SHA-256 of every file match the catalog. The files are copied; the app deletes its own copy afterwards. Archives (zip/tar) cannot be adopted. |

Allowed characters in `app`, `version`, `min` and `variant`: letters, digits and `. _ + -`.

**When to use `check=1`.** Open this link only when the user asks for it, for example with a "Check for
updates" button, and not from a background timer. If CLD Hub is running and yt-dlp is installed, the
check stays in the background and CLD Hub does not come to the front. If CLD Hub is closed, the link
starts it and its window opens. A background check is not needed while CLD Hub is running: it checks
yt-dlp by itself every 6 hours. If `last_checked` is old, the app can check yt-dlp's release itself.

## 5. Platforms

Shared components exist on Windows and Linux (x64). On Android, apps cannot read each other's files,
so each app keeps managing its own.
