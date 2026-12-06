---
author: owner
created: 2026-01-01T00:00:00+00:00
updated: 2026-01-01T00:00:00+00:00
source: owner
status: published
tags: [meta, system]
---

# 00-SYSTEM

`generated/` holds generator-owned snapshots, such as an inventory export.
Capture cannot write there or use these pages as capture connectors. Fix the
upstream generator rather than hand-editing, moving, or link-fixing its output.

Snapshots are not live evidence. Use `valid-as-of` for the snapshot date. Do
not copy private content into a shared snapshot: the plugin checks configured
private path markers, but that check cannot identify every piece of private
prose. Separate restricted output at the source.
