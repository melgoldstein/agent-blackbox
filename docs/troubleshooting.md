# Troubleshooting

| Symptom | Resolution |
| --- | --- |
| `blackbox` not found | Activate the environment where you installed the package; `python -m agent_blackbox.cli` is equivalent. |
| Run not found | Use the same working directory or specify `blackbox --db path/to/traces.sqlite ...`. |
| No compatible workflow | Direct traces support playback. Name your code with `--workflow module:Class`, or register the exact workflow/version in your Python application before replaying. |
| Replay mismatch | Tool name or arguments changed before any answer was replaced. Inspect the response event. |
| `Blocked: after the change ...` | The fork wanted to call a function that is not named in `live`. This is normal when a model reads the replaced answer: name the model function in `live` in the workflow class. It protects tools that change something, so name a function only if a fork may really run it. |
| Replay is `diverged` | It used the saved answers but reached another checkpoint or decision. The workflow code changed, or it depends on something that is not recorded, such as the clock. Use `blackbox compare` to see the first difference. |
| Missing or unconsumed responses | A replay took a new branch or changed call order, or a fork never asked for the replaced answer. Record a new compatible execution. |
| `Event ... is error; only completed responses can be replayed` | A tool failed in the recorded run. The error is saved to read, but it cannot be given to your agent again. A fork that replaces an earlier answer can still work. |
| Redacted trace | Redaction removed required inputs. Playback remains available; secrets cannot be recovered. |
| Replacement validation error | Match the tool's response contract. The stock answer in the demo needs a whole number in `available`. |
| Event is `unstored` | The tool finished and your program got its answer, but the answer is not plain JSON. Return plain JSON values from the tool if you want to replay the run. |
| Run stays running | The process may have exited before completion. Inspect the last event; interrupted runs cannot replay. |
| Database locked | A writer held a transaction longer than 15 seconds. Close external SQLite editors or use a separate database. |
| `serve` stops because the address or port is already in use (`WinError 10048` on Windows) | Another program, perhaps an older `blackbox serve`, uses this port. Stop it, or run `blackbox serve --port 8766`. |
| Browser returns 403 | Open the loopback URL printed by the server. Cross-origin writes and unrecognized Host headers are rejected. |
| Optional provider request fails | Check your SDK installation, credentials, selected model, and provider account. Offline demo needs none of these. |

The UI uses native focusable controls, visible focus outlines, labelled editors, and status announcements. Keyboard users can Tab between controls and activate buttons with Enter/Space. Searching filters the stored event JSON; no query leaves the local server.
