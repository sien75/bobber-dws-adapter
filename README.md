# bobber-dws-adapter

中文版：[README-zh.md](README-zh.md)

Generic DingTalk (`dws`) adapter CLI (`bobber-dws`) for [Bobber](https://github.com/sien75/Bobber) triggers and notifications.

Zero external Python dependencies (standard library only). Keeps all configuration and runtime state isolated per Bobber instance via `BOBBER_CONFIG_DIR` / `BOBBER_STATE_DIR`.

## Install

```bash
git clone https://github.com/sien75/bobber-dws-adapter.git
cd bobber-dws-adapter
pip3 install -e .
```

Verify:

```bash
bobber-dws --version
```

> Prerequisite: [`dws`](https://github.com/DingTalk-Real-AI/dws) CLI installed and authenticated on the host.

## Usage with Bobber

Register triggers on any Bobber instance after `bobber up <instance>`:

```bash
bobber trigger add dws-group  --type stream   --command "bobber-dws stream --kind group"  --instance <instance>
bobber trigger add dws-direct --type stream   --command "bobber-dws stream --kind direct" --instance <instance>
bobber trigger add minutes    --type interval --every 5m --command "bobber-dws minutes"     --instance <instance>
```

Bobber's trigger runner automatically injects `BOBBER_CONFIG_DIR` and `BOBBER_STATE_DIR`, so `bobber-dws` isolates config and dedupe state per instance with no hardcoded paths.

## Subcommands

### `bobber-dws stream`

Long-lived IM stream adapter wrapping `dws event +listen-im --kind <all-group|all-direct> -f ndjson`:

- **Deduplication**: file-locked `seen-message-ids.txt` in `state_dir`
- **Debounce & batching**: 5s per-group burst batching (`--debounce` to override; `direct`, `from_me`, and `mentions_me` bypass debounce immediately)
- **Group title resolution**: resolves and caches group titles in `chat-names.json`
- **Muted group filtering**: skips normal messages matching `muted-groups.json` (while still letting `direct`, `from_me`, and `mentions_me` through)
- **Automatic image download**: downloads `[图片消息](mediaId=...)` attachments via `dws chat +messages-resource-download` into `$BOBBER_STATE_DIR/media/YYYY-MM-DD/<hash>/` (with local cache reuse) and replaces markers with `[图片: <local_path>]`; disable with `--no-download-media` or `BOBBER_DWS_DOWNLOAD_MEDIA=0`
- **Sleep/bus watchdog & fallback polling**: detects macOS/Linux sleep jumps or dead `dws` bus and exits non-zero so Bobber restarts cleanly, plus a 20s `+recent-conversations` fallback poller
- When the IM listener exits with an error, the adapter runs `dws auth status --format json` so DWS can repair the current login before Bobber restarts the stream. Group and direct listeners share one check per minute per instance. If DWS explicitly requests login, the adapter logs instructions and attempts a local desktop notification on macOS or Linux at most once per hour while the problem persists. Sign in with `dws auth login` if prompted. The adapter never initiates interactive login.
- **Bobber envelope output**: emits single-line `{"content": "...", "summary": "..."}` JSON to `stdout`

### `bobber-dws minutes`

Incremental DingTalk AI minutes poller wrapping `dws minutes +list-all --format json`:

- Tracks seen meeting UUIDs in `state/.minutes-seen`
- Prints new minutes to `stdout` only when unseen items exist (silent otherwise)

### `bobber-dws notify`

Optional DingTalk webhook sender wrapping `dws chat +messages-send --as webhook`:

```bash
bobber-dws notify --title "Build Ready" --text "Deployed to dev."
```

## Instance Config Files (`$BOBBER_CONFIG_DIR`)

All config files are optional:

- `me.txt`: one alias/name per line (used to compute `from_me` and `mentions_me`)
- `muted-groups.json`: `{"groups": ["noisy-group-name", ...]}`
- `notify-bot.json`: `{"webhook_token": "...", "keyword": "..."}` (only needed for `bobber-dws notify`)
