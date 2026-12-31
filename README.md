# dws-adapter

[中文版](README-zh.md)

A standalone command-line adapter for DingTalk. Listen for group or direct messages, collect new meeting minutes, and send webhook notifications. The adapter uses only the Python standard library and the [dws CLI](https://github.com/DingTalk-Real-AI/dws).

## Install

Use Python 3.9+ on macOS or Linux. Install and sign in to `dws` before listening.

```bash
git clone https://github.com/sien75/dws-adapter.git
cd dws-adapter
python3 -m pip install -e .
dws-adapter --version
```

## Quick start

Run each listener in a separate terminal. Pipe its JSON lines to your own consumer. Diagnostics go to stderr.

```bash
dws-adapter stream --kind group
dws-adapter stream --kind direct
```

Use `dws-adapter minutes` for a single check or schedule it periodically.

Set `DWS_ADAPTER_CONFIG_DIR` and `DWS_ADAPTER_STATE_DIR` to separate accounts or deployments. The defaults are `./config` and `./state`. Explicit `--config-dir` and `--state-dir` options take precedence. Keep existing state directories when upgrading to retain deduplication history. The legacy environment variables `BOBBER_CONFIG_DIR`, `BOBBER_STATE_DIR`, and `BOBBER_DWS_DOWNLOAD_MEDIA` remain available as fallbacks.

## Subcommands

### `dws-adapter stream`

Long-lived IM stream adapter wrapping `dws event +listen-im --kind <all-group|all-direct> -f ndjson`:

- **Deduplication**: file-locked `seen-message-ids.txt` in `state_dir`
- **Debounce & batching**: 5s per-group burst batching (`--debounce` to override; `direct`, `from_me`, and `mentions_me` bypass debounce immediately)
- **Group title resolution**: resolves and caches group titles in `chat-names.json`
- **Muted group filtering**: skips normal messages matching `muted-groups.json` (while still letting `direct`, `from_me`, and `mentions_me` through)
- **Automatic image download**: downloads `[图片消息](mediaId=...)` attachments via `dws chat +messages-resource-download` into `$DWS_ADAPTER_STATE_DIR/media/YYYY-MM-DD/<hash>/` (with local cache reuse) and replaces markers with `[图片: <local_path>]`; disable with `--no-download-media` or `DWS_ADAPTER_DOWNLOAD_MEDIA=0`
- **Sleep/bus watchdog & fallback polling**: detects system sleep or a dead `dws` bus and polls `+recent-conversations` every 20 seconds. After the listener exits, the adapter reconnects with exponential backoff from 1 to 60 seconds. Pass `--external-supervisor` to exit after one run and let a process manager handle restarts.
- When the IM listener exits with an error, the adapter runs `dws auth status --format json` so DWS can repair the current login before reconnecting. Group and direct listeners share one check per minute per instance. If DWS explicitly requests login, the adapter logs instructions and attempts a local desktop notification on macOS or Linux at most once per hour while the problem persists. Sign in with `dws auth login` if prompted. The adapter never initiates interactive login.
- **Event output**: emits single-line `{"content": "...", "summary": "..."}` JSON to `stdout`

### `dws-adapter minutes`

Incremental DingTalk AI minutes poller wrapping `dws minutes +list-all --format json`:

- Tracks seen meeting UUIDs in `state/.minutes-seen`
- Prints new minutes to `stdout` only when unseen items exist (silent otherwise)

### `dws-adapter notify`

Optional DingTalk webhook sender wrapping `dws chat +messages-send --as webhook`:

```bash
dws-adapter notify --title "Build Ready" --text "Deployed to dev."
```

## Configuration files (`$DWS_ADAPTER_CONFIG_DIR`)

All config files are optional:

- `me.txt`: one alias/name per line (used to compute `from_me` and `mentions_me`)
- `muted-groups.json`: `{"groups": ["noisy-group-name", ...]}`
- `notify-bot.json`: `{"webhook_token": "...", "keyword": "..."}` (only needed for `dws-adapter notify`)
