"""Schema v4 and Capture v2 on disposable vaults and profile homes."""
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading

import pytest

from test_config_policy import load_plugin

PLUGIN_DIR = Path(__file__).resolve().parents[1]
HUB = "20-WIKI/projects/lantern-current-state.md"
PUBLIC_GENERATED = "00-SYSTEM/generated/inventory.md"
PRIVATE_GENERATED = "00-SYSTEM/generated/catalog.md"


def day(offset):
    return (date.today() + timedelta(days=offset)).isoformat()


def write(vault, rel, text):
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


def config(home, vault, **settings):
    return write(home, "obsidian_vault.json", json.dumps({"vault_path": str(vault), **settings}))


def start(tmp_path, **settings):
    vault, home = tmp_path / "vault", tmp_path / "profile"
    write(vault, "AGENTS.md", "Synthetic capture policy")
    config(home, vault, **settings)
    provider = load_plugin().ObsidianVaultMemoryProvider()
    provider.initialize("synthetic", hermes_home=str(home))
    return provider, vault, home


def call(provider, action, **args):
    return json.loads(provider.handle_tool_call(f"obsidian_vault_{action}", args))


def hub_args(**changes):
    return {"kind": "hub-update", "target_path": HUB, "content": "Record verified lantern behavior.",
            "hub_patch": {"add_status": ["- The lantern passes its endurance check."]}, **changes}


def note(**fields):
    return "---\nstatus: published\n" + "".join(f"{key}: {value}\n" for key, value in fields.items()) + "---\n# Lantern\nLantern evidence marker.\n"


def rebuild(provider, monkeypatch):
    assert provider._build_index_database(provider._index_path)["indexed_files"] > 0
    monkeypatch.setattr(provider, "_ensure_index", lambda: True)


def test_vault_path_switch_refuses_old_index_and_rebuilds_cleanly(tmp_path, monkeypatch):
    provider, vault_a, home = start(tmp_path)
    for number in range(20):
        write(vault_a, f"20-WIKI/projects/old-{number}.md", "Oldvaultwitness")
    assert call(provider, "search", query="oldvaultwitness")["count"] > 0
    assert "old-" in provider.prefetch("oldvaultwitness")

    vault_b = tmp_path / "other-vault"
    write(vault_b, HUB, "Newvaultwitness")
    alias = tmp_path / "vault-alias"
    alias.symlink_to(vault_b, target_is_directory=True)
    config(home, alias, initial_wait_seconds=0.1)
    assert "reinitialize" in call(provider, "search", query="oldvaultwitness")["error"]
    assert provider.prefetch("oldvaultwitness") == ""
    provider.initialize("switched", hermes_home=str(home))
    assert provider._index_state()["valid"] is False

    original_refresh = provider._refresh_index_bounded
    release = threading.Event()

    def paused_refresh(*args):
        assert release.wait(timeout=5)
        original_refresh(*args)

    monkeypatch.setattr(provider, "_refresh_index_bounded", paused_refresh)
    try:
        assert "error" in call(provider, "search", query="oldvaultwitness")
        assert provider.prefetch("oldvaultwitness") == ""
        thread = provider._start_index_refresh()
        assert thread is not None
    finally:
        release.set()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert call(provider, "search", query="oldvaultwitness")["count"] == 0
    assert [r["path"] for r in call(provider, "search", query="newvaultwitness")["results"]] == [HUB]
    with sqlite3.connect(provider._index_path) as db:
        meta = dict(db.execute("SELECT key, value FROM meta"))
        assert meta["vault_root"] == str(vault_b.resolve())
        assert meta["refresh_mode"] == "full"
        assert db.execute("SELECT path FROM vault_fts").fetchall() == [(HUB,)]


def test_missing_index_root_fails_closed_and_requires_full_build(tmp_path, monkeypatch):
    provider, vault, _ = start(tmp_path)
    write(vault, HUB, "Legacyvaultwitness")
    rebuild(provider, monkeypatch)
    with sqlite3.connect(provider._index_path) as db:
        db.execute("DELETE FROM meta WHERE key='vault_root'")
    assert not provider._index_state()["valid"]
    # Even when the preflight check passed, the SQL connection must recheck.
    assert "does not belong" in call(provider, "search", query="legacyvaultwitness")["error"]
    candidate = provider._index_path.with_name("rebuilt.sqlite3")
    assert provider._build_index_database(candidate, source_index=provider._index_path)["mode"] == "full"
    assert provider._index_state(candidate)["valid"]


def test_v4_evidence_dates_and_legacy_rollback(tmp_path, monkeypatch):
    provider, vault, _ = start(tmp_path, ranking_mode="v1")
    bulk, created, verified = [f"20-WIKI/projects/{name}.md" for name in ("bulk", "created", "verified")]
    # Equal token counts isolate the evidence-date multiplier from BM25 length normalization.
    no_evidence_date = {"valid-as-of": "2000-00-00"}
    write(vault, bulk, note(created=day(-400), updated=day(0), **no_evidence_date))
    write(vault, created, note(created=day(-10), updated=day(-10), **no_evidence_date))
    write(vault, verified, note(created=day(-400), updated=day(-400), **{"valid-as-of": day(-2)}))
    rebuild(provider, monkeypatch)
    with sqlite3.connect(provider._index_path) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == ("4",)
        assert db.execute("SELECT valid_as_of FROM note_truth WHERE path=?", (verified,)).fetchone() == (day(-2),)
    assert [r["path"] for r in provider._search("evidence marker")] == [verified, created, bulk]
    provider._config["ranking_mode"] = "legacy"
    assert [r["path"] for r in provider._search("evidence marker")] == [bulk, created, verified]


def test_freshness_labels_are_evidence_not_edit_dates(tmp_path, monkeypatch):
    provider, vault, _ = start(tmp_path)
    for name, fields in {
        "unknown": {"type": "hub", "state": "current", "updated": day(0)},
        "stale": {"type": "hub", "valid-as-of": day(-30), "review-by": day(-1)},
        "historical": {"type": "record", "valid-as-of": day(-2)},
        "current": {"type": "hub", "valid-as-of": day(-2), "review-by": day(8)},
    }.items():
        write(vault, f"20-WIKI/projects/{name}.md", note(**fields))
    rebuild(provider, monkeypatch)
    results = {Path(r["path"]).stem: r["metadata"] for r in provider._search("evidence marker")}
    assert {k: v["freshness"] for k, v in results.items()} == {k: k for k in ("unknown", "stale", "historical", "current")}
    assert "UNKNOWN" in results["unknown"]["freshness_label"]
    assert "STALE" in results["stale"]["freshness_label"]


def test_hub_patch_binds_exact_bytes_and_never_modifies_hub(tmp_path):
    provider, vault, _ = start(tmp_path, capture_gate="shadow")
    base = note(type="hub", state="current").replace("\n", "\r\n").encode()
    hub = write(vault, HUB, base)
    args = hub_args(valid_as_of=day(-2), review_window_days=14)
    result = call(provider, "capture", **args)
    assert result["status"] == "drafted"
    draft = vault / result["draft_path"]
    assert draft.parent == hub.parent / "_drafts"
    fm, body = load_plugin()._frontmatter_block(draft.read_text())
    assert "draft-kind: hub-update" in fm
    assert f"## Rationale\n\n{args['content']}" in body
    assert f"base-sha256: {hashlib.sha256(base).hexdigest()}" in fm
    assert f"review-by: {day(12)}" in fm
    assert json.loads(body.split("```json\n")[1].split("\n```")[0]) == args["hub_patch"]
    assert hub.read_bytes() == base
    assert call(provider, "capture", **args)["deduplicated"] is True
    assert (vault / "log.md").read_text().count(result["draft_path"]) == 1
    hub.write_bytes(base + b"\r\nOwner edit.\r\n")
    assert "rebase" in call(provider, "capture", **args)["error"]
    assert list(draft.parent.glob("*.md")) == [draft]


@pytest.mark.parametrize("patch", [
    {"add_open_items": [{"text": "Check the filter", "owner": "maintainer"}]},
    {"add_recent_changes": ["- [[history]]"]},
    {"add_status": ["- [[history|Evidence]]"]},
    {"add_status": ["- [Report][evidence]"]},
    {"add_status": ["- [Report][]"]},
    {"add_status": ['- [report]: ./report.md "Endurance report"']},
    {"replace_status": [{"old": "- Passed [Report][old]", "new": "- Passed [Report][new]"}]},
    {"replace_status": [{"old": "- Passed.", "new": "- Passed. ([Report](./report.md))"}]},
])
def test_non_evidence_patches_cannot_set_valid_as_of(tmp_path, patch):
    provider, vault, _ = start(tmp_path)
    hub = write(vault, HUB, note(type="hub", state="current"))
    denied = call(provider, "capture", **hub_args(valid_as_of=day(-1), hub_patch=patch))
    assert "cannot set valid_as_of" in denied["error"]
    assert not (hub.parent / "_drafts").exists()
    accepted = call(provider, "capture", **hub_args(hub_patch=patch))
    assert "valid-as-of:" not in (vault / accepted["draft_path"]).read_text()


def test_substantive_status_replacement_can_set_valid_as_of(tmp_path):
    provider, vault, _ = start(tmp_path)
    write(vault, HUB, note(type="hub", state="current"))
    patch = {"replace_status": [{"old": "- Failed [Report][old]", "new": "- Passed [Report][new]"}]}
    result = call(provider, "capture", **hub_args(valid_as_of=day(-1), hub_patch=patch))
    assert result["status"] == "drafted"
    assert f"valid-as-of: {day(-1)}" in (vault / result["draft_path"]).read_text()


@pytest.mark.parametrize("settings,reason", [
    ({"private_paths": ["20-WIKI/projects/"], "private_profiles": ["default"]}, "private"),
    ({"private_paths": ["20-WIKI/projects/_drafts/"], "private_profiles": ["default"]}, "private"),
    ({"generated_paths": ["20-WIKI/projects/_drafts/"]}, "generated"),
    ({"deny_paths": ["20-WIKI/projects/_drafts/"]}, "denied"),
    ({"trusted_promotion_paths": []}, "writable"),
    ({"allow_paths": [HUB]}, "allowed"),
])
def test_hub_update_requires_writable_hub_and_drafts_lane(tmp_path, settings, reason):
    provider, vault, _ = start(tmp_path, writable_profiles=["default"], **settings)
    hub = write(vault, HUB, note(type="hub", state="current"))
    assert not provider._is_read_only()
    assert "content" in call(provider, "read", path=HUB)
    assert reason in call(provider, "capture", **hub_args())["error"].casefold()
    assert not (hub.parent / "_drafts").exists()
    assert not (vault / "log.md").exists()
    assert not list(provider._index_path.parent.glob("capture_gate*.jsonl"))


def test_v2_date_first_routing_with_configured_incident_lane(tmp_path):
    provider, vault, _ = start(tmp_path, capture_gate="off", category_paths={"incident": "20-WIKI/episodes"})
    write(vault, HUB, note(type="hub", state="current"))
    for kind in ("record", "decision", "incident"):
        args = {"kind": kind, "category": "inbox", "title": "Lantern inspection",
                "content": "Document the lantern inspection procedure.", "related_hub": HUB,
                "slug": f"lantern-inspection-{kind}"}
        if kind == "incident":
            args["episode_id"] = "episode-example"
        result = call(provider, "capture", **args)
        assert "error" not in result, result
        path = vault / result["path"]
        assert path.name in {f"{day(0)}-{args['slug']}.md", f"{day(-1)}-{args['slug']}.md"}
        assert path.parent.relative_to(vault).as_posix() == ("20-WIKI/episodes" if kind == "incident" else "10-RAW/inbox")
        content = path.read_text()
        assert f"type: {kind}\nstate: historical\n" in content
        if kind == "incident":
            assert "episode-id: episode-example" in content


def test_v2_filename_refuses_state_words_and_invalid_dates(tmp_path):
    provider, vault, _ = start(tmp_path)
    for slug, reason in [("lantern-rolled-back", "banned state"), ("lantern-approved", "banned state"),
                         ("2026-02-30-lantern", "calendar date")]:
        assert reason in call(provider, "capture", kind="record", slug=slug, content="Inspect the lantern.")["error"]
    assert not (vault / "10-RAW").exists()


def worker_call(provider, flag, home, **args):
    payload = {**provider._policy_payload(), "vault_path": str(provider._vault), "profile": "default", "capture_args": args}
    # The worker must refuse before trusting caller-provided write authority or operation metadata.
    payload["read_only"] = False
    request = write(home, "worker-request.json", json.dumps(payload))
    request.chmod(0o600)
    run = subprocess.run([sys.executable, str(PLUGIN_DIR / "index_worker.py"), flag,
                          str(PLUGIN_DIR / "__init__.py"), str(request)],
                         capture_output=True, text=True, check=True)
    return json.loads(run.stdout)


@pytest.mark.parametrize("flag", ["--capture", "--check-connectors", "--validate-capture"])
def test_worker_rereads_read_only_and_invalid_config(tmp_path, flag):
    writer, vault, home = start(tmp_path)
    args = {"content": "Treat this durable rule as evidence."}
    assert worker_call(writer, "--check-connectors", home, **args) == {"ok": True}
    config(home, vault, read_only=True)
    assert "read-only" in worker_call(writer, flag, home, **args)["error"]
    config(home, vault, read_only="false")
    assert "must be a boolean" in worker_call(writer, flag, home, **args)["error"]
    assert not (vault / "log.md").exists()


def test_worker_refuses_stale_lane_grants_after_config_change(tmp_path):
    provider, vault, home = start(tmp_path, deny_paths=["10-RAW/inbox/"])
    config(home, vault)
    args = {"content": "A durable rule."}
    assert "policy changed" in worker_call(provider, "--check-connectors", home, **args)["error"]
    assert "policy changed" in call(provider, "capture", **args)["error"]
    assert not (vault / "log.md").exists()


def test_nested_hub_patch_rejects_secret_shaped_value(tmp_path):
    provider, vault, _ = start(tmp_path)
    hub = write(vault, HUB, note(type="hub"))
    planted = "sk" + "-" + "X" * 24
    patch = {"add_open_items": [{"text": planted, "owner": "maintainer"}]}
    result = call(provider, "capture", **hub_args(hub_patch=patch))
    assert "looks like it may contain a secret" in result["error"]
    assert planted not in json.dumps(result)
    assert not (hub.parent / "_drafts").exists()


@pytest.mark.parametrize("raw", [b"{broken", b"[]", b"\xff", b'{"read_only":true,"read_only":false}'])
def test_save_config_refuses_bad_existing_json(tmp_path, raw):
    module = load_plugin()
    provider = module.ObsidianVaultMemoryProvider()
    path = write(tmp_path, "obsidian_vault.json", raw)
    with pytest.raises(module.ConfigPolicyError, match="readable JSON object"):
        provider.save_config({"read_only": False}, str(tmp_path))
    assert path.read_bytes() == raw
    path.write_text('{"read_only": true}')
    provider.save_config({"refresh_seconds": 10}, str(tmp_path))
    assert json.loads(path.read_bytes()) == {"read_only": True, "refresh_seconds": 10}


@pytest.mark.parametrize("name,raw", [
    ("obsidian_vault.json", '{"read_only":true,"read_only":false}'),
    ("config.yaml", "plugins:\n  obsidian_vault:\n    read_only: true\n    read_only: false\n"),
])
def test_duplicate_config_keys_refused_by_worker_and_initializer(tmp_path, name, raw):
    provider, _, home = start(tmp_path)
    write(home, name, raw)
    args = {"content": "Keep a durable note."}
    assert "policy is invalid" in worker_call(provider, "--check-connectors", home, **args)["error"]
    with pytest.raises(RuntimeError, match="refused to start"):
        provider.initialize("duplicate-policy", hermes_home=str(home))
    assert "disabled" in call(provider, "read", path="AGENTS.md")["error"]


def test_duplicate_legal_hold_paths_fail_closed(tmp_path, monkeypatch):
    provider, vault, home = start(tmp_path, legal_hold_path="holds.json", capture_gate="off")
    held = "10-RAW/inbox/sealed.md"
    write(vault, held, "Sealed retention witness")
    write(home, "holds.json", '{"paths":["10-RAW/inbox/sealed.md"],"paths":[]}')
    assert "legal hold" in call(provider, "capture", target_path=held, content="Durable rule.")["error"]
    rebuild(provider, monkeypatch)
    config(home, vault, legal_hold_path="holds.json", read_only=True)
    provider.initialize("reader", hermes_home=str(home))
    assert "error" in call(provider, "read", path=held)
    assert call(provider, "search", query="retention witness")["count"] == 0


def test_read_only_hides_tool_and_invalid_boolean_empties_lanes(tmp_path):
    reader, vault, home = start(tmp_path, read_only=True)
    assert {s["name"] for s in reader.get_tool_schemas()} == {"obsidian_vault_read", "obsidian_vault_search"}
    assert "read-only" in call(reader, "capture", content="A durable rule.")["error"]
    assert "content" in call(reader, "read", path="AGENTS.md")
    config(home, vault, read_only=0)
    with pytest.raises(RuntimeError, match="read_only must be a boolean"):
        reader.initialize("malformed", hermes_home=str(home))
    assert reader._config["allow_paths"] == []
    assert reader._vault is None
    assert "error" in call(reader, "read", path="AGENTS.md")


def test_generated_privacy_checks_eof_and_capture_refuses_lane(tmp_path, monkeypatch):
    provider, vault, home = start(tmp_path, private_paths=["sealed-area/"])
    content = "Inventory bulletin " + "." * 225_000 + "\n[[" + "sealed-" + "area/entry]]\n"
    write(vault, PRIVATE_GENERATED, content)
    write(vault, PUBLIC_GENERATED, "Inventory bulletin")
    for key in ("target_path", "related_hub"):
        assert "Generated" in call(provider, "capture", content="A durable rule.", **{key: PUBLIC_GENERATED})["error"]
    rebuild(provider, monkeypatch)
    assert [r["path"] for r in provider._search("inventory bulletin")] == [PUBLIC_GENERATED]
    assert "error" in call(provider, "read", path=PRIVATE_GENERATED, max_chars=1000)
    assert call(provider, "read", path=PUBLIC_GENERATED)["content"] == "Inventory bulletin"
    config(home, vault, private_paths=["sealed-area/"], private_profiles=["default"])
    provider.initialize("granted", hermes_home=str(home))
    assert call(provider, "read", path=PRIVATE_GENERATED, max_chars=1000)["truncated"] is True
    assert {r["path"] for r in provider._search("inventory bulletin")} == {PUBLIC_GENERATED, PRIVATE_GENERATED}
    assert PRIVATE_GENERATED not in provider.prefetch("inventory bulletin")


def test_encoded_private_markers_in_generated_pages_are_fenced(tmp_path):
    provider, vault, _ = start(tmp_path, private_paths=["Private Notes/café/"])
    encoded_path = "00-SYSTEM/generated/Caf%C3%89.md"
    write(vault, PRIVATE_GENERATED, "Inventory witness [Archive](../PRIVATE%20NOTES/Caf%C3%A9/report.md)")
    write(vault, encoded_path, "Inventory witness")
    write(vault, PUBLIC_GENERATED, "Inventory witness")
    results = call(provider, "search", query="inventory witness")["results"]
    assert [r["path"] for r in results] == [PUBLIC_GENERATED]
    assert "error" in call(provider, "read", path=PRIVATE_GENERATED)
    assert "error" in call(provider, "read", path=encoded_path)
    assert call(provider, "read", path=PUBLIC_GENERATED)["content"] == "Inventory witness"


@pytest.mark.parametrize("broken", ["malformed", "dangling"])
def test_legal_hold_fail_closed_and_hidden_for_read_only(tmp_path, monkeypatch, broken):
    provider, vault, home = start(tmp_path, legal_hold_path="holds.json", capture_gate="enforce")
    rel = "10-RAW/inbox/lantern.md"
    hold = write(home, "holds.json", json.dumps({"paths": [rel]}))
    write(vault, rel, "Lantern retention evidence")
    assert "legal hold" in call(provider, "capture", target_path=rel, content="A durable rule.")["error"]
    assert not list(provider._index_path.parent.glob("capture_gate*.jsonl"))
    config(home, vault, legal_hold_path="holds.json", read_only=True)
    provider.initialize("held-reader", hermes_home=str(home))
    rebuild(provider, monkeypatch)
    assert "error" in call(provider, "read", path=rel)
    assert provider._search("retention evidence") == []
    assert "content" in call(provider, "read", path="AGENTS.md")

    if broken == "dangling":
        hold.unlink()
        hold.symlink_to(home / "missing.json")
    else:
        hold.write_text("{broken")
    config(home, vault, legal_hold_path="holds.json", capture_gate="off")
    provider.initialize("unreadable-hold", hermes_home=str(home))
    assert "legal hold" in call(provider, "capture", title="Other", content="A durable rule.", force_vault=True)["error"]
    config(home, vault, legal_hold_path="holds.json", legal_hold_fallback_paths=[rel], capture_gate="off")
    provider.initialize("fallback", hermes_home=str(home))
    assert "legal hold" in call(provider, "capture", target_path=rel, content="A durable rule.")["error"]
    assert call(provider, "capture", title="Other", content="A durable rule.")["status"] == "created"


def test_worker_rejects_removed_vault_path_switching_to_default(tmp_path, monkeypatch):
    provider, vault_a, home = start(tmp_path)
    vault_b = tmp_path / "default-vault"
    write(vault_b, "AGENTS.md", "Default vault policy\n")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_b))
    # Remove explicit vault_path from disk config so default/env vault takes effect.
    (home / "obsidian_vault.json").write_text("{}\n", encoding="utf-8")
    res = worker_call(provider, "--read", home, requested_path="AGENTS.md", max_chars=200)
    assert "Configured vault changed" in res["error"]
    cap = worker_call(provider, "--capture", home, content="Durable rule.")
    assert "Configured vault changed" in cap["error"]


def test_search_and_prefetch_refuse_revoked_private_access_on_disk(tmp_path, monkeypatch):
    provider, vault, home = start(
        tmp_path,
        private_paths=["private/"],
        private_profiles=["default"],
        private_autocontext_profiles=["default"],
    )
    write(vault, "private/secret.md", "Secret obsidian marker zebra")
    rebuild(provider, monkeypatch)
    assert any(r["path"] == "private/secret.md" for r in provider._search("zebra"))
    assert "zebra" in provider.prefetch("zebra")
    # Revoke private_profiles on disk without changing vault_path.
    config(home, vault, private_paths=["private/"], private_profiles=[])
    with pytest.raises(RuntimeError, match="policy changed"):
        provider._search("zebra")
    assert provider.prefetch("zebra") == ""


def test_generated_privacy_resolves_relative_links_to_private_paths(tmp_path):
    provider, vault, _ = start(tmp_path, private_paths=["00-SYSTEM/Private Notes/", "00-SYSTEM/R&D/"])
    multiline_ref = "00-SYSTEM/generated/multiline-ref.md"
    html_entity_ref = "00-SYSTEM/generated/html-entity.md"
    write(vault, PRIVATE_GENERATED, "Quarterly digest [Report](../Private%20Notes/report.md)")
    write(vault, multiline_ref, "Quarterly digest [Report]\n\n[Report]:\n  ../Private%20Notes/report.md\n")
    write(vault, html_entity_ref, 'Quarterly digest <a href="../R&amp;D/plan.md">Plan</a>')
    write(vault, PUBLIC_GENERATED, "Quarterly digest public summary")
    results = call(provider, "search", query="quarterly digest")["results"]
    assert [r["path"] for r in results] == [PUBLIC_GENERATED]
    for blocked in (PRIVATE_GENERATED, multiline_ref, html_entity_ref):
        assert "error" in call(provider, "read", path=blocked)
    assert call(provider, "read", path=PUBLIC_GENERATED)["content"] == "Quarterly digest public summary"


def test_hub_update_rejects_shortcut_reference_link_for_valid_as_of(tmp_path):
    provider, vault, _ = start(tmp_path)
    hub = "20-WIKI/projects/atlas-current-state.md"
    write(
        vault,
        hub,
        "---\nstatus: published\ntype: hub\nstate: current\n---\n# Atlas\n\n"
        "[Report]: https://example.com/r\n"
        "[Multiline]:\n  https://example.com/m\n",
    )
    for bullet in ("- [Report]", "- [Multiline]"):
        res = call(
            provider,
            "capture",
            category="project",
            kind="hub-update",
            target_path=hub,
            content="Updated citation only.",
            valid_as_of="2026-12-06",
            hub_patch={"add_status": [bullet]},
        )
        assert "valid_as_of" in res["error"]


def test_yaml_merge_overrides_allowed_while_duplicate_explicit_keys_rejected(tmp_path):
    vault = tmp_path / "vault"
    home = tmp_path / "home"
    write(vault, "AGENTS.md", "Policy\n")
    write(
        home,
        "config.yaml",
        "defaults: &defaults\n"
        "  read_only: true\n"
        "  max_prefetch_results: 4\n"
        "plugins:\n"
        "  obsidian_vault:\n"
        "    <<: *defaults\n"
        f"    vault_path: {vault}\n"
        "    max_prefetch_results: 6\n",
    )
    provider = load_plugin().ObsidianVaultMemoryProvider()
    provider.initialize("merge-ok", hermes_home=str(home))
    assert provider._is_read_only() is True
    assert provider._config["max_prefetch_results"] == 6

    # Chained/reused YAML merge anchors with overrides must also succeed.
    write(
        home,
        "config.yaml",
        "base: &base\n"
        "  read_only: true\n"
        "profile: &profile\n"
        "  <<: *base\n"
        "  read_only: false\n"
        "plugins:\n"
        "  obsidian_vault:\n"
        "    <<: *profile\n"
        f"    vault_path: {vault}\n",
    )
    provider.initialize("chained-merge-ok", hermes_home=str(home))
    assert provider._is_read_only() is False

    # Inline merge mapping with duplicate keys must still fail closed.
    write(
        home,
        "config.yaml",
        "plugins:\n"
        "  obsidian_vault:\n"
        "    <<: {read_only: true, read_only: false}\n"
        f"    vault_path: {vault}\n",
    )
    with pytest.raises(RuntimeError, match="refused to start"):
        provider.initialize("merge-dup", hermes_home=str(home))
