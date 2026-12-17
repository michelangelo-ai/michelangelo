#!/usr/bin/env python3
"""Announce a Michelangelo release in Slack once it is fully published.

Used by .github/workflows/release-announce.yml:

  wait   Poll until everything a user needs for the release is published: the
         GitHub Release and its notes, the PyPI package, the four container
         images, the Helm chart and the npm packages. Exits 1, with the missing
         pieces written to --missing-file, if they aren't all out in time.
  build  Write the chat.postMessage payload for the announcement.
  held   Write the payload telling maintainers the announcement is held.

Only final releases (vX.Y.Z) are announced. Standard library only, so the
workflow needs no install step.
"""

import argparse
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

REPO = os.environ.get("GITHUB_REPOSITORY", "michelangelo-ai/michelangelo")
GITHUB_API = "https://api.github.com"
PYPI_PACKAGE = "michelangelo"
IMAGES = ("apiserver", "controllermgr", "worker", "ui")
HELM_CHART = "michelangelo-ai/michelangelo/charts/michelangelo"
NPM_PACKAGES = ("@michelangelo-ai/core", "@michelangelo-ai/rpc")
DOCS_URL = "https://michelangelo-ai.org"
DISCUSSIONS_URL = f"https://github.com/{REPO}/discussions"
MAX_LISTED = 5
MAX_TITLE = 110

FINAL_TAG = re.compile(r"^v\d+\.\d+\.\d+\Z")
SLACK_CHANNEL_ID = re.compile(r"^[CG][A-Z0-9]{8,}\Z")
MANIFEST_TYPES = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))

# Section headings that cliff-release.toml writes into the GitHub Release body.
SECTIONS = {
    "breaking": "Breaking Changes",
    "features": "Features",
    "fixes": "Bug Fixes",
    "security": "Security",
    "docs": "Documentation",
    "ci": "CI / Build",
    "other": "What's Changed",
}
# "- <title> @<author> (#<pr>)", where the author and PR number are optional.
ITEM = re.compile(
    r"^- (?P<title>.+?)"
    r"(?: @(?P<author>[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\[bot\])?))?"
    r"(?: \(#(?P<pr>\d+)\))?\s*$"
)
CONVENTIONAL_PREFIX = re.compile(r"^[A-Za-z]+(?:\([^)]*\))?!?:\s*")
BOTS = {"dependabot", "github-actions", "renovate"}


# --- HTTP ---------------------------------------------------------------------

def _open(url, headers=None, method="GET"):
    request = urllib.request.Request(url, headers=headers or {}, method=method)
    request.add_header("User-Agent", "michelangelo-release-announce")
    return urllib.request.urlopen(request, timeout=30)


def url_exists(url, headers=None, method="GET"):
    """True on a 2xx response. Any error counts as "not there yet"."""
    try:
        with _open(url, headers, method) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, TimeoutError) as error:
        if not (isinstance(error, urllib.error.HTTPError) and error.code == 404):
            print(f"  {url}: {error}", file=sys.stderr)
        return False


def github_get(path):
    """GET a GitHub API path. Returns parsed JSON, or None on any error."""
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with _open(GITHUB_API + path, headers) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        print(f"  GitHub API {path}: {error}", file=sys.stderr)
        return None


def ghcr_has(repository, tag):
    """True if ghcr.io serves <repository>:<tag> to anonymous clients."""
    try:
        with _open(f"https://ghcr.io/token?scope=repository:{repository}:pull") as response:
            token = json.load(response)["token"]
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as error:
        print(f"  ghcr.io token for {repository}: {error}", file=sys.stderr)
        return False
    return url_exists(
        f"https://ghcr.io/v2/{repository}/manifests/{tag}",
        {"Authorization": f"Bearer {token}", "Accept": MANIFEST_TYPES},
        method="HEAD",
    )


# --- What's published ---------------------------------------------------------

def missing_artifacts(tag):
    """Names of the release's pieces that aren't published yet."""
    version = tag[1:]
    missing = []
    release = github_get(f"/repos/{REPO}/releases/tags/{tag}")
    if not release or release.get("draft"):
        missing.append(f"GitHub Release {tag}")
    elif "## " not in (release.get("body") or ""):
        missing.append(f"release notes for {tag}")
    if not url_exists(f"https://pypi.org/pypi/{PYPI_PACKAGE}/{version}/json"):
        missing.append(f"PyPI package {PYPI_PACKAGE} {version}")
    for image in IMAGES:
        if not ghcr_has(f"michelangelo-ai/{image}", version):
            missing.append(f"image ghcr.io/michelangelo-ai/{image}:{version}")
    if not ghcr_has(HELM_CHART, version):
        missing.append(f"Helm chart oci://ghcr.io/{HELM_CHART} {version}")
    for package in NPM_PACKAGES:
        if not url_exists(f"https://registry.npmjs.org/{package.replace('/', '%2f')}/{version}"):
            missing.append(f"npm package {package}@{version}")
    return missing


# --- Release notes ------------------------------------------------------------

def parse_notes(body):
    """Group the release-notes bullets by section: {key: [{title, author, pr}]}."""
    sections = {}
    current = None
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            heading = line[3:].strip()
            current = next((key for key, name in SECTIONS.items() if heading.endswith(name)), "other")
            sections.setdefault(current, [])
        elif current and line.startswith("- "):
            match = ITEM.match(line)
            if match:
                sections[current].append(match.groupdict())
    return sections


def contributors(sections):
    """Everyone credited in the notes, minus bots, sorted case-insensitively."""
    logins = {
        item["author"]
        for items in sections.values()
        for item in items
        if item["author"] and not (item["author"].endswith("[bot]") or item["author"] in BOTS)
    }
    return sorted(logins, key=str.lower)


def previous_final_release_date(tag, releases):
    """Publish date (YYYY-MM-DD) of the newest final release before `tag`."""
    current = next((r for r in releases if r.get("tag_name") == tag), None)
    if not current or not current.get("published_at"):
        return None
    earlier = [
        r["published_at"] for r in releases
        if FINAL_TAG.match(r.get("tag_name", "")) and not r.get("draft") and not r.get("prerelease")
        and r.get("published_at") and r["published_at"] < current["published_at"]
    ]
    return max(earlier)[:10] if earlier else None


def first_time_contributors(logins, before_date, search=github_get, pause=2.5):
    """Logins with no merged PR in the repo before `before_date`.

    Uses the search API (30 requests a minute). If a search fails, that person
    is left out rather than wrongly welcomed as new.
    """
    first = []
    for login in logins:
        query = f"repo:{REPO} is:pr is:merged author:{login} merged:<{before_date}"
        result = search("/search/issues?per_page=1&q=" + urllib.parse.quote(query))
        if result is not None and result.get("total_count") == 0:
            first.append(login)
        time.sleep(pause)
    return first


# --- Slack payloads -----------------------------------------------------------

def escape(text):
    """Slack mrkdwn escaping. Stops a PR title from forming <!channel> or a link."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def display_title(title):
    title = CONVENTIONAL_PREFIX.sub("", title).strip()
    title = title[:1].upper() + title[1:]
    if len(title) > MAX_TITLE:
        title = title[:MAX_TITLE - 1].rstrip() + "…"
    return escape(title)


def plural(count, singular, plural_form=None):
    return f"{count} {singular if count == 1 else (plural_form or singular + 's')}"


def join_words(parts):
    if len(parts) < 3:
        return " and ".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def user_link(login):
    return f"<https://github.com/{login}|@{login}>"


def item_list(heading, items, release_url, note=None):
    lines = [heading + (f" {note}" if note else "")]
    for item in items[:MAX_LISTED]:
        pr = f" (<https://github.com/{REPO}/pull/{item['pr']}|#{item['pr']}>)" if item["pr"] else ""
        lines.append(f"• {display_title(item['title'])}{pr}")
    if len(items) > MAX_LISTED:
        lines.append(f"…and {len(items) - MAX_LISTED} more in the <{release_url}|release notes>")
    return {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}}


def announcement_payload(tag, release, sections, first_timers, channel):
    version = tag[1:]
    url = release["html_url"]
    published = datetime.strptime(release["published_at"][:10], "%Y-%m-%d")
    date = f"{published:%B} {published.day}, {published.year}"

    count = {key: len(sections.get(key, [])) for key in SECTIONS}
    parts = []
    if count["features"]:
        parts.append(plural(count["features"], "new feature"))
    if count["fixes"]:
        parts.append(plural(count["fixes"], "bug fix", "bug fixes"))
    if count["security"]:
        parts.append(plural(count["security"], "security fix", "security fixes"))
    other = count["docs"] + count["ci"] + count["other"]
    if other:
        parts.append(plural(other, "other change") + " (docs, CI and maintenance)")
    summary = f"Released {date}" + (f", with {join_words(parts)}." if parts else ".")

    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": f":rocket: Michelangelo {tag} is out", "emoji": True}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"{summary}\n<{url}|Read the release notes>"}},
    ]
    if sections.get("breaking"):
        blocks.append(item_list(":warning: *Breaking changes*", sections["breaking"], url,
                                "Please check these before you upgrade."))
    if sections.get("security"):
        blocks.append(item_list(":lock: *Security fixes*", sections["security"], url))
    blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "\n".join((
        "*Get it*",
        f"• Python SDK: `pip install --upgrade {PYPI_PACKAGE}=={version}`",
        f"• Helm chart: `oci://ghcr.io/{HELM_CHART}`, version `{version}`",
        f"• Container images: `ghcr.io/michelangelo-ai/{IMAGES[0]}:{version}`, and the same tag for "
        + join_words([f"`{image}`" for image in IMAGES[1:]]),
        "• npm: " + join_words([f"`{package}@{version}`" for package in NPM_PACKAGES]),
        f"• Go binaries and checksums: on the <{url}|release page>",
    ))}})

    people = contributors(sections)
    thanks = []
    if people:
        thanks.append(f"Thanks to the {plural(len(people), 'person', 'people')} who contributed to this release!")
    if first_timers:
        thanks.append("A special welcome to first-time contributors "
                      + join_words([user_link(login) for login in first_timers]) + ".")
    thanks.append(f"Questions or feedback? Join us in <{DISCUSSIONS_URL}|GitHub Discussions>. "
                  f"Docs: <{DOCS_URL}|michelangelo-ai.org>")
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": " ".join(thanks)}]})

    return {
        "channel": channel,
        "text": f"Michelangelo {tag} is out: {url}",
        "blocks": blocks,
        "unfurl_links": False,
        "unfurl_media": False,
    }


def held_payload(tag, missing, run_url, channel):
    listed = "\n".join(f"• {escape(item)}" for item in missing)
    return {
        "channel": channel,
        "text": (
            f":hourglass: *{tag}*: the public release announcement is held, because these "
            f"weren't published in time:\n{listed}\n"
            f"Once they're out, re-run the failed job in <{run_url}|this run>, "
            f"or run the Release Announce workflow by hand."
        ),
        "unfurl_links": False,
        "unfurl_media": False,
    }


# --- Commands -----------------------------------------------------------------

def check_tag(tag):
    if not FINAL_TAG.match(tag):
        sys.exit(f"error: {tag!r} is not a final release tag (vX.Y.Z); only final releases are announced")


def check_channel(channel):
    if not SLACK_CHANNEL_ID.match(channel):
        sys.exit(f"error: {channel!r} is not a Slack channel ID")


def write_json(path, payload):
    pathlib.Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def cmd_wait(args):
    check_tag(args.tag)
    deadline = time.monotonic() + args.timeout
    while True:
        missing = missing_artifacts(args.tag)
        if not missing:
            print(f"Everything for {args.tag} is published.")
            return 0
        print(f"Waiting for: {'; '.join(missing)}", flush=True)
        if time.monotonic() + args.interval > deadline:
            break
        time.sleep(args.interval)
    pathlib.Path(args.missing_file).write_text("\n".join(missing) + "\n")
    print(f"::error::Not published within {args.timeout}s: {'; '.join(missing)}")
    return 1


def cmd_build(args):
    check_tag(args.tag)
    check_channel(args.channel)
    release = github_get(f"/repos/{REPO}/releases/tags/{args.tag}")
    if not release:
        sys.exit(f"error: no GitHub Release for {args.tag}")
    sections = parse_notes(release.get("body") or "")
    first_timers = []
    releases = github_get(f"/repos/{REPO}/releases?per_page=100") or []
    before = previous_final_release_date(args.tag, releases)
    if before:
        first_timers = first_time_contributors(contributors(sections), before)
    write_json(args.out, announcement_payload(args.tag, release, sections, first_timers, args.channel))
    print(f"Wrote {args.out}")
    return 0


def cmd_held(args):
    check_tag(args.tag)
    check_channel(args.channel)
    missing = [line for line in pathlib.Path(args.missing_file).read_text().splitlines() if line.strip()]
    write_json(args.out, held_payload(args.tag, missing, args.run_url, args.channel))
    print(f"Wrote {args.out}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    wait = commands.add_parser("wait", help="wait until the release is fully published")
    wait.add_argument("--tag", required=True)
    wait.add_argument("--timeout", type=int, default=1800, help="seconds (default 1800)")
    wait.add_argument("--interval", type=int, default=60, help="seconds between checks (default 60)")
    wait.add_argument("--missing-file", default="missing.txt")
    wait.set_defaults(func=cmd_wait)

    build = commands.add_parser("build", help="write the announcement payload")
    build.add_argument("--tag", required=True)
    build.add_argument("--channel", required=True)
    build.add_argument("--out", required=True)
    build.set_defaults(func=cmd_build)

    held = commands.add_parser("held", help="write the 'announcement held' payload")
    held.add_argument("--tag", required=True)
    held.add_argument("--channel", required=True)
    held.add_argument("--missing-file", default="missing.txt")
    held.add_argument("--run-url", required=True)
    held.add_argument("--out", required=True)
    held.set_defaults(func=cmd_held)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
