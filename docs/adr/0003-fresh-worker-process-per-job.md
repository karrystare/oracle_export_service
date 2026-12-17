# A fresh Worker process for every Job

Each Job runs in a new child process that exits when the Job ends. Pool processes are not reused.

There are two reasons:

- Python doesn't reliably hand freed memory back to the OS. A reused process would carry the previous Job's memory into the next Job's Peak Memory, which would corrupt Ramp Test measurements.
- A Job that runs out of memory, or is killed at its Memory Cap, takes only its own process down. The web service and the Job Log survive.

Starting a process per Job takes about a second. That's negligible next to exports that take minutes. The Worker Limit (at most 32) caps how many run at once.
