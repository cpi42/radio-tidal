# Release notes

## 0.5.2 — Final · 2026-12-20

Stable release for self-hosted use with Music Assistant and TIDAL. This final designation keeps the 0.5.2 application code and version number unchanged.

### Changes since 0.5.1

- Evaluate album names alongside track titles and version labels across all stations. Skip identifiable unwanted alternate recordings. Treat common remaster, radio edit and single version labels as neutral.
- Support wildcards in two-column blacklist rules. For example, `* | *christmas*` filters new radio selections by title across artists.
- Include the selected album, version and duration in new JSON playlog entries. Existing entries and the SQLite schema remain intact.

### Deployment

Existing 0.5.2 installations need no rebuild. For 0.5.1, back up the project, preserve the local Compose settings, `.env` and `data/`, then follow [Updating the application](README.md#updating-the-application). No database migration is required.

### Verification

19 offline tests cover queue planning, player switching, matching, filtering and history. The Midnight Oil regression uses synthetic catalog candidates. Live provider availability and audio playback depend on the local installation.
