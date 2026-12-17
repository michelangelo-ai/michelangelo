#!/usr/bin/env python3
"""Tests for release_announce.py. Run: python3 .github/scripts/release_announce_test.py"""

import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import release_announce as ra  # noqa: E402

# Shaped like a cliff-release.toml release body (see v0.13.0).
NOTES = """
## What's Changed

- Merge release/v0.12 back to main @alice (#2232)
- sandbox: add opt-in object-store backend @bob (#2189)

## ⚠ Breaking Changes

- fix(trainer)!: support "string" column dtype and reject unknown dtypes @alice (#2256)

## 🚀 Features

<details><summary>3 changes</summary>

- feat(helm): add LiteLLM gateway wrapper chart @carol (#1808)
- feat(go): add pluggable bearer-token auth @dave (#2199)
- feat(ui): add PipelineRun columns @alice (#2180)

</details>

## 🐛 Bug Fixes

- fix(trainer)!: support "string" column dtype and reject unknown dtypes @alice (#2256)
- fix(ci): pin the runner image @erin (#2300)

## 🔧 CI / Build

- chore(deps): bump @types/node from 20 to 22 @dependabot[bot] (#2310)
- ci: no author or PR here

**Full Changelog**: https://github.com/michelangelo-ai/michelangelo/compare/v0.12.0...v0.13.0
"""

RELEASE = {
    "tag_name": "v0.13.0",
    "html_url": "https://github.com/michelangelo-ai/michelangelo/releases/tag/v0.13.0",
    "published_at": "2026-11-05T01:35:00Z",
    "body": NOTES,
}


def all_text(payload):
    return json.dumps(payload, ensure_ascii=False)


class ParseNotesTest(unittest.TestCase):
    def setUp(self):
        self.sections = ra.parse_notes(NOTES)

    def test_counts_per_section(self):
        counts = {key: len(items) for key, items in self.sections.items()}
        self.assertEqual(counts, {"other": 2, "breaking": 1, "features": 3, "fixes": 2, "ci": 2})

    def test_item_fields(self):
        self.assertEqual(self.sections["breaking"][0], {
            "title": 'fix(trainer)!: support "string" column dtype and reject unknown dtypes',
            "author": "alice",
            "pr": "2256",
        })

    def test_at_sign_inside_a_title_is_not_an_author(self):
        item = self.sections["ci"][0]
        self.assertEqual(item["title"], "chore(deps): bump @types/node from 20 to 22")
        self.assertEqual(item["author"], "dependabot[bot]")
        self.assertEqual(item["pr"], "2310")

    def test_item_without_author_or_pr(self):
        self.assertEqual(self.sections["ci"][1], {"title": "ci: no author or PR here", "author": None, "pr": None})

    def test_contributors_skip_bots_and_duplicates(self):
        self.assertEqual(ra.contributors(self.sections), ["alice", "bob", "carol", "dave", "erin"])

    def test_unknown_heading_counts_as_other(self):
        self.assertEqual(ra.parse_notes("## 🧪 Testing\n\n- test: x @a (#1)\n"),
                         {"other": [{"title": "test: x", "author": "a", "pr": "1"}]})


class PayloadTest(unittest.TestCase):
    def build(self, notes=NOTES, first_timers=("erin",)):
        return ra.announcement_payload("v0.13.0", dict(RELEASE, body=notes), ra.parse_notes(notes),
                                       list(first_timers), "C0123456789")

    def test_shape(self):
        payload = self.build()
        self.assertEqual(payload["channel"], "C0123456789")
        self.assertFalse(payload["unfurl_links"])
        self.assertEqual(payload["blocks"][0]["text"]["text"], ":rocket: Michelangelo v0.13.0 is out")
        summary = payload["blocks"][1]["text"]["text"]
        self.assertIn("Released November 5, 2026, with 3 new features, 2 bug fixes and "
                      "4 other changes (docs, CI and maintenance).", summary)

    def test_breaking_changes_are_listed_with_pr_links(self):
        text = all_text(self.build())
        self.assertIn("Breaking changes", text)
        self.assertIn('Support \\"string\\" column dtype and reject unknown dtypes '
                      "(<https://github.com/michelangelo-ai/michelangelo/pull/2256|#2256>)", text)

    def test_no_breaking_or_security_sections_when_empty(self):
        text = all_text(self.build(notes="## 🚀 Features\n\n- feat: one @a (#1)\n"))
        self.assertNotIn("Breaking", text)
        self.assertNotIn("Security", text)

    def test_long_lists_are_cut_with_a_pointer_to_the_notes(self):
        notes = "## ⚠ Breaking Changes\n\n" + "".join(f"- feat!: change {n} @a (#{n})\n" for n in range(8))
        text = self.build(notes=notes)["blocks"][2]["text"]["text"]
        self.assertEqual(text.count("• "), ra.MAX_LISTED)
        self.assertIn("…and 3 more in the <", text)

    def test_security_section(self):
        text = all_text(self.build(notes="## 🔒 Security\n\n- fix(deps): bump x for CVE-2026-1 @a (#9)\n"))
        self.assertIn("1 security fix", text)
        self.assertIn("Security fixes", text)

    def test_thanks_and_first_timers(self):
        context = self.build()["blocks"][-1]["elements"][0]["text"]
        self.assertIn("Thanks to the 5 people who contributed", context)
        self.assertIn("first-time contributors <https://github.com/erin|@erin>.", context)

    def test_no_first_timer_sentence_when_there_are_none(self):
        self.assertNotIn("first-time", all_text(self.build(first_timers=())))

    def test_install_lines(self):
        text = all_text(self.build())
        self.assertIn("pip install --upgrade michelangelo==0.13.0", text)
        self.assertIn("oci://ghcr.io/michelangelo-ai/michelangelo/charts/michelangelo", text)
        self.assertIn("ghcr.io/michelangelo-ai/apiserver:0.13.0", text)
        self.assertIn("`@michelangelo-ai/core@0.13.0` and `@michelangelo-ai/rpc@0.13.0`", text)

    def test_titles_cannot_ping_or_inject_links(self):
        notes = "## 🚀 Features\n\n- feat: <!channel> look <https://evil.example|here> & more @a (#1)\n"
        text = all_text(self.build(notes=notes))
        self.assertNotIn("<!channel>", text)
        self.assertNotIn("<https://evil.example", text)
        self.assertIn("&lt;!channel&gt;", ra.display_title("feat: <!channel>"))
        self.assertEqual(ra.display_title("fix: a & b"), "A &amp; b")

    def test_long_titles_are_truncated(self):
        title = ra.display_title("feat: " + "x" * 300)
        self.assertEqual(len(title), ra.MAX_TITLE)
        self.assertTrue(title.endswith("…"))


class HeldPayloadTest(unittest.TestCase):
    def test_lists_missing_pieces_and_links_the_run(self):
        payload = ra.held_payload("v0.14.0", ["image ghcr.io/michelangelo-ai/ui:0.14.0", "npm <x>"],
                                  "https://github.com/r/actions/runs/1", "C0123456789")
        self.assertIn("• image ghcr.io/michelangelo-ai/ui:0.14.0", payload["text"])
        self.assertIn("• npm &lt;x&gt;", payload["text"])
        self.assertIn("<https://github.com/r/actions/runs/1|this run>", payload["text"])


class ValidationTest(unittest.TestCase):
    def test_only_final_tags(self):
        ra.check_tag("v0.14.0")
        for bad in ("v0.14.0-rc.1", "0.14.0", "v0.14", "v0.14.0; echo hi", "v0.14.0\n"):
            with self.subTest(tag=bad), self.assertRaises(SystemExit):
                ra.check_tag(bad)

    def test_channel_must_be_a_slack_id(self):
        ra.check_channel("C0BER0RCQ8P")
        for bad in ("C_NOT_AN_ID", "#michelangelo-releases", "", "c0ber0rcq8p"):
            with self.subTest(channel=bad), self.assertRaises(SystemExit):
                ra.check_channel(bad)


class FirstTimersTest(unittest.TestCase):
    def test_only_people_with_no_earlier_merged_pr(self):
        counts = {"alice": 12, "erin": 0}
        queries = []

        def search(path):
            queries.append(path)
            return {"total_count": next(v for k, v in counts.items() if f"author%3A{k}" in path)}

        self.assertEqual(ra.first_time_contributors(["alice", "erin"], "2026-10-05", search, pause=0), ["erin"])
        self.assertIn("merged%3A%3C2026-10-05", queries[0])

    def test_failed_search_is_not_a_first_timer(self):
        self.assertEqual(ra.first_time_contributors(["alice"], "2026-10-05", lambda path: None, pause=0), [])

    def test_previous_final_release_date(self):
        releases = [
            {"tag_name": "v0.13.0", "published_at": "2026-11-05T01:35:00Z"},
            {"tag_name": "v0.13.0-rc.2", "published_at": "2026-11-04T19:18:00Z", "prerelease": True},
            {"tag_name": "v0.12.0", "published_at": "2026-10-05T16:34:00Z"},
            {"tag_name": "v0.11.0", "published_at": "2026-09-21T10:00:00Z"},
        ]
        self.assertEqual(ra.previous_final_release_date("v0.13.0", releases), "2026-10-05")
        self.assertIsNone(ra.previous_final_release_date("v0.11.0", releases))
        self.assertIsNone(ra.previous_final_release_date("v9.9.9", releases))


class MissingArtifactsTest(unittest.TestCase):
    def test_everything_published(self):
        with mock.patch.object(ra, "github_get", return_value=RELEASE), \
             mock.patch.object(ra, "url_exists", return_value=True), \
             mock.patch.object(ra, "ghcr_has", return_value=True):
            self.assertEqual(ra.missing_artifacts("v0.13.0"), [])

    def test_reports_each_missing_piece(self):
        with mock.patch.object(ra, "github_get", return_value=dict(RELEASE, body="")), \
             mock.patch.object(ra, "url_exists", return_value=False), \
             mock.patch.object(ra, "ghcr_has", side_effect=lambda repo, tag: not repo.endswith("/ui")):
            self.assertEqual(ra.missing_artifacts("v0.13.0"), [
                "release notes for v0.13.0",
                "PyPI package michelangelo 0.13.0",
                "image ghcr.io/michelangelo-ai/ui:0.13.0",
                "npm package @michelangelo-ai/core@0.13.0",
                "npm package @michelangelo-ai/rpc@0.13.0",
            ])

    def test_no_release_yet(self):
        with mock.patch.object(ra, "github_get", return_value=None), \
             mock.patch.object(ra, "url_exists", return_value=True), \
             mock.patch.object(ra, "ghcr_has", return_value=True):
            self.assertEqual(ra.missing_artifacts("v0.14.0"), ["GitHub Release v0.14.0"])


class CommandsTest(unittest.TestCase):
    def test_wait_times_out_and_writes_the_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(ra, "missing_artifacts", return_value=["npm package x@1.0.0"]), \
             mock.patch.object(ra.time, "sleep"):
            missing_file = pathlib.Path(tmp) / "missing.txt"
            code = ra.main(["wait", "--tag", "v1.0.0", "--timeout", "0", "--missing-file", str(missing_file)])
            self.assertEqual(code, 1)
            self.assertEqual(missing_file.read_text(), "npm package x@1.0.0\n")

    def test_wait_succeeds_once_published(self):
        with mock.patch.object(ra, "missing_artifacts", side_effect=[["a"], []]), \
             mock.patch.object(ra.time, "sleep") as sleep:
            self.assertEqual(ra.main(["wait", "--tag", "v1.0.0", "--timeout", "600", "--interval", "60"]), 0)
            sleep.assert_called_once_with(60)

    def test_build_refuses_a_bad_channel_id(self):
        with self.assertRaises(SystemExit):
            ra.main(["build", "--tag", "v1.0.0", "--channel", "C_NOT_AN_ID", "--out", "x.json"])


if __name__ == "__main__":
    unittest.main()
