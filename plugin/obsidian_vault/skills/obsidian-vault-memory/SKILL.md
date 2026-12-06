---
name: obsidian-vault-memory
description: Use when working with the obsidian_vault plugin, vault search/read/capture tools, or Obsidian-backed long-term memory behavior.
---

# Obsidian vault memory

Use this bundled skill when answering from, capturing to, configuring, or
troubleshooting the `obsidian_vault` memory provider.

## Tools

- `obsidian_vault_search` — ranked search (`ranking_mode: v1` uses `valid-as-of` / `created` evidence dates, boosts living `hub` notes, demotes `historical` records and `superseded`/`archived` notes, and surfaces freshness labels: `current`, `freshness UNKNOWN`, `STALE`, `historical`, `generated`).
- `obsidian_vault_read` — read one allowed note returned by search (including pending unmerged update drafts when present).
- `obsidian_vault_capture` — capture a durable fact into the right lane (omitted and refused when the profile is in fail-closed `read_only` mode).

## When to search

Before answering anything the vault likely documents: how a workflow or system
works, a past decision, a project's status, or "where did we leave off".
Prefer the project's `*-current-state.md` hub when one exists; it outranks
older dated records by design. Check the freshness label: a hub with no
`valid-as-of` date is **freshness UNKNOWN** (re-verify live before stating as
current), and one past `review-by` is **STALE**. Historical dated records
never override a current-state hub, and document status is never proof of live
operational completion — verify live systems separately.

## When to capture (durable facts only)

Capture the moment a fact will still matter in 30+ days: a rule, decision,
correction, workflow/SOP change, system gotcha, root cause, or standing
vendor/customer preference. Do **not** capture balances, totals, quotes, ETAs,
or today's status — the system of record keeps those.

1. Search first. Existing notes are never overwritten directly; capture writes
   an immutable draft proposal under `_drafts/`.
2. Use Capture v2 `kind` when applicable:
   - `hub-update`: pass structured `hub_patch` (`replace_status`, `add_status`, `add_open_items`, `close_open_items`, `add_recent_changes`, `add_decisions`) to write a hash-bound draft (`base-sha256`) next to the published hub. Pass `valid_as_of` only when live status facts were verified (forbidden on link-only or open-items-only patches).
   - `record` / `decision` / `incident`: creates date-first `YYYY-MM-DD-` notes (incidents accept an optional `episode_id`).
   - `research` / `howto`: creates timeless topic notes.
   - Avoid state words (`pending`, `done`, `live`, `installed`, `approved`) in new filenames.
3. For a new wiki note pass `related_hub` (an existing published hub path).
   If no defensible hub exists, use `category: inbox`.
4. Pass `system_id` when the fact belongs to a known system.
5. `force_vault: true` only for a durable rule the gate held by mistake.
6. Mention each capture in your reply: `Captured: <summary> -> <path>`.

## Guardrails

- Never put secrets, tokens, passwords or credentials in captures (rejected).
- Private lanes (`private/` by default) are sealed unless the profile is listed in `private_profiles`.
- `00-SYSTEM/generated/` is strictly read-only and never a capture target; generated pages referencing private lanes stay hidden from non-private profiles.
- Specialist profiles configured with `read_only: true` (or outside `writable_profiles`) cannot invoke capture at any layer.
- User style/preferences belong in built-in memory, not the vault.
- Markdown is canonical; the SQLite index can always be rebuilt.

## Troubleshooting

- "index is warming" — first build is running in the background; retry.
- Check `<HERMES_HOME>/state/obsidian_vault/refresh_status.json` for the last
  refresh outcome (`ok`, `timeout`, `error` + fingerprint).
- Gate decisions: `state/obsidian_vault/capture_gate_log.jsonl`; held captures:
  `capture_gate_held.jsonl` (local only, never indexed).
- A running session keeps the old plugin object; restart to pick up changes.
