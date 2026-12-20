# Radio → TIDAL

**Version:** 0.5.2  
**Status:** Final · 2026-12-20  
**Maintainer:** [@cpi42](https://github.com/cpi42) · [Release notes](CHANGELOG.md)

**Radio without the noise.** Radio → TIDAL keeps your **Music Assistant** queue filled with songs recently played by your favorite radio stations.

This self-hosted Python application reads station playlists, searches TIDAL through the Music Assistant API and adds matching tracks to the queue for your chosen player or group. **Music Assistant handles TIDAL access, streaming and playback.** You can combine stations, block artists and set how long to wait before repeating a song.

[MIT license](LICENSE) · Copyright © 2026 cpi42. The license covers this software. Check the terms of the streaming services and playlist sources you use.

## Features

- Reads recent and historical radio playlists through source-specific adapters.
- Currently supports:
  - **Bayern 1 / Bayern 3** via the BR hourly playlist pages.
  - **ENERGY München** via the ENERGY/NRJ playlist API.
  - **bigFM** via the Phonostar recently-played-title pages.
- Converts all source formats into one internal `Track` model.
- Configurable station priorities.
- Stations with the **same priority form a fair shared pool**; each active station receives an approximately equal base share when enough candidates are available, while unused capacity is redistributed within the pool. Lower-priority groups are used as fallback only when the higher-priority pool cannot provide enough usable tracks.
- Searches TIDAL through the Music Assistant API.
- Scores candidates by artist/title similarity and, where available, duration.
- Penalizes unwanted alternate versions such as live/remix variants.
- Uses a configurable match threshold and ambiguity gap.
- Maintains a Music Assistant queue between configurable minimum and target sizes.
- Artist and individual-track blacklist.
- Cooldown to suppress recently queued songs temporarily.
- Persistent SQLite state, match cache and JSON play log.
- Multiple Music Assistant target players can be configured; exactly one is active at a time.
- When the active target player changes, the remaining queue is transferred to the new player and playback starts there.
- Runtime configuration is re-read on every controller cycle.
- Docker runner for unattended operation.
- Version information is written to the container log at startup.
- Unit/regression test suite.

## How it works

```text
Radio playlist sources
        │
        ├── BRPlaylistAdapter
        ├── EnergyPlaylistAdapter
        └── PhonostarPlaylistAdapter
        │
        ▼
      Track
(timestamp / artist / title / optional duration)
        │
        ▼
Priority pools + deduplication
        │
        ▼
Blacklist + cooldown
        │
        ▼
Music Assistant / TIDAL search
        │
        ▼
Candidate scoring + ambiguity check
        │
        ▼
Music Assistant player queue
        │
        ▼
Selected player or group in Music Assistant
```

The application does **not** extract audio from radio streams. Radio stations are used only as a source for artist/title history. Playback comes from TIDAL through Music Assistant.

## Project structure

| File | Responsibility |
| --- | --- |
| `runner.py` | Production loop. Runs `queue_controller.py --apply` at the configured interval and reloads the interval from the runtime config each cycle. |
| `queue_controller.py` | Central orchestration: target player, queue state, refill planning, blacklist/cooldown filtering, matching, MA queue updates, player switching and persistence. |
| `radio_playlist.py` | Radio-source layer. Defines `Track`, source adapters, playlist parsing, history collection, priority pools and source deduplication. |
| `app_config.py` | Reads and validates non-secret runtime configuration from `config.ini`. |
| `ma_client.py` | Minimal Music Assistant HTTP API client: TIDAL search, players, queue state/items, append/replace/play/stop operations. |
| `playlist_exporter.py` | One-shot exporter that creates/updates a provider-side TIDAL playlist from `playlog.json`, with duplicate protection. |
| `radio_tidal_match.py` | Connects radio tracks to Music Assistant searches and the matching/scoring layer. |
| `tidal_matcher.py` | Provider-independent candidate normalization, scoring, ambiguity handling and SQLite match cache. |
| `blacklist.py` | Loads and evaluates the human-editable artist/track blacklist. |
| `state_store.py` | Persistent playout/cooldown state and JSON play-log handling. |
| `version.py` | Single application version (`__version__`). |
| `Dockerfile` | Runtime image. Copies the application into `/app` and starts `runner.py`. |
| `compose.yaml` | Docker Compose service definition and persistent `/data` mount. |
| `tests/` | Unit and regression tests. |
| `fixture_*.html/json` | Test fixtures captured from supported playlist sources. |

## Radio adapter architecture

Radio websites do not expose playlist history in a common format. Each source therefore uses an adapter that is responsible for fetching and interpreting that source. All adapters return the same `Track` representation, so the queue, blacklist and TIDAL logic remain source-independent.

Current adapter types:

| `adapter` | Source | Data format |
| --- | --- | --- |
| `br_playlist` | Bayern 1 / Bayern 3 | Hour-specific HTML pages (`/YYYY-MM-DD/HH`) |
| `energy_playlist` | ENERGY/NRJ | JSON playlist API |
| `phonostar_playlist` | Phonostar / bigFM | HTML recently-played history |

New radio sources should normally be implemented as another `RadioAdapter` instead of adding sender-specific conditions to the queue controller.

## Requirements

- A host that supports Docker and Docker Compose for the container setup.
- A running **Music Assistant** server reachable from the container.
- TIDAL configured as a Music Assistant music provider.
- A player or group with a playback queue in Music Assistant.
- A Music Assistant API token.
- Network access from the container to Music Assistant and the configured radio playlist sources.

The Python application itself uses the standard-library HTTP client; no separate `requirements.txt` is currently required.

### Tested setup

| Role | Tested with |
| --- | --- |
| Host for Radio → TIDAL | Synology DS920+ running Container Manager |
| Playback device in Music Assistant | WiiM Pro |

Both are examples. You can run Radio → TIDAL on another compatible host and use any player or group whose queue Music Assistant can manage. The application communicates with the Music Assistant API, so it needs no device-specific integration.

## Installation with Docker Compose

### 1. Create the project directory

Download and extract the source archive or clone the repository. For a fresh installation, run these commands from the project root. Keep existing configuration files on upgrade.

```bash
mkdir -p data
cp -n .env.example .env
cp -n config.ini.example data/config.ini
cp -n blacklist.txt.example data/blacklist.txt
```

Set the server URL and API token in `.env`. Replace the enabled player's placeholder with its exact Music Assistant queue ID in `data/config.ini`. Keep exactly one player enabled. The runner starts in apply mode and can change the selected queue.

Example layout:

```text
radio-tidal/
├── .env
├── .dockerignore
├── Dockerfile
├── compose.yaml
├── app_config.py
├── blacklist.py
├── ma_client.py
├── playlist_exporter.py
├── queue_controller.py
├── radio_playlist.py
├── radio_tidal_match.py
├── runner.py
├── state_store.py
├── tidal_matcher.py
├── version.py
└── data/
    ├── config.ini
    └── blacklist.txt
```

`data/` is persistent and is mounted into the container as `/data`.

Keep `config.ini` inside the mounted `data/` directory. The runner reloads it each cycle, so changes to the target player or station priorities take effect once the updated file is visible inside the container.

### 2. Create `.env`

Secrets and installation-specific Music Assistant connection information remain outside `config.ini`:

```dotenv
MA_URL=http://music-assistant.local:8095
MA_TOKEN=YOUR_MUSIC_ASSISTANT_TOKEN
MA_PROVIDER=tidal
```

Do not commit `.env` or a real API token to Git.

`MA_QUEUE_ID` is no longer required in `.env`; target players are configured in `config.ini`.

### 3. Configure the persistent mount

The Compose service should expose the runtime data directory and point `CONFIG_FILE` to the config inside it:

```yaml
services:
  radio-tidal:
    build:
      context: .
      dockerfile: Dockerfile
    container_name: radio-tidal
    environment:
      DATA_DIR: /data
      CONFIG_FILE: /data/config.ini
      MA_URL: ${MA_URL}
      MA_TOKEN: ${MA_TOKEN}
      MA_PROVIDER: ${MA_PROVIDER:-tidal}
      TZ: Europe/Berlin
    volumes:
      - ./data:/data
    restart: unless-stopped
```

If local timestamps are important for diagnostics, configure the desired container timezone (for the current installation: `Europe/Berlin`) and ensure the image/host provides the corresponding timezone data.

### 4. Configure `data/config.ini`

A representative configuration is:

```ini
[player:living_room]
name = Living Room
queue_id = YOUR_PLAYER_ID
enabled = true

[player:kitchen]
name = Kitchen
queue_id = YOUR_SECOND_PLAYER_ID
enabled = false

[queue]
minimum = 5
target = 10
cooldown_hours = 168
check_interval_seconds = 60

[station:bayern1]
name = Bayern 1
url = https://www.bayern1.radio/playlist
adapter = br_playlist
enabled = true
priority = 1

[station:bayern3]
name = Bayern 3
url = https://www.bayern3.radio/playlist
adapter = br_playlist
enabled = true
priority = 1

[station:energy_muenchen]
name = ENERGY München
url = https://api.nrjnet.de/webradio/playlist/nrj-energy-de/muenchen
adapter = energy_playlist
enabled = false
priority = 2

[station:bigfm]
name = bigFM
url = https://www.phonostar.de/radio/bigfm/titel
adapter = phonostar_playlist
enabled = false
priority = 2

[radio]
max_history_hours = 24
inferred_duration_min_seconds = 90
inferred_duration_max_seconds = 480
http_timeout_seconds = 15

[matching]
tidal_search_limit = 15
threshold = 0.88
ambiguity_gap = 0.04
title_weight = 0.62
artist_weight = 0.38
semantic_weight = 0.88
duration_weight = 0.12
alternate_version_penalty = 0.12
duration_full_score_seconds = 45
duration_zero_score_seconds = 180

[refill]
source_target_multiplier = 3
missing_target_multiplier = 4
source_expansion_factor = 2

[music_assistant]
http_timeout_seconds = 10
```


### 5. Build and start

```bash
docker compose build --no-cache
docker compose run --rm radio-tidal python queue_controller.py
# Check the dry run before starting automatic queue updates.
docker compose up -d
```

Python source files are copied into the image by the Dockerfile. Therefore **changes to `.py` files require an image rebuild**. Recreating a container from an old image is not sufficient.

Changes to files inside the persistent `data/` mount, especially `config.ini` and `blacklist.txt`, do not require an image rebuild.

### 6. Check the log

```bash
docker logs -f radio-tidal
```

At startup the runner prints the application version, for example:

```text
Radio→TIDAL v0.5.2 | Runner gestartet | CHECK_INTERVAL=60s | Modus=APPLY
```

A controller cycle also reports the active station priority groups and queue status. This is useful for verifying that the expected config is actually running.

## Configuration reference

### Players

When the configured target player changes, the controller distinguishes two cases:

- If the new target is **already playing**, that live MA queue is adopted as authoritative. The controller updates `active_queue.json` but does **not** replace the queue, restart the current track, or stop the previously configured player. This preserves manually started playback.
- If the new target is **not playing**, the current and upcoming items from the previously configured queue are transferred to the new target and playback is started there; the previous target is then stopped.


Each `[player:*]` section contains:

- `name`: human-readable name.
- `queue_id`: Music Assistant player/queue ID.
- `enabled`: whether this is the current target.

If player sections are configured, **exactly one player must have `enabled = true`**.

When the enabled player changes, the controller detects the new queue ID, transfers the current and remaining queue to the new target, starts playback there and stops the old queue. The last active queue ID is persisted in:

```text
/data/active_queue.json
```

The current song starts from the beginning on the new player; playback position is not transferred sample-/second-accurately.

### Queue

- `minimum`: refill is triggered only when the number of remaining queue items falls below this value.
- `target`: desired queue size after refill.
- `cooldown_hours`: temporary repeat lockout for previously queued tracks. `0` disables cooldown.
- `check_interval_seconds`: interval between controller cycles.

`runner.py` reloads `config.ini` every cycle. Changes to `check_interval_seconds`, active player, enabled stations and station priorities therefore take effect at runtime when the underlying mounted file is visible to the container.

### Station priorities

Smaller numbers mean higher priority.

Stations with the **same** priority are treated as one fair shared candidate pool. They are not ordered alphabetically and one station is not an implicit fallback for another station in the same group. The collector first reserves an approximately equal base share for each station that can supply enough candidates. Remaining or unused slots are then filled with the newest still-available tracks from that priority pool. This prevents a faster-updating source from starving a slightly delayed source such as an indirect playlist provider.

Example:

```text
Priority 1: Bayern 3 + ENERGY München  -> shared pool
Priority 2: Bayern 1 + bigFM           -> fallback pool
```

Priority 2 is used only when Priority 1 cannot provide enough usable candidates for the requested buffer.

### Matching

The matcher normalizes artist/title strings and calculates candidate scores. The configuration controls title/artist weighting, semantic/duration weighting, the acceptance threshold, ambiguity gap and alternate-version penalty.

Radio duration is used only as secondary evidence. BR duration is inferred from adjacent playlist timestamps where plausible; ENERGY can provide explicit duration data; other sources may have no duration information.

### Selection rules in 0.5.2

Every station uses the same rules. The matcher checks the version field, title suffix and album name before applying the ambiguity gap. Explicit remix, extended, live and other alternate markers can exclude a candidate, even if its duration fits perfectly. If only excluded candidates remain the result is `alternate_only`. A radio listing explicitly marked as a remix allows remix candidates. Radio edits, single versions and common remaster labels are neutral. Unknown version labels incur `alternate_version_penalty`. Generic compilations remain eligible. Album labels are heuristic and may exclude an original on a remix collection or miss a remix with no identifying metadata.

New playlog entries include `matched_album`, `matched_version` and `matched_duration` (seconds). Old entries and the SQLite schema remain unchanged.

To upgrade from 0.5.1, extract the update over the project directory after backing it up. Preserve the existing Compose file, environment, configuration and data. Rebuild the image and recreate the container. Run `python3 -m unittest discover -s tests` in the project directory to check the release offline.

## Blacklist

Default location:

```text
/data/blacklist.txt
```

Blank lines and lines starting with `#` are ignored.

Block an entire artist:

```text
ABBA
Rod Stewart
```

Block only one song:

```text
Phil Collins | Another Day In Paradise
```

Matching is normalized for case and punctuation/diacritics according to the application's canonicalization rules.

Use an asterisk in a two-column rule to match any sequence, including an empty one. A single line without a separator still identifies an artist. Examples below block titles containing Christmas by any artist and titles starting with Beds by Midnight Oil.

```text
* | *christmas*
Midnight Oil | Beds*
```

The blacklist affects **new queue additions**. It does not remove already queued tracks retroactively.

## Persistent data

The application writes runtime state under `/data`:

| File | Purpose |
| --- | --- |
| `config.ini` | Non-secret runtime configuration. |
| `blacklist.txt` | Artist/track blacklist. |
| `active_queue.json` | Last active Music Assistant target queue/player. |
| `radio_state.sqlite3` | Queued-track history used for cooldown decisions. |
| `playlog.json` | Human-readable log of successfully queued tracks. |
| `matches.sqlite3` | Match audit/cache database. |

For backup/restore, preserve the complete persistent `data/` directory. `.env` must be backed up separately and handled as a secret.

## Queue behavior

Assume:

```ini
minimum = 5
target = 10
```

With 5 remaining items, no refill occurs. When the queue falls to 4 remaining items, the controller searches for enough valid radio/TIDAL matches to bring it back to 10.

The source pool is expanded progressively when candidates are rejected because they are already queued, blacklisted, inside the cooldown period, ambiguous or unmatched in TIDAL.

Music Assistant Autoplay should be disabled for the controlled queue. Otherwise Music Assistant may independently append recommendations that bypass Radio → TIDAL filtering.

## Running without Docker / diagnostics

Set the required Music Assistant environment variables first:

```bash
export MA_URL='http://music-assistant.local:8095'
export MA_TOKEN='...'
export MA_PROVIDER='tidal'
export DATA_DIR='./data'
export CONFIG_FILE='./data/config.ini'
```

Dry-run the queue controller:

```bash
python3 queue_controller.py
```

Apply changes to Music Assistant:

```bash
python3 queue_controller.py --apply
```

The controller defaults to **dry-run** unless `--apply` is supplied. The production `runner.py` always invokes it with `--apply`.

Inspect available Music Assistant players programmatically through `MAClient.players()` or the MA API. For a normal player, the player ID is used as the queue ID.

## Tests

Run the complete test suite from the project root:

```bash
python3 -m unittest discover -s tests -p 'test*.py' -v
```

The offline suite covers matching, blacklist patterns, history, queue planning and player switching. It does not contact live services.

Before building a new production image, the complete test suite should be green.

## Updating the application

The project distinguishes between two kinds of changes:

**Runtime data/configuration** (`data/config.ini`, `data/blacklist.txt`): no image rebuild is required.

**Application code** (`*.py`, `Dockerfile`): rebuild the Docker image and recreate/restart the service:

```bash
docker compose build --no-cache
docker compose up -d --force-recreate
```

Verify the version in the container log after every deployment. This prevents an old Docker image from being mistaken for the current code base.

The application version is defined in `version.py`. Functional releases should update `__version__` and the Docker image version consistently.

## Operational limits

Changes to station websites or the Music Assistant API may require adapter updates. Network outages can exhaust the playback buffer. The playlog records queue additions, so manual skips and deletions can differ from listening history. Back up the data directory before upgrades.

## Adding another radio source

A new source should normally be added by implementing another `RadioAdapter` in `radio_playlist.py` (or, as the adapter layer grows, in its own module). The adapter must convert source-specific playlist data into `Track` objects.

Then register the adapter and add a station section:

```ini
[station:example]
name = Example Radio
url = https://example.invalid/playlist
adapter = example_playlist
enabled = false
priority = 3
```

The rest of the pipeline should not need source-specific changes.

## Security notes

- Never commit `.env`, `MA_TOKEN` or other credentials.
- `config.ini` contains non-secret runtime settings such as player IDs and station configuration.
- Avoid logging authorization tokens.
- Restrict access to the host and persistent data according to the environment in which the service runs.

## Documentation policy

**This `README.md` is the canonical project documentation and must be updated whenever behavior, configuration, adapters, modules, installation steps, persistent files or deployment requirements change.**

In particular, a functional version change should include the corresponding README update before the new Docker image is considered complete.

## Exporting the playlog to a TIDAL playlist

Since v0.5.0, `playlist_exporter.py` can create or update a real provider-side TIDAL playlist through Music Assistant. This is deliberately separate from the continuously running queue controller.

The exporter uses the `tidal_uri` already stored in `playlog.json`; tracks are therefore not searched and matched a second time. The TIDAL provider instance is inferred from those URIs (for example `tidal--<instance>://track/<id>`).

Usage:

```bash
python playlist_exporter.py "Radio Mix" /data/playlog.json
```

For a non-writing validation run:

```bash
python playlist_exporter.py "Radio Mix" /data/playlog.json --dry-run
```

The two required positional arguments are:

1. playlist name at TIDAL;
2. path/name of the JSON playlog file.

The exporter first removes duplicate TIDAL URIs from the input while preserving first-played order. It then searches the Music Assistant library for a playlist with the requested name that is mapped to the same TIDAL provider instance. If none exists, Music Assistant is asked to create the playlist on TIDAL. If it already exists, its current tracks are read first and only missing TIDAL URIs are added. This makes normal repeated executions idempotent and prevents an accidental second run from appending the same songs again.

Music Assistant API commands used by the exporter:

- `music/playlists/library_items`
- `music/playlists/create_playlist`
- `music/playlists/playlist_tracks`
- `music/playlists/add_playlist_tracks`

`MA_URL` and `MA_TOKEN` are read from the same environment used by the main application.
