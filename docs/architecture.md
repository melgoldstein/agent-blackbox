# Architecture and execution contracts

```mermaid
flowchart LR
    Application --> Recorder
    Recorder --> Redactor
    Redactor --> SQLite[(SQLite WAL)]
    SQLite --> Playback[CLI and browser playback]
    SQLite --> RecordedIO
    Checkpoint --> Workflow[Versioned workflow]
    Replacement[Optional replacement response] --> RecordedIO
    RecordedIO --> Workflow
    Workflow --> Child[Child run]
    Child --> Compare[Ordered event comparison]
```

## Durability before throughput

Each event start commits before its callback executes. Completion is a second transaction. A process death leaves a `running` event and run that remain inspectable; it never fabricates a successful outcome. SQLite rolls back uncommitted writes. Connections are short-lived and close explicitly; writers serialize through SQLite with a 15-second busy timeout. This simplifies ownership across threads. [What it costs](design-decisions.md#what-saving-twice-costs) is measured.

There is no recovery daemon. A permanently interrupted run remains marked `running` until an external operator handles it; replay refuses that run. A storage error before a call stops the call. A storage error after a call is written to the program's log and never raised, because the tool has already acted: raising would look like a failed tool, and a caller that retries would act twice. Such an event stays `running`. An answer that JSON cannot give back exactly (a date, `NaN`, a dictionary with number keys) is returned to the caller and its event is marked `unstored`; that run cannot replay. The recorder cannot atomically commit an external tool side effect together with its local completion record.

## Ordering and concurrency

Event sequence numbers reflect start order within a recorder and are allocated under a lock. A ContextVar holds the current parent per async context. Child calls point to their parent sequence, even when concurrent calls interleave. Independent recorders have independent context variables and run IDs. Threads do not implicitly inherit the caller's context. Finish all tasks before closing their recorder.

Duration uses a monotonic clock, excludes the event-start and event-completion commits, and includes nested recording overhead for spans. Start time is Unix nanoseconds. The browser waterfall uses wall-clock starts, so clock corrections can distort relative placement; durations remain monotonic. JavaScript cannot represent every nanosecond of Unix timestamps exactly; the display is millisecond precision.

## Checkpoint contract

A workflow supplies a stable name, version, JSON initial state, and a `resume(state, io, recorder)` method. Checkpoints must contain all state required to resume before the next call. A fork copies the nearest preceding checkpoint into a new execution with parent-run lineage. It does not mutate the source or copy the earlier prefix into the child.

RecordedIO consumes responses in order, requiring identical tool names and sanitized arguments. It rejects failed responses, incompatible adapters, missing responses, and leftover responses. A fork substitutes exactly one selected response. After it, leftover responses are normal, because a new answer can make a later tool unnecessary. Local decision code executes again; later model/tool results come from the original trace.

The first refusal is final. Many agents catch the error of a tool and go on, and such a run would end with an invented decision. So every later call gets the same error, and the replay or fork ends with status `error`, also if the agent reached a decision.

In an agent loop the next model call reads the replaced answer, so its arguments are new and no saved answer fits. Without `live` the fork stops there with `Blocked`; it never invents a result. To go on, name the functions that may run. Write `live = {"model": function}` in the workflow class; the command line and the web page use it too. Python code can also pass `execute(store, run_id, (event, answer), live={...})`, which replaces the list of the class, so `live={}` runs nothing. After the replaced answer, each call follows three rules:

1. The same call (name and arguments) is in the recording: use the saved answer. Nothing runs, so a repeated write does not act again.
2. The name is in `live`: run that function. The new event has the origin `live`.
3. Anything else is blocked with an error.

A tool that writes is therefore never called unless you name it. A saved answer in rule 1 can be out of date for the new path, because nothing checks the outside world.

Two workflows are built in: the buying agent of the demo, and the one-step inventory example of version 0.1.0. Additional workflows can register in process, or the CLI loads one that the user names with `--workflow module:Class`. Plugin discovery and serialized executable code are deliberately absent: a recording never decides which code runs.

## Comparison

After an offline replay the engine runs this comparison itself. If anything differs, the replay is marked `diverged` instead of `ok`.

Comparison removes span envelopes and compares the remaining events in pairs, ignoring timing, origin labels, and generated IDs. Steps with the same kind and name are paired from the start, then from the end. The steps left between are paired in order. So a shorter fork shows its decision next to the old decision, and the order that never happened next to nothing. It reports changed names, kinds, arguments, results, statuses, and errors. Values are compared as JSON text, so `1`, `1.0` and `true` are three different values. For a direct parent/child fork it aligns the parent suffix using the child's stored fork_checkpoint sequence. This is an ordered structural diff, not causal attribution. Arbitrary branch alignment between unrelated runs is not implemented.

## Security

Replay is a promise between your code and this library, not a sandbox. [What the tool protects, and what it does not](threat-model.md) has the rules, and the list of secrets that are hidden.
