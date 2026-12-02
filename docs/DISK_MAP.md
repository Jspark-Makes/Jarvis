# Disk Map

## What it is

Disk Map visualizes the indexed contents of a drive and pairs that snapshot with
the operating system's live capacity/free-space readings. It is read-only unless
the user explicitly confirms one of the fixed cleanup actions.

## How to open it

Say “disk map”, “show storage”, or “what is taking up my drive”. The model opens
the Disk Map HUD panel; its SCAN/REFRESH control starts a background scan.
“Show the biggest files” and “where did my space go” also open the panel and
return cached results. The internal panel id is `diskmap`, and the tool name is
`disk_map`. The default is `C:\` on Windows and the user's home directory on
macOS/Linux.

## What the screen shows

- **Indexed:** bytes represented by the current cached tree.
- **Files / folders:** indexed entry counts.
- **Free:** the volume's live free-space reading.
- **Capacity gauge:** live volume usage, based on volume capacity minus free
  space; it is not inferred from the subset represented in the index.
- **Allocation treemap:** rectangles are sized proportionally to indexed bytes.
  Select a directory rectangle to drill into the cached directory; use **UP**
  to return. Select a file rectangle to reveal it in the system file manager.
- **File types:** indexed file count and total bytes grouped by extension, with
  relative size bars.
- **Largest 50:** the fifty largest indexed files; selecting a row reveals it.
- **Footer/status:** scan timestamp, totals, and whether the displayed tree is
  partial or refreshing.

The panel is exposed through the NEO dashboard and floating companion
(`jarvis/ui/dynamicbar/dashboard.html`, `companion.html`) and their local
Qt/Python bridge. Disk indexing runs in the existing backend and
does not block the interface thread while scanning.

## How data is produced

`core.disk_index.scan()` recursively reads the requested existing directory,
skips `pagefile.sys`, `hiberfil.sys`, `swapfile.sys`, `$Recycle.Bin`, and
`System Volume Information`, and avoids following directory symlinks/reparse
points. It counts hard-linked files once by `(st_dev, st_ino)`. Unreadable
entries are skipped and logged at DEBUG; a canceled or interrupted scan returns
a partial tree.

Cache files live under `~/.jarvis/disk_index/<drive>.json`. A cache younger than
one hour is served directly. A stale or absent cache is returned immediately
while a daemon worker refreshes it; the HUD receives a callback when fresh data
is ready. Cache writes use a temporary sibling file, flush it, and atomically
replace the prior cache. A malformed cache is logged, removed, and rebuilt.

## Voice tools

The `disk_map` tool accepts the following `action` values:

| Action | Arguments | Result |
|---|---|---|
| `open` | `drive` | Opens the panel and pushes cached/initial data. |
| `scan` | `drive`, optional `force` | Starts a background scan when needed; returns `cached`, `scanning`, or an error string. |
| `refresh` | `drive` | Forces an asynchronous refresh. |
| `summary` | `drive` | JSON object with drive, indexed size/counts, capacity, free bytes, usage percentage, scan time, and partial status. |
| `largest` | `drive`, `n`, `min_size_mb` | List of indexed files sorted by descending size. |
| `types` / `by_type` | `drive`, `top` | Extension-keyed object containing file count and bytes. |
| `find` | `drive`, `pattern`, `limit` | Case-insensitive glob matches from the cache; does not rescan. |
| `reveal` / `open_folder` | `target` | Opens an allow-listed indexed path in the system file manager. |
| `clean` | `target` | Requests HUD confirmation for `temp`, `cache`, `logs`, or `thumbs`. |
| `empty_recycle_bin` | `drive` | Requests HUD confirmation before invoking the OS-specific empty operation. |

Errors are returned rather than raised to the tool caller. A cold index reports
partial/empty data while its first scan runs; it does not synchronously walk a
drive inside a tool/UI call.

## Safety

Read-only queries do not require confirmation. Reveal/open-folder paths must
exist and resolve inside the user's home, an available Windows drive, or the
specified POSIX roots. Paths containing `..` are refused.

Cleanup accepts only the fixed target names `temp`, `cache`, `logs`, and
`thumbs`; arbitrary user paths are not accepted. Every cleanup and recycle-bin
operation is parked behind `core.confirm.request()`, whose callback only runs
after a user accepts the HUD prompt. Immediately before deletion, the action
records the irreversible operation through `core.undo.register_irreversible()`;
it is recorded for audit and is not presented as undoable. On Linux, `/tmp` cleanup is further
restricted to entries owned by the current user and at least 24 hours old.
Cleanup is irreversible after confirmation; inspect the target and confirm
only when that is what the user requested.

## Failure modes

- **Corrupt cache:** warning is logged, corrupt file is removed, and a new
  background scan starts.
- **Missing/unmounted drive:** direct scans raise `FileNotFoundError`; tool
  operations return a clear error result. A drive that disappears during a
  scan yields a partial tree.
- **Permission errors:** the inaccessible entry is skipped and scanning
  continues.
- **Cache write failure:** the old cache remains in place; the temporary file
  is cleaned up where possible, and the error is logged.
- **Volume capacity unavailable:** indexed content can still be displayed; the
  free-space tile/gauge remain unavailable rather than guessed.

## Performance

No claim is made that a first scan of a particular drive will finish within a
fixed time: duration depends on drive type, file count, and access permissions.
The first scan runs on a daemon worker and the panel paints before it begins.
Subsequent opens within the one-hour cache TTL read the cached tree. The cache
stores the full recursive tree as JSON, so cache size and memory use scale with
the number of indexed entries. No one-hour soak or million-file benchmark has
been run as part of this change.

## Testing

Run the focused suite with:

```powershell
python -m unittest discover -s tests -p "test_disk*.py" -v
```

The tests cover nested scans, exclusions, hard-link de-duplication, cancellation,
cache round-trips and corruption, atomic-write failure, progress callbacks,
background stale refresh, query results, cleanup confirmation, path validation,
panel content, and treemap geometry. The treemap geometry test is skipped if
Node.js is unavailable. The HUD uses WebEngine rather than Qt Widgets, so
`pytest-qt` and a Qt golden-image test do not apply to this panel.

## Troubleshooting

- **Panel is empty:** wait for the scan status to clear; the first scan is
  asynchronous. Check JARVIS logs for `disk index` errors and confirm the
  selected drive exists.
- **Cache looks stale:** press **REFRESH** or say “refresh disk map”. The old
  snapshot stays visible while the background refresh runs.
- **Gauge looks wrong:** the gauge reports live volume usage (`capacity - free`);
  the treemap and INDEXED tile represent readable files from the cached scan.
  They can differ because of inaccessible files, excluded system files,
  hard-link de-duplication, and filesystem accounting.
