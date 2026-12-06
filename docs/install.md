# Install

Requirements: Hermes Agent with plugin support, Python 3.10+ (stdlib `sqlite3`
with FTS5) and **PyYAML** (required: the plugin reads its settings, including
deny/private lanes, from `config.yaml`). Hermes installs normally ship PyYAML.
If the plugin's section exists but PyYAML is missing, or `config.yaml` /
`obsidian_vault.json` cannot be parsed, the provider **fails closed**: it
refuses to start and every tool call returns an error, rather than silently
falling back to default lanes.

In this guide `$HERMES_HOME` is your Hermes home (`~/.hermes` by default, or
`~/.hermes/profiles/<name>` for a named profile).

## 1. Copy the plugin

Copy `plugin/obsidian_vault` to `$HERMES_HOME/plugins/`:

```bash
git clone https://github.com/uachristian/vault-memory.git
mkdir -p "$HERMES_HOME/plugins"
cp -R vault-memory/plugin/obsidian_vault "$HERMES_HOME/plugins/"
```

Hermes discovers user plugin directories that contain a `MemoryProvider`; the
provider name is `obsidian_vault`.

## 2. Create (or point at) a vault

Start from the skeleton, or use an existing vault that follows the same layout:

```bash
cp -R vault-memory/vault-skeleton "$HOME/Documents/Obsidian Vault"
```

The skeleton files carry placeholder `created:`/`updated:` dates. Set real
creation dates on new notes and verification dates only when you have evidence.
Bulk changes to `updated` do not boost default ranking.

The vault **must** contain `AGENTS.md`; capture refuses to write without it.

Canonical layout (vault-relative):

| Path | Lane |
|---|---|
| `AGENTS.md`, `SCHEMA.md`, `00-INDEX.md` | readable policy/index files |
| `20-WIKI/` | readable; trusted-promotion lanes per category folder |
| `10-RAW/inbox/` | readable; direct-write capture lane |
| `private/` | **the restricted lane**: sealed for every profile unless listed in `private_profiles` (read-only even then) |
| `99-ARCHIVE/`, `.obsidian/` | always denied |
| `00-SYSTEM/generated/` | readable snapshots subject to the private-content fence; generator-owned, never a capture lane |
| Other `00-SYSTEM/` content, `30-OUTPUT/`, `90-LAB/` | not in the default allow list |

Lane matching is case-insensitive, so `Private/` and `PRIVATE/` are the same
sealed lane on case-insensitive filesystems.

## 3. Configure `$HERMES_HOME/config.yaml`

Set `memory.provider: obsidian_vault` and `plugins.obsidian_vault.vault_path`:

```yaml
memory:
  provider: obsidian_vault

plugins:
  obsidian_vault:
    vault_path: ~/Documents/Obsidian Vault   # or set OBSIDIAN_VAULT_PATH in .env
    capture_gate: shadow          # off | shadow (log only) | enforce
    read_only: false              # true omits capture and blocks capture workers
    writable_profiles: []        # nonempty list restricts writes to those profiles
    ranking_mode: v1             # or legacy for edit-date ranking
    recency_weight: 1.0           # 0 = pure BM25, max 2
    generated_paths: []          # additional read-only generator lanes
    # legal_hold_path: holds.json  # optional; relative to this profile home
    # legal_hold_fallback_paths: [20-WIKI/restricted/]
    refresh_seconds: 600          # background index refresh interval
    max_prefetch_results: 6       # snippets injected per turn
    max_related_notes: 4          # links/backlinks per search result
    # Lanes (vault-relative; trailing "/" = folder). Defaults shown.
    allow_paths: [AGENTS.md, SCHEMA.md, 00-INDEX.md, 20-WIKI/, 10-RAW/inbox/, 00-SYSTEM/generated/]
    deny_paths: []                # added to the built-in .obsidian/ and 99-ARCHIVE/
    private_paths: [private/]     # sealed unless the profile is listed below
    private_profiles: []          # e.g. [personal] — read access only
    direct_write_paths: [10-RAW/inbox/]
    wiki_root: 20-WIKI/
    # Category -> folder map. Entries extend/override the defaults below.
    category_paths:
      concept: 20-WIKI/concepts
      workflow: 20-WIKI/workflows
      sop: 20-WIKI/sops
      system: 20-WIKI/systems
      integration: 20-WIKI/integrations
      project: 20-WIKI/projects
      incident: 20-WIKI/incidents
      vendor: 20-WIKI/vendors
      customer: 20-WIKI/customers
      inbox: 10-RAW/inbox
      other: 10-RAW/inbox
    # trusted_promotion_paths defaults to every category folder under wiki_root.
```

Settings resolve in this order (later wins): built-in defaults, then
`plugins.obsidian_vault` in the profile's `config.yaml`, then
`$HERMES_HOME/obsidian_vault.json`. The JSON file takes the same keys.
`save_config` refuses to overwrite an unreadable or malformed JSON file.
Duplicate mapping keys within any one policy file are invalid.

`read_only` defaults to `false` for all profiles, including specialists. Set it
explicitly to `true` to disable capture, or restrict writes to a nonempty
`writable_profiles` list (for example, `writable_profiles: [default]` makes
all other profiles read-only). `read_only` must be a JSON/YAML boolean, not a
quoted string or number. A read-only profile can still search and read its
allowed lanes. Add extra `generated_paths` to `allow_paths` if they should be
readable; this does not make them writable. The built-in
`00-SYSTEM/generated/` fence cannot be removed.

After changing `vault_path`, reinitialize the profile. Search and prefetch do
not reuse an index from a different vault or one without a recorded vault root;
they wait for a clean rebuild.

To enable a legal hold, point `legal_hold_path` at a JSON file, e.g.
`{"paths": ["20-WIKI/restricted/", "10-RAW/inbox/example.md"]}`. Use
vault-relative paths. Held paths cannot be capture destinations or connectors
and are hidden from read-only profiles. If the configured file is missing,
unreadable, invalid, or a dangling symlink, the plugin uses the nonempty
`legal_hold_fallback_paths` list. Without a valid fallback it refuses all
capture and withholds reads/searches for read-only profiles. No file is required
when `legal_hold_path` is unset.

Vault path resolution when `vault_path` is unset: `OBSIDIAN_VAULT_PATH`
environment variable, then the profile `.env`, then the installation-root
`.env`, then `~/Documents/Obsidian Vault`.

Other tunables (seconds): `rebuild_timeout_seconds` (45),
`initial_wait_seconds` (2), `refresh_retry_seconds` (60),
`read_timeout_seconds` (5), `capture_timeout_seconds` (15). Search extras:
`short_search_terms` (two-letter acronyms kept in queries),
`private_intent_terms`, `private_autocontext_profiles`.

## 4. Verify

```bash
hermes memory status          # should show obsidian_vault as the active provider
```

Run the plugin tests (they need `pytest` and `PyYAML`), from `plugin/`:

```bash
cd vault-memory/plugin
uv run --no-project --with pytest --with PyYAML python -m pytest -q obsidian_vault/tests
```

or in a throwaway venv:

```bash
python3 -m venv /tmp/ov-test && /tmp/ov-test/bin/pip install pytest PyYAML
/tmp/ov-test/bin/python -m pytest -q obsidian_vault/tests
```

Start a new session (running sessions keep the previously loaded provider) and
ask about something in your vault. The first index builds in the background;
the first search may say the index is warming.

## State files

All under `$HERMES_HOME/state/obsidian_vault/` (local, never in the vault;
directories are created `0700`, files `0600`):
`index.sqlite3` (disposable), `refresh_status.json`, `capture_receipts/`,
`wiring_queue.jsonl`, `capture_gate_log.jsonl`, `capture_gate_held.jsonl`,
optional `capture_retirements.json`.

## Uninstall

Set `memory.provider` to something else (or `hermes memory off`) and delete the
plugin directory. Vault markdown is never deleted.
