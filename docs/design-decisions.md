# Design decisions

| Chosen | Instead of | Because | The price |
| --- | --- | --- | --- |
| Save each call before it runs and again after it | One write at the end | If the program dies, the last call is still there as `running`. A run never looks finished when it is not | About 11 ms per call, see below |
| Replay only workflow classes with a JSON state | Saving the state of any Python program | Another call order, argument or version stops with an error. It never gives a result that only looks right | You must write your agent as such a class |
| After a changed answer, run only the functions named in `live` | Running all later steps again | A fork never places a second order | A new call that is not named stops the fork |
| Remove secrets before saving | Encrypting them | A lost file does not hold the secrets that were found | A run with a hidden value cannot be replayed |
| One SQLite file on your computer | A server | No account, no upload, nothing to run | No sharing, no user accounts, no encryption |
| Compare the steps in order and by name | A claim about the cause | It says what differs, which can be checked | It does not say why, and it cannot line up two unrelated runs |

## LangGraph can also go back

LangGraph has [time travel](https://docs.langchain.com/oss/python/langgraph/use-time-travel): you change the state at a checkpoint and go on from there. Its documentation says that the later steps run again, with their model calls and API requests (read on 2026-12-28). If you use LangGraph and your later steps are safe to repeat, use that. This project is for the other case: later steps that must not happen twice. The two were not tested against each other.

## What saving twice costs

`python benchmarks/recording.py` compares the same small function with and without recording: 500 calls each, after 50 calls to warm up. The time to start a recorder is not included.

On 2026-12-28 the script ran five times with commit `70f12d3` and five times with the first version (commit `5f593ce`), in turn, on one Windows PC that other programs were using:

| Version | Median of each run |
| --- | --- |
| Commit `70f12d3` | 12.0, 12.4, 13.6, 15.5 and 19.8 ms |
| First version | 12.6, 14.1, 14.2, 14.5 and 14.8 ms |

There is no clear difference. Later commits changed the search for secrets, but not how a call is saved. Later on the same day the PC had less to do, and five runs of commit `20a73df` gave 10.5, 10.7, 10.7, 11.3 and 11.4 ms. The first of them is the [stored result](../benchmarks/windows-python312.json). In October the first version took 8.8 ms on Windows 10. The time depends on the disk, the virus scanner and the load. It was measured on Windows only. In async programs these writes block the event loop, so other tasks wait.

## Left out on purpose

A hosted service, user accounts, automatic hooks into agent frameworks, a sandbox, and repair of runs that stopped half-way. An export to OpenTelemetry would fit, but it is not built.
