# Changelog

## Unreleased

New:

- `blackbox demo` records a small tool-calling agent: three model calls, one look-up and one order. The model is a fixed script. The old one-step example is still there, so its recordings can be replayed.
- A fork can go on through an agent loop. A workflow class names the functions that may run in `live`, or Python code passes them to `execute`. All other new calls are blocked. Saved answers that the new path does not need are left out.
- `--workflow module:Class` loads your own workflow for `replay`, `fork` and `serve`.
- A message such as `Blocked` stays in view on the web page. Before, it stood at the top, out of sight of the button.
- The box for the replacement on the web page starts with the saved answer of the chosen event.
- `compare` pairs steps of the same name from the start and from the end. If one run is shorter, its last decision still stands next to the old one.

- Shorter README, and two new pages: design decisions and threat model. The recording time was measured again. Two pictures of the old web page are gone.

Repairs of faults in 0.1.0:

- A tool that finished is never reported as failed. If its answer cannot be stored, the event is `unstored`. `acall` also takes a normal function.
- A refused call stops a replay or fork, also if the agent catches the error and goes on.
- Arguments and checkpoints with number keys are refused, because JSON would change the keys to text.
- More secret names are hidden, also inside text, source code, YAML, JSON strings, error messages, URLs and dictionary keys. Without clean quotes, the rest of the line is hidden.
- Replays and forks keep the redaction rules of the recorded run.
- A replay starts with the values of the recorded run. If it reaches another outcome, its status is `diverged`, and `replay --check` ends with exit code 1.
- `compare` sees that `1`, `1.0` and `true` are different values.
- The command line ends with exit code 2 if your code crashes or the file is no database. Before, it was 1.
- On Windows, a second `blackbox serve` on a used port stops with an error. Before, both ran and the browser showed the first one.
- The server reads a request before it refuses it. Before, Windows sometimes lost the answer.
- Programs that start together in a new folder no longer fail with "database is locked".
- A run with raw token usage from a provider can be opened again.
- A tool can have an argument called `name`.

Recordings made with 0.1.0 can still be read. Version 0.1.0 cannot read new recordings, because runs have new fields.

## 0.1.0 (October 2026)

- Explicit sync/async recording with nested spans, redaction, and SQLite transactions.
- Versioned checkpoint workflow interface, offline response replay, and controlled forks.
- Local debugger with waterfall, event search, response editing, and structural comparison.
- Reproducible inventory demo, optional text-only OpenAI adapter, and measured recording overhead.
