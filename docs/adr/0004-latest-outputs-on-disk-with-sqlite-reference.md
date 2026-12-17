# Latest Outputs are files on disk, referenced from SQLite

This is a deliberate exception to [ADR 0001](0001-fetch-all-then-build-in-memory.md), which keeps Outputs in memory only. A Scheduled Run's Outputs have to survive restarts and stay downloadable until the next run succeeds. We write them as files in `OUTPUT_DIR` and keep only a reference to each (path, size, hash, Job) in SQLite.

We rejected two alternatives:

- **Storing the bytes in SQLite.** Files of hundreds of MB bloat the database, and the space isn't given back without VACUUM.
- **Keeping them in RAM.** They would be lost on restart, and they would take memory that the Ceiling measurements depend on.

To respect the limited disk, only one Latest Output per Definition per Output type is kept. A new one is written under a temporary name and swapped in only after the whole run succeeds. Manual Exports still never touch disk.
