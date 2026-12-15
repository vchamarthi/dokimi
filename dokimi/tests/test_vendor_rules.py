# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Vendor rulebook contracts documented in docs/reach-matrix.md and repo-evaluation-contract.md."""

from datetime import date, timedelta

import pytest
import yaml

from dokimi.repos.source import WorkTree
from dokimi.repos.vendor_rules import PACKS, packs, read_pack
from dokimi.repos.vendor_rules.refresh import dump, propose, snapshot
from dokimi.repos.vendor_rules.scan import scan_rules
from dokimi.utils import InputError

DAY = date(2026, 12, 2)


def scan(tmp_path, files, repository=None, today=DAY):
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return scan_rules(WorkTree(tmp_path), repository, today)


def test_format_detection_and_staleness_on_shared_and_vendor_specific_files(tmp_path):
    result = scan(tmp_path, {"AGENTS.md": "portable", ".github/instructions/ui.instructions.md": "no scope"},
                  today=DAY + timedelta(days=8))
    assert result["targets"] == ["generic", "github-copilot"]
    rows = result["files"]
    copilot = next(row for row in rows if row["rule"] == "path-instructions")
    assert copilot["suggestions"] == ["Set applyTo to a nonempty string.", "unverified since 2026-12-02"]
    assert copilot["source"].startswith("https://raw.githubusercontent.com/github/docs/")
    assert next(row for row in rows if row["vendor"] == "generic")["suggestions"] == []
    assert "codex" in result["compatible_vendors"]


def test_active_chain_uses_override_utf8_bytes_and_skips_empty_files(tmp_path):
    result = scan(tmp_path, {"AGENTS.md": "a" * 32000, "sub/AGENTS.md": "b" * 2000,
                             "sub/AGENTS.override.md": "é" * 385, "other/AGENTS.md": " "})
    observed = [(row["path"], row["suggestions"]) for row in result["files"]
                if row["vendor"] == "codex" and row["suggestions"]]
    assert len(observed) == 1
    assert observed[0][0] == "sub/AGENTS.override.md"
    assert "32770 bytes across AGENTS.md, sub/AGENTS.override.md" in observed[0][1][0]


def test_kiro_accepts_glob_lists_and_checks_only_conditional_rules(tmp_path):
    result = scan(tmp_path, {".kiro/steering/ui.md": "---\ninclusion: fileMatch\nfileMatchPattern: ['*.ts']\n---",
                             ".kiro/steering/ops.md": "---\ninclusion: manual\n---",
                             ".kiro/steering/empty.md": "---\ninclusion: fileMatch\n---"})
    bad = [r for r in result["files"] if r["suggestions"]]
    assert [(r["path"], r["suggestions"]) for r in bad] == [
        (".kiro/steering/empty.md", ["Set fileMatchPattern to a nonempty string."])]


def test_catalog_rules_require_catalog_identity(tmp_path):
    files = {"skills/sample/SKILL.md": "---\nname: sample\ndescription: Demonstrate the rule\n---\n"}
    general = scan(tmp_path, files, "https://example.com/amd/skills")
    assert general["targets"] == ["agent-skills"]
    amd = scan(tmp_path, files, "https://github.com/AMD/skills.git")
    assert amd["targets"] == ["agent-skills", "amd"]
    assert next(r for r in amd["files"] if r["vendor"] == "amd")["suggestions"] == ["Include skill-card.md beside the skill.",
                                               "Include evals/evals.json beside the skill."]


def test_syntax_file_extension_and_skill_field_diagnostics(tmp_path):
    result = scan(tmp_path, {"gemini-extension.json": "[]", ".cursor/rules/editor.md": "rule",
                             ".cline/skills/tool/SKILL.md": "---\nname: other\ndescription: x\n---"})
    messages = {r["vendor"]: " ".join(r["suggestions"]) for r in result["files"]}
    assert "JSON object" in messages["gemini"]
    assert ".mdc" in messages["cursor"]
    assert "directory name 'tool'" in messages["cline"]


def test_every_pack_validates_and_quotes_a_fetched_passage():
    assert len(packs()) == 15
    assert all(vendor == data["vendor"] for vendor, data in packs().items())
    for data in packs().values():
        assert data["cadence_days"] == (1 if data["change_dates"] >= 12 else 7 if data["change_dates"] >= 3 else 28)
        for rule in data["rules"]:
            assert rule["applies_to"]
            assert any(rule["quote"] in passage for passage in data["sources"][rule["source"]]["passages"])


def test_rejects_a_pack_with_invented_evidence_or_missing_metadata(tmp_path):
    pack = yaml.safe_load((PACKS / "generic.yaml").read_text())
    path = tmp_path / "generic.yaml"
    pack["rules"][0]["quote"] = "a change the vendor never made"
    path.write_text(dump(pack))
    with pytest.raises(InputError, match="unattested quote"):
        read_pack(path)
    del pack["rules"][0]["verified"]
    path.write_text(dump(pack))
    with pytest.raises(InputError, match="required property"):
        read_pack(path)


def test_refresh_proposes_evidence_and_budget_without_writing_any_pack():
    pack = packs()["codex"]
    original = (PACKS / "codex.yaml").read_bytes()
    pages = {s["url"]: "\n".join(s["passages"]).replace("32 KiB by default", "48 KiB by default")
             for s in pack["sources"].values()}
    patch, notes = propose("codex", pack, DAY + timedelta(days=1), pages.__getitem__)
    assert "48 KiB by default" in patch and "+  budget: 49152" in patch
    assert "+  verified: '2026-12-03'" in patch
    assert any("changed section" in note for note in notes)
    assert (PACKS / "codex.yaml").read_bytes() == original
    assert pack["rules"][0]["budget"] == 32768


def test_refresh_blocks_an_empty_section_and_distinguishes_unrelated_edits():
    data = packs()["amazon-q"]
    source = data["sources"]["q"]
    with pytest.raises(ValueError, match="section missing"):
        propose("amazon-q", data, DAY, lambda url: "# Unrelated")
    raw = "\n".join(source["passages"]) + "\nTypographic change elsewhere."
    patch, notes = propose("amazon-q", data, DAY, lambda url: raw)
    assert notes == [f"changed outside selected passages: {source['url']}"]
    assert "+    sha256:" in patch
    assert snapshot("<p>Rule <b>one</b></p><script>no</script>", "html", "Rule")[1] == ["Rule one"]


def test_refresh_command_runs_only_the_due_packs_and_rejects_unknown_vendor(monkeypatch, capsys):
    from datetime import datetime, timezone

    from dokimi.cli import build_parser
    from dokimi.commands import rules as command
    from dokimi.repos.vendor_rules import refresh

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 3, tzinfo=timezone.utc)

    calls = []
    monkeypatch.setattr(command, "datetime", Clock)

    def proposal(vendor, data, today):
        calls.append(vendor)
        return f"{vendor} patch\n", ["review the source"]

    monkeypatch.setattr(refresh, "propose", proposal)
    args = build_parser().parse_args(["rules", "refresh", "--due"])
    args.func(args)
    assert set(calls) == {v for v, data in packs().items() if date(2026, 12, 3).toordinal() % data["cadence_days"] == 0}
    output = capsys.readouterr()
    assert "codex patch" in output.out and "review the source" in output.err
    args.vendor = ["invalid"]
    with pytest.raises(InputError, match="Unknown rule pack"):
        args.func(args)


def test_one_failed_fetch_preserves_other_vendor_proposals(monkeypatch, capsys):
    import httpx

    from dokimi.cli import build_parser
    from dokimi.repos.vendor_rules import refresh

    def proposal(vendor, pack, today):
        if vendor == "codex":
            raise httpx.ConnectError("vendor offline")
        return "second patch\n", []

    monkeypatch.setattr(refresh, "propose", proposal)
    args = build_parser().parse_args(["rules", "refresh", "--vendor", "codex", "--vendor", "gemini"])
    with pytest.raises(InputError, match="codex: vendor offline"):
        args.func(args)
    assert capsys.readouterr().out == "second patch\n"


def test_optional_claude_skill_fields_and_invalid_frontmatter(tmp_path):
    result = scan(tmp_path, {".claude/skills/check/SKILL.md": "---bad\nsteps",
                             ".claude/skills/ok/SKILL.md": "---\nargument-hint: target\n---\nsteps"})
    rows = {r["path"]: r for r in result["files"] if r["vendor"] == "claude-code"}
    assert "complete YAML frontmatter" in rows[".claude/skills/check/SKILL.md"]["suggestions"][0]
    assert not rows[".claude/skills/ok/SKILL.md"]["suggestions"]


def test_a_new_required_spec_field_is_proposed_with_its_source_row():
    pack = packs()["agent-skills"]
    sources = {s["url"]: "\n".join(s["passages"]) for s in pack["sources"].values()}
    url = pack["sources"]["spec"]["url"]
    sources[url] += "\n| `revision` | Yes | Revision as an integer. |"
    patch, _ = propose("agent-skills", pack, DAY, sources.__getitem__)
    assert "+    revision: '| `revision` | Yes |'" in patch
    assert "Revision as an integer." in patch
    assert "revision" not in pack["rules"][0]["required_keys"]


def test_default_cli_scans_a_vendor_only_repository(tmp_path, capsys):
    import json

    from dokimi.cli import build_parser

    file = tmp_path / ".kiro/steering/python.md"
    file.parent.mkdir(parents=True)
    file.write_text("---\ninclusion: fileMatch\n---\nUse Python.", encoding="utf-8")
    args = build_parser().parse_args(["repo", "scan", str(tmp_path), "--json", "--fail-on", "fail"])
    args.func(args)
    result = json.loads(capsys.readouterr().out)["data"]
    assert result["files"] == [".kiro/steering/python.md"]
    assert result["incomplete"] is False
    assert result["vendor_rules"]["targets"] == ["kiro"]
    row = result["vendor_rules"]["files"][0]
    assert "Set fileMatchPattern to a nonempty string." in row["suggestions"]
    assert row["source"] == "https://kiro.dev/docs/steering/"


def test_activation_values_follow_the_matching_vendor(tmp_path):
    result = scan(tmp_path, {".windsurf/rules/good.md": "---\ntrigger: glob\n---",
                             ".windsurf/rules/bad.md": "---\ntrigger: fileMatch\n---",
                             ".kiro/steering/kiro.md": "---\ninclusion: glob\n---"})
    messages = {row["path"]: row["suggestions"] for row in result["files"]}
    assert messages[".windsurf/rules/good.md"] == []
    assert "always_on, manual, model_decision, agent, glob" in messages[".windsurf/rules/bad.md"][0]
    assert "always, manual, fileMatch, auto" in messages[".kiro/steering/kiro.md"][0]


@pytest.mark.parametrize("vendor,folder", [("cursor", ".cursor"), ("kiro", ".kiro"), ("windsurf", ".devin")])
def test_vendor_skill_metadata_is_checked_at_its_own_discovery_path(tmp_path, vendor, folder):
    file = f"{folder}/skills/demo/SKILL.md"
    result = scan(tmp_path, {file: "---\nname: demo\n---\nDemo."})
    row = next(row for row in result["files"] if row["vendor"] == vendor)
    assert row["suggestions"] == ["Set description to a nonempty string."]
    assert row["source"] == packs()[vendor]["sources"][next(
        rule["source"] for rule in packs()[vendor]["rules"] if rule["id"] == "skill")]["url"]


def test_refresh_shows_a_changed_field_row_even_when_headings_and_rule_quotes_stay_the_same():
    pack = packs()["claude-code"]
    pages = {s["url"]: "\n".join(s["passages"]) for s in pack["sources"].values()}
    url = pack["sources"]["skills"]["url"]
    pages[url] = pages[url].replace("Accepts `bash` (default) or `powershell`.",
                                    "Defaults to PowerShell on Windows without Git Bash.")
    patch, notes = propose("claude-code", pack, DAY, pages.__getitem__)
    added = " ".join(line[1:].strip() for line in patch.splitlines() if line.startswith("+"))
    assert "PowerShell on Windows without Git Bash" in added
    assert f"changed section: {url}" in notes


@pytest.mark.parametrize("folder,repository", [
    ("skills", None),
    ("skills", "https://github.com/NVIDIA/skills"),
    (".gemini/skills", None),
    (".agents/skills", None),
])
@pytest.mark.parametrize("content,expected", [
    ("Only body text.", {"Set name to a nonempty string.", "Set description to a nonempty string."}),
    ("---\nname: 42\ndescription: []\n---\nBody.",
     {"Set name to a nonempty string.", "Set description to a nonempty string.",
      "Use the skill directory name 'demo' in the name field."}),
    ("---\nname: wrong\ndescription: Test\n---\nBody.", {"Use the skill directory name 'demo' in the name field."}),
])
def test_vendor_matches_retain_standard_skill_checks(tmp_path, folder, repository, content, expected):
    """The standard skill requirements survive discovery by a vendor without an explicit override."""
    result = scan(tmp_path, {f"{folder}/demo/SKILL.md": content}, repository)
    standard = next(r for r in result["files"] if r["vendor"] == "agent-skills")
    assert set(standard["suggestions"]) == expected


def test_claude_optional_fields_explicitly_override_standard_validation(tmp_path):
    result = scan(tmp_path, {".claude/skills/demo/SKILL.md": "---\nargument-hint: target\n---\nSteps."})
    assert not any(r["vendor"] == "agent-skills" for r in result["files"])
    assert next(r for r in result["files"] if r["vendor"] == "claude-code")["suggestions"] == []


@pytest.mark.parametrize("preferred,expected", [
    (False, {"AGENTS.md", ".junie/playbook.md", ".junie/rules/python.md"}),
    (True, {".junie/AGENTS.md"}),
])
def test_junie_prefers_its_agents_file_over_project_and_legacy_guidance(tmp_path, preferred, expected):
    """The Junie pack's recorded guidelines source orders preferred, combined and legacy formats."""
    files = {p: "Use Python." for p in ["AGENTS.md", ".junie/playbook.md", ".junie/rules/python.md",
                                       ".junie/guidelines.md", ".junie/guidelines/python.md"]}
    if preferred:
        files[".junie/AGENTS.md"] = "Use Python."
    result = scan(tmp_path, files)
    assert {r["path"] for r in result["files"] if r["vendor"] == "junie"} == expected


def test_devin_global_rule_takes_precedence_and_both_rule_directories_load(tmp_path):
    """The windrules passage says only Devin's global loads, and both rules directories load."""
    paths = {".devin/global_rules.md", ".windsurf/global_rules.md", ".devin/rules/a.md", ".windsurf/rules/b.md"}
    result = scan(tmp_path, dict.fromkeys(paths, "Use Python."))
    assert {r["path"] for r in result["files"] if r["vendor"] == "windsurf"} == paths - {".windsurf/global_rules.md"}


def test_refresh_json_prints_one_envelope_with_each_proposal(monkeypatch, capsys):
    import json

    from dokimi.cli import main
    from dokimi.repos.vendor_rules import refresh

    monkeypatch.setattr(refresh, "propose", lambda vendor, data, today: (f"{vendor} patch\n", ["review it"]))
    monkeypatch.setattr("sys.argv", ["dokimi", "rules", "refresh", "--vendor", "codex", "--json"])
    main()  # a success returns; any exit would raise SystemExit and fail the test
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema_version"] == "cli_output.v1" and doc["kind"] == "rules refresh"
    assert doc["data"]["proposals"] == [{"vendor": "codex", "patch": "codex patch\n", "notes": ["review it"]}]
