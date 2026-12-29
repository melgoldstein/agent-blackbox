# What the tool protects, and what it does not

This is a tool for your own computer. It saves what goes into your tools and what comes out, so treat every recording as private. It is not a sandbox, not an encrypted store, and not proof of what happened.

## Who and what must be trusted

| Part | What the tool assumes | What you must do |
| --- | --- | --- |
| Your tools, your workflow class, the functions in `live`, and `--workflow` | It is your own code. It runs with all your rights | Run code that you do not control in a separate process or container, without passwords and network |
| The SQLite file | Its owner may read and change it. It is not encrypted | Protect the file and its backups. Never commit it |
| The web page | Only you use this computer | Do not put it behind a public proxy. It has no password |
| An exported run | It is data, never code | Check size and content before another program uses it |

## Replay and forks

An offline replay calls no function through `Recorder.call`, `acall` or `model`. A fork calls only the functions named in `live`. These functions really run, also from the web page, so leave out every tool that changes something. Your workflow class is normal Python: nothing stops it if it opens a file or a website itself.

## The web page

The server listens on this computer only (127.0.0.1). It checks the Host header and, for every write, the Origin header. A website that you visit can therefore not read your runs or start a fork. Recorded text is shown as text, never as HTML. A test searches the page script for commands that write HTML. No test runs the script in a browser.

Another program on the same computer can set these headers itself. It can read all runs and start forks. Stop the server when you do not need it.

## Changed files

The tool refuses a file with an unknown schema version. It does not notice if somebody edits a saved answer. If you need proof, copy the exports to storage that cannot be changed.

Do not point `--db` at the SQLite file of another program. The tool adds its tables to it and changes two settings of the file (`journal_mode` and `user_version`).

## What is hidden, and what is not

Secrets are replaced with `[REDACTED]` before anything is saved. The real values still reach your tools and stay in memory. The change cannot be undone, so a run with a hidden value can be read, but not replayed.

The recorder cleans run names, event names, arguments, answers, checkpoints, decisions, error messages and dictionary keys.

- **By name:** the value of any name that ends in `token`, `secret`, `password`, `passwd`, `passphrase`, `api key`, `private key`, `access key`, `secret key`, `signing key`, `encryption key`, `credentials`, `authorization` or `cookie`. Upper and lower case, `-` and `_` make no difference, so `x-api-key` and `apiKey` both count. Add your own names with `Redactor(keys=(...))`.
- **By name inside text:** the same names in JSON inside a string, in cut or quoted JSON, in Python dictionaries, in URLs and in text such as `DB_PASSWORD=...`, `password: ...`, `config["password"] = ...` or `**Password:** ...`.
- **How much text is hidden:** a value in quotes ends at the closing quote, but only if a comma, a closing bracket or the end of the line follows. A value in a URL ends at `&`. If name and value stand in quotes together (`"password: ..."`), it ends at that quote. After an open `[` or `{`, everything is hidden. In all other cases the rest of the line is hidden, because `api_key: str = "..."` holds the secret at its end. If the value starts below the name, or its line ends with `|`, `>`, `\` or an open bracket, the lines below it that are indented more are hidden too. So more is hidden than needed, above all in source code.
- **By shape:** `Bearer ...`, `user:password@` in a URL, private key blocks, web tokens (`eyJ...`) and keys that start with `sk-`, `sk_live_`, `rk_live_`, `ghp_` and the other GitHub prefixes, `glpat-`, `AKIA`, `ASIA`, `AIza`, `xapp-`, or `xox`, one letter and `-` (as in `xoxb-`).
- **By value:** the exact texts in `Redactor(secrets=(...))`.

It does not find a secret under another name (`pwd`, `passwords`, `password1`, `session_id`, `auth`), in a sentence ("my password is ..."), after a space (`--password ...`), after a comma (`setenv("PASSWORD", "...")`), after another sign (`+=`, `?=`), in a table, in a `{"name": "password", "value": "..."}` pair, in XML, in a URL path, or in encoded text (Base64, `%7B`). A value without quotes that goes on in the next line is hidden only in the cases above. Use `keys` and `secrets` for what your application needs.
