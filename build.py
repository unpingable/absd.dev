#!/usr/bin/env python3
"""Build the absd.dev static site into site/.

    python3 build.py

Inputs:
  src/pages/**/index.html   page bodies, with a metadata comment on top
  src/static/               copied as is
  man/NAME.S                mdoc sources, rendered with groff at build time
  captures/                 recorded transcripts, inserted verbatim

Nothing is fetched. The only external program is groff (GNU groff 1.23.0,
the version the ABSD image build pins), run with the same arguments the
image build uses, so /man/ shows the bytes an ABSD session prints.
"""

import datetime
import json
import hashlib
import html
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.parse
import binary_preview
import release_docs

ROOT = pathlib.Path(__file__).resolve().parent
SRC = ROOT / "src"
OUT = ROOT / "site"
BASE = "https://absd.dev"
SITE = "ABSD"

MILESTONE = "milestone/general-usability-qemu-20260927"
MILESTONE_DATE = "2026-09-27"
KERNEL = "1983172"
PLATFORM = "ff025b1"

# Current public source release; historical qualification stays in page bodies.
RELEASE_PATH = ROOT / "content" / "release.json"
UNFILLED = "FILL-AT-DEPLOY"


def load_release(path, check_documentation=True):
    record = json.loads(path.read_text(encoding="utf-8"))
    expected = {"schema_version", "repository", "licence", "release_id", "release_commit",
                "kernel_commit", "platform_commit", "release_date", "qualification",
                "kernel_suite_result", "core_profile_result", "qualification_record",
                "editorial_updated", "standing", "demonstrated", "limitations", "evidence",
                "preview_summary", "preview_details"}
    # Schema 1 is a source release with no binary preview; schema 2 adds the
    # `binary_preview` object. A record without a binary preview stays schema
    # 1, so its bytes (and release-source.sha256) are unchanged by this field.
    version = record.get("schema_version")
    if type(version) is not int or (version, set(record)) not in ((1, expected), (2, expected | {"binary_preview"})):
        raise ValueError("release record: expected schema version 1 (no binary preview) or 2 (with one) "
                         "and its exact fields")
    if version == 2 and record["binary_preview"] is None:
        raise ValueError("release record: schema 2 requires a binary preview; use schema 1 without one")
    record.setdefault("binary_preview", None)
    for name in expected - {"schema_version", "kernel_suite_result", "core_profile_result", "qualification_record", "demonstrated", "limitations", "evidence"}:
        if not isinstance(record[name], str) or not record[name].strip() or UNFILLED in record[name]:
            raise ValueError(f"release record: missing {name}")
    for name in ("release_commit", "kernel_commit", "platform_commit"):
        if not re.fullmatch(r"[0-9a-f]{40}", record[name]):
            raise ValueError(f"release record: malformed {name}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", record["release_id"]) or "staging" in record["release_id"].lower():
        raise ValueError("release record: malformed release_id")
    datetime.date.fromisoformat(record["release_date"])
    datetime.date.fromisoformat(record["editorial_updated"])
    for name in ("demonstrated", "limitations"):
        if not isinstance(record[name], list) or not record[name] or any(not isinstance(v, str) or not v.strip() for v in record[name]):
            raise ValueError(f"release record: {name} requires a nonempty list of statements")
    if not isinstance(record["evidence"], list) or not record["evidence"]:
        raise ValueError("release record: evidence links required")
    for link in record["evidence"]:
        if not isinstance(link, dict) or set(link) != {"label", "url"} or not all(isinstance(v, str) and v.strip() for v in link.values()):
            raise ValueError("release record: malformed evidence link")
        if not (link["url"].startswith("https://") or (link["url"].startswith("/") and not link["url"].startswith("//"))):
            raise ValueError("release record: evidence link requires HTTPS or a site path")
    if record["repository"] != "https://github.com/unpingable/absd" or record["licence"] != "Apache-2.0":
        raise ValueError("release record: repository and licence must match the public source")
    if record["qualification"] not in ("preview", "qualified"):
        raise ValueError("release record: qualification must be preview or qualified")
    for name in ("kernel_suite_result", "core_profile_result", "qualification_record"):
        value = record[name]
        if record["qualification"] == "preview":
            if value is not None:
                raise ValueError(f"release record: preview requires null {name}")
        elif not isinstance(value, str) or not value.strip() or UNFILLED in value:
            raise ValueError(f"release record: qualified requires {name}")
    load_binary_preview(record)
    if record["binary_preview"] is not None and check_documentation:
        release_docs.load(record, ROOT)
    return record


# The downloadable binary preview (absd-coord #31/#32). Absent (null) until an
# owner-approved GitHub Release of the source tag carries binary assets.
PREVIEW_LADDER = ("built", "offline-boot-tested", "qualified", "release-authorized", "published", "outsider-passed")
PREVIEW_FIELDS = {"tag", "assets", "manifest_url", "sums_url", "sums", "signature", "qemu_profile",
                  "host_tiers", "qualification", "evidence", "quickstart_url", "limitations", "documentation"}
ASSET_BASE = "https://github.com/unpingable/absd/releases/download/"
HARDWARE_LIMIT = "Physical hardware qualification is not yet established."


def ladder(level):
    """The standing and the stages still ahead. Earlier stages are named, not
    counted as established: the evidence entries say what is."""
    ahead = ", ".join(PREVIEW_LADDER[PREVIEW_LADDER.index(level) + 1:]) or "none"
    return (f"Standing: <strong>{html.escape(level)}</strong>. Not yet reached: {html.escape(ahead)}. "
            f"Stages, in order: {', '.join(PREVIEW_LADDER)}.")


def load_binary_preview(record):
    """Validates record["binary_preview"]. Nothing is fetched: every URL must
    be the exact tagged asset address, every asset digest must equal the
    record's own copy of SHA256SUMS, and the qualification level must be
    named by an evidence entry of that same level."""
    preview = record["binary_preview"]
    if preview is None:
        return None
    if not isinstance(preview, dict) or set(preview) != PREVIEW_FIELDS:
        raise ValueError("binary preview: expected its exact fields")
    if "releases/latest" in json.dumps(preview):
        raise ValueError("binary preview: releases/latest is never a canonical address")
    tag = preview["tag"]
    if tag != record["release_id"]:
        raise ValueError("binary preview: tag differs from release_id")
    base = ASSET_BASE + tag + "/"
    signature = preview["signature"]
    if signature != "unsigned" and not (isinstance(signature, str) and signature.startswith("ssh-keygen -Y verify ")):
        raise ValueError("binary preview: signature must be unsigned or an ssh-keygen -Y verify command")
    sums = {}
    if not isinstance(preview["sums"], list) or not preview["sums"]:
        raise ValueError("binary preview: sums requires the SHA256SUMS lines")
    for line in preview["sums"]:
        m = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9._-]+)", line) if isinstance(line, str) else None
        if not m or m.group(2) in (".", ".."):
            raise ValueError(f"binary preview: malformed sums line {line!r}")
        if m.group(2) in sums:
            raise ValueError(f"binary preview: SHA256SUMS lists {m.group(2)} twice")
        sums[m.group(2)] = m.group(1)
    if not isinstance(preview["assets"], list) or not preview["assets"]:
        raise ValueError("binary preview: assets required")
    if len(preview["assets"]) > 1000:
        raise ValueError("binary preview: at most 1000 assets per release")
    names = set()
    signed = preview["signature"] != "unsigned"
    for asset in preview["assets"]:
        if not isinstance(asset, dict) or set(asset) != {"name", "url", "sha256", "bytes"}:
            raise ValueError("binary preview: malformed asset")
        name = asset["name"]
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name in (".", "..")
                or name == "SHA256SUMS"):
            raise ValueError(f"binary preview: malformed asset name {name!r}")
        if name in names:
            raise ValueError(f"binary preview: asset {name} listed twice")
        if asset["url"] != base + name:
            raise ValueError(f"binary preview: {name} is not at its tagged release address")
        if not isinstance(asset["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"]):
            raise ValueError(f"binary preview: malformed sha256 for {name}")
        if name == "SHA256SUMS.sig":
            # The signature signs SHA256SUMS, so SHA256SUMS cannot list it.
            if not signed:
                raise ValueError("binary preview: SHA256SUMS.sig listed but the record says unsigned")
            if type(asset["bytes"]) is not int or asset["bytes"] <= 0:
                raise ValueError(f"binary preview: malformed bytes for {name}")
            names.add(name)
            continue
        if sums.get(name) != asset["sha256"]:
            raise ValueError(f"binary preview: {name} digest differs from the record's SHA256SUMS")
        if type(asset["bytes"]) is not int or asset["bytes"] <= 0:
            raise ValueError(f"binary preview: malformed bytes for {name}")
        if asset["bytes"] >= 2**31:
            raise ValueError(f"binary preview: {name} must be under 2 GiB")
        names.add(name)
    if signed and "SHA256SUMS.sig" not in names:
        raise ValueError("binary preview: a signed record must list SHA256SUMS.sig")
    if set(sums) != names - {"SHA256SUMS.sig"}:
        raise ValueError("binary preview: SHA256SUMS lists files that are not assets")
    if preview["sums_url"] != base + "SHA256SUMS":
        raise ValueError("binary preview: sums_url is not the tagged SHA256SUMS")
    if preview["manifest_url"] not in {base + n for n in names}:
        raise ValueError("binary preview: manifest_url is not one of the listed assets")
    # The quickstart is the source repository's file at the tag (design #31 §8);
    # a release asset copy may exist, but the site links the tagged source.
    if preview["quickstart_url"] != f"{record['repository']}/blob/{tag}/QUICKSTART.md":
        raise ValueError("binary preview: quickstart_url is not QUICKSTART.md at the tag in the source repository")
    if not isinstance(preview["qemu_profile"], str) or not preview["qemu_profile"].strip():
        raise ValueError("binary preview: qemu_profile required")
    for field in ("host_tiers", "limitations"):
        if not isinstance(preview[field], list) or not preview[field] or any(
                not isinstance(v, str) or not v.strip() for v in preview[field]):
            raise ValueError(f"binary preview: {field} requires a nonempty list of statements")
    if HARDWARE_LIMIT not in preview["limitations"]:
        raise ValueError("binary preview: the physical hardware limitation must remain")
    level = preview["qualification"]
    if level not in PREVIEW_LADDER:
        raise ValueError(f"binary preview: qualification must be one of {', '.join(PREVIEW_LADDER)}")
    evidence = preview["evidence"]
    if not isinstance(evidence, list) or any(
            not isinstance(e, dict) or set(e) != {"level", "label", "url"}
            or e["level"] not in PREVIEW_LADDER or not all(isinstance(v, str) and v.strip() for v in e.values())
            or not (e["url"].startswith("https://") or (e["url"].startswith("/") and not e["url"].startswith("//")))
            for e in evidence):
        raise ValueError("binary preview: malformed evidence entry")
    # Every level above `built` must be named by an evidence entry of that
    # level: a record cannot claim a step it does not cite.
    if level != "built" and level not in {e["level"] for e in evidence}:
        raise ValueError(f"binary preview: qualification {level} has no evidence entry of that level")
    return preview


RELEASE = load_release(RELEASE_PATH)
# A binary-only preview (no source release) is a separate record; the source
# record above and its validation are unchanged by it.
BINARY = binary_preview.load(ROOT, RELEASE["release_id"])
BINARY_ARCHIVES = binary_preview.load_archives(ROOT, RELEASE["release_id"], BINARY[0]) if BINARY else []
if BINARY and RELEASE["binary_preview"]:
    raise ValueError("binary-only preview: the source record already selects a binary preview")
SOURCE_REPO = RELEASE["repository"]
SOURCE_LICENCE = RELEASE["licence"]
for field in ("release_id", "release_commit", "kernel_commit", "platform_commit", "release_date",
              "qualification", "kernel_suite_result", "core_profile_result", "qualification_record"):
    globals()["SOURCE_" + field.upper()] = RELEASE[field] or UNFILLED

# Qualification labels remain bounded; preview evidence wording belongs to the record.
SOURCE_STATEMENTS = {
    "preview": (
        "l-exp", "EXPERIMENTAL-INTEGRATION",
        RELEASE["preview_summary"], RELEASE["preview_details"]),
    "qualified": (
        "l-val", "VALIDATED",
        "The kernel suite and the core profile of the platform gate have passed on these revisions; "
        "the extended integration profile cannot be run from the public tree.",
        "On these exact revisions, built from a clean clone: the kernel suite passed "
        "({SOURCE_KERNEL_SUITE_RESULT}) and the platform gate passed in its core profile "
        "({SOURCE_CORE_PROFILE_RESULT}). Recorded {SOURCE_QUALIFICATION_RECORD}. The extended "
        "integration profile is not part of this statement: it does not run from the public tree, "
        "and its steps print NOT_RUN there. No independent person has examined these "
        "runs."),
}

NAV = [
    *([("/try/", "Try")] if RELEASE["binary_preview"] or BINARY else []),
    ("/status/", "Status"),
    ("/design/", "Design"),
    ("/manual/", "Manual"),
    ("/hardware/", "Hardware"),
    ("/compatibility/", "Compatibility"),
    ("/research/", "Research"),
    ("/evidence/", "Evidence"),
    ("/about/", "About"),
]

SECTIONS = {
    "1": "General commands",
    "4": "Kernel interfaces (drivers)",
    "5": "File formats",
    "7": "Miscellaneous information",
    "8": "System administration",
}

GROFF = ["/usr/bin/groff"]
GROFF_ARGS = ["-mdoc", "-Tascii", "-P-cbou", "-rHY=0", "-dAD=l"]


def fail(message):
    print(f"build: {message}", file=sys.stderr)
    sys.exit(1)


def parse_page(path):
    text = path.read_text(encoding="utf-8")
    meta = {}
    while True:
        m = re.match(r"\s*<!--\s*(\w+):\s*(.*?)\s*-->\n", text)
        if not m:
            break
        meta[m.group(1)] = m.group(2)
        text = text[m.end():]
    for key in ("title", "description"):
        if key not in meta:
            fail(f"{path}: missing {key}")
    return meta, text


def source_values():
    """The {{SOURCE_*}} replacements. An unfilled value renders as a visible
    marker that scripts/check.py refuses."""
    def shown(name):
        value = globals()[name]
        return f"{UNFILLED}:{name}" if value == UNFILLED else value

    names = ["SOURCE_RELEASE_ID", "SOURCE_RELEASE_COMMIT", "SOURCE_KERNEL_COMMIT",
             "SOURCE_PLATFORM_COMMIT", "SOURCE_RELEASE_DATE"]
    values = {name: shown(name) for name in names}
    if SOURCE_QUALIFICATION in SOURCE_STATEMENTS:
        css, label, short, full = SOURCE_STATEMENTS[SOURCE_QUALIFICATION]
        full = full.format(**{n: shown(n) for n in (
            "SOURCE_KERNEL_SUITE_RESULT", "SOURCE_CORE_PROFILE_RESULT", "SOURCE_QUALIFICATION_RECORD")})
    else:
        css, label = "l-exp", "EXPERIMENTAL-INTEGRATION"
        short = full = f"{UNFILLED}:SOURCE_QUALIFICATION"
    values = {k: html.escape(v) for k, v in values.items()}
    notice = '<aside class="note" aria-label="Current public source standing">\n'
    standing = (f'Source release {html.escape(RELEASE["release_id"])} standing' if BINARY else 'Current public standing')
    notice += f'<p><strong>{standing}:</strong> {html.escape(RELEASE["standing"])} Editorial update: {RELEASE["editorial_updated"]}.</p>\n'
    for name, title in (("demonstrated", "Demonstrated"), ("limitations", "Limits")):
        notice += f'<p><strong>{title}:</strong></p><ul>' + ''.join(f'<li>{html.escape(v)}</li>' for v in RELEASE[name]) + '</ul>\n'
    notice += '<p>Evidence: ' + ' · '.join(f'<a href="{html.escape(v["url"], quote=True)}">{html.escape(v["label"])}</a>' for v in RELEASE["evidence"]) + '</p>\n</aside>'
    values.update({
        "SOURCE_NOTICE": notice,
        "SOURCE_REPO": SOURCE_REPO,
        "SOURCE_LICENCE": SOURCE_LICENCE,
        # Files are linked at the release tag, so a link shows the text this
        # site was checked against.
        "SOURCE_FILE": f"{SOURCE_REPO}/blob/{urllib.parse.quote(shown('SOURCE_RELEASE_ID'), safe='')}",
        "SOURCE_LABEL": f'<span class="label {css}">{label}</span>',
        "SOURCE_QUALIFICATION_SHORT": html.escape(short),
        "SOURCE_QUALIFICATION": html.escape(full),
        "SOURCE_GET_STARTED": (
            f'The selected developer preview <code>{html.escape(RELEASE["release_id"])}</code> has been withdrawn. '
            '<a href="/try/">Read the withdrawal notice</a> before using any retained files.'
            if RELEASE["binary_preview"] and RELEASE["binary_preview"]["documentation"]["state"] == "withdrawn" else
            f'The binary developer preview <code>{html.escape(RELEASE["release_id"])}</code> has '
            f'documentation state <strong>{html.escape(RELEASE["binary_preview"]["documentation"]["state"])}</strong>. '
            '<a href="/try/">Download and try ABSD</a> describes its exact files, QEMU profile, '
            'verification and first run. Read that state before using the files; a staged record is not a published release.'
            if RELEASE["binary_preview"] else
            binary_get_started() if BINARY else
            'On an Ubuntu 24.04 x86-64 host: clone the source, build the operator image, boot it under QEMU, '
            'and log in over SSH. The build and the smoke test need no KVM. Follow the '
            f'<a href="{SOURCE_REPO}/blob/{RELEASE["release_id"]}/README.md#build-boot-test">repository\'s README</a>; '
            '<a href="/status/#source">status</a> says what that does and does not show.'),
        "SOURCE_RELEASE_MANUAL": (
            f'\n\n<p>The <a href="/releases/{RELEASE["release_id"]}/manual/">manual for binary preview '
            f'{html.escape(RELEASE["release_id"])}</a> is pinned to platform '
            f'<code>{RELEASE["platform_commit"]}</code>. The milestone pages below retain their earlier provenance.</p>'
            if RELEASE["binary_preview"] else ''),
        "BINARY_STATUS": binary_status(),
        "BINARY_NOTICE": binary_notice(),
    })
    return values


def show_tour():
    """Only the published Preview 5 selection enables its tour."""
    return bool(BINARY and BINARY[0]["tag"] == "absd-preview-5" and BINARY[0]["state"] == "published")


def binary_get_started():
    record = BINARY[0]
    esc = html.escape
    name = esc(binary_preview.display_name(record))
    pinned = f'/releases/{record["tag"]}/'
    if record["state"] == "withdrawn":
        return (f'{name} has been withdrawn. '
                f'<a href="{pinned}">Read the withdrawal notice</a> before using any retained files.')
    source = record["first_party_source"]
    source_text = ('Matching-source links will be added with publication.' if source is None else
                   f'The <a href="{esc(record["repository"], quote=True)}/tree/{source["tag"]}">matching first-party source</a> '
                   'records its reconstruction instructions and limits.')
    return (f'{name} (state <strong>{esc(record["state"])}</strong>): '
            f'<a href="{pinned}">Download / Try ABSD</a> on a Linux x86-64 host with QEMU, '
            f'with no build tools. {source_text} '
            '<a href="/status/#source">Status</a> keeps the earlier source release separate.')


def binary_notice():
    """The home page's lead for the selected binary-only preview, ahead of the
    source release's standing. Empty, with no trailing text, when absent."""
    if not BINARY:
        return ""
    record = BINARY[0]
    esc = html.escape
    tag = record["tag"]
    if record["state"] == "withdrawn":
        body = (f'{esc(binary_preview.display_name(record))} has been withdrawn. '
                f'<a href="/releases/{esc(tag)}/">Read the withdrawal notice</a>.')
    else:
        evidence = "".join(f' · <a href="{esc(e["url"], quote=True)}">{esc(e["label"])}</a>'
                           for e in record["evidence"] if e["level"] == "published")
        body = (f'{esc(binary_preview.display_name(record))}, state <strong>{esc(record["state"])}</strong>. '
                f'{ladder(record["qualification"])} For QEMU on a Linux x86-64 host, with no build tools: '
                f'<a href="/releases/{esc(tag)}/">Download / Try ABSD</a> · '
                f'<a href="/releases/{esc(tag)}/">release page</a>{evidence}.')
    return (f'<aside class="note" aria-label="Current binary preview">\n<p><strong>Current release:</strong> {body}</p>\n'
            '<p>The source release below is a separate, earlier publication.</p>\n</aside>\n\n')


def binary_source_note(record):
    esc = html.escape
    source = record["first_party_source"]
    if record["tag"] == "absd-preview-5" and record["state"] == "published":
        return (f'<p>First-party <a href="{record["repository"]}/tree/{source["tag"]}">source snapshot</a> '
                f'at <code>{source["commit"]}</code>. Keep the accompanying notices and sources in the system archive. '
                'A complete bit-for-bit rebuild has not been demonstrated.</p>')
    correction = record.get("notices_correction")
    correction_note = ""
    if correction is not None:
        release_url = record["repository"] + "/releases/tag/" + record["tag"]
        correction_note = (f'<p>The additive notices correction on the <a href="{esc(release_url, quote=True)}">'
                           f'Developer Preview 1 binary release</a>, <code>{esc(correction["name"])}</code>, is {correction["bytes"]:,} bytes, '
                           f'SHA-256 <code>{correction["sha256"]}</code>. Keep it with the original notices archive. '
                           'The original SHA256SUMS and NOTICES.md are unchanged and do not list this addition.</p>')
    attached = [a["name"] for a in record["assets"]
                if a["name"].endswith(("-corresponding-source.tar", "-notices.tar.gz"))]
    names = " and ".join(f"<code>{esc(n)}</code>" for n in attached)
    if source is not None and source["tag"] == record["tag"]:
        url = record["repository"] + "/tree/" + source["tag"]
        # Preview 2's tree has docs/PREVIEW2-SOURCE.md; later trees keep the
        # build instructions and limits in their top-level README.md.
        document = "docs/PREVIEW2-SOURCE.md" if record["tag"] == "absd-preview-2" else "README.md"
        instructions = record["repository"] + "/blob/" + source["commit"] + "/" + document
        return (f'<p>Matching first-party ABSD source for {esc(binary_preview.display_name(record))} is '
                f'<a href="{esc(url, quote=True)}">published with this release</a>. Read the '
                f'<a href="{esc(instructions, quote=True)}">reconstruction instructions and limits</a> '
                'for the exact component revisions and curated edits. The binary manifest has no source_commit; '
                'this separate source association does not establish byte-for-byte independent reproduction.</p>'
                f'<p>Source commit <code>{source["commit"]}</code>; source-manifest SHA-256 '
                f'<code>{source["source_manifest_sha256"]}</code>. Boot-component corresponding source and '
                'binary licence notices are listed with the files below.</p>')
    if source is not None:
        url = record["repository"] + "/tree/" + source["tag"]
        instructions = record["repository"] + "/blob/" + source["commit"] + "/docs/RC1-SOURCE.md"
        return (f'<p>First-party ABSD source for {esc(binary_preview.display_name(record))} is published separately at '
                f'<a href="{esc(url, quote=True)}"><code>{esc(source["tag"])}</code></a>, commit '
                f'<code>{source["commit"]}</code>. Read the <a href="{esc(instructions, quote=True)}">'
                'reconstruction instructions and limits</a> for the exact component revisions and curated edits. '
                'This later source association does not change the sealed binary manifest, which has no source_commit, '
                'or establish byte-for-byte independent reproduction. The binary release tag and its automatic '
                'Source code archives still name the earlier public source preview.</p>'
                + (f'<p>The download set also includes {names}: the exact GRUB and GNU Unifont '
                   'corresponding-source packages for the boot components, and the original third-party notices. '
                   'The release\'s NOTICES.md says how to extract and check them. '
                   f'Supplementary notice texts are in the <a href="{esc(record["repository"], quote=True)}/tree/'
                   f'{source["commit"]}/docs/rc1/notices">source notice directory</a>.</p>' if attached else '')
                + f'<p>The earlier public source release <code>{esc(RELEASE["release_id"])}</code> remains available '
                  '(<a href="/status/#source">source release</a>).</p>' + correction_note)
    return (f'<p>No first-party ABSD source release accompanies <code>{esc(record["tag"])}</code>: its kernel '
            f'<code>{record["kernel_commit"]}</code> and platform <code>{record["platform_commit"]}</code> are not published as source. '
            'Matching source and its reconstruction instructions will be linked with publication. '
            + (f'Its download set does include {names}: the exact GRUB and GNU Unifont corresponding-source '
               'packages for the boot components, and the third-party notices. The release\'s NOTICES.md says how to '
               'extract and check them. ' if attached else '')
            + f'The earlier public source release <code>{esc(RELEASE["release_id"])}</code> remains available '
            '(<a href="/status/#source">source release</a>).</p>' + correction_note)


def rc1_source_standing():
    if BINARY and BINARY[0]["first_party_source"] is not None:
        record = BINARY[0]
        source = record["first_party_source"]
        url = record["repository"] + "/tree/" + source["tag"]
        return (f'{html.escape(binary_preview.display_name(record))}\'s <a href="{html.escape(url, quote=True)}">first-party source and reconstruction instructions</a> '
                'are recorded with its binary release. The source manifest describes the curated edits '
                'and reconstruction limits.')
    if BINARY:
        name = html.escape(binary_preview.display_name(BINARY[0]))
        return (f'Linking {name} to its matching first-party source permits independent checking; '
                'it has not happened yet for this record.')
    return ("Publishing RC1's exact first-party source is what makes independent checking of RC1 possible; "
            "it has not happened yet.")


def rc1_check_standing():
    if BINARY and BINARY[0]["first_party_source"] is not None:
        source = BINARY[0]["first_party_source"]
        url = BINARY[0]["repository"] + "/releases/tag/" + source["tag"]
        if show_tour():
            return (f'the <a href="{url}">release record</a> covers the installed preview. '
                    'Independent builds matched the core commands and manuals. Three services and the kernel differed')
        if BINARY[0].get("kit"):
            # A kit release's notes say what was and was not run; they do not
            # report a clean-environment reconstruction.
            return ('the public tree includes the kernel suite and core-profile check scripts. '
                    f'The <a href="{html.escape(url, quote=True)}">source release record</a> states what was '
                    'run on the release and what was not, including that no reconstruction from the '
                    'published source alone was run')
        return ('the public tree includes the kernel suite and core-profile check scripts. '
                f'The <a href="{html.escape(url, quote=True)}">source release record</a> states which checks ran '
                'in a clean environment and records the reconstruction differences')
    return "what a public clone can re-run is the kernel's suite and the platform gate's core profile"


def binary_status():
    """The status page's section for the selected binary-only preview."""
    if not BINARY:
        return ""
    record = BINARY[0]
    esc = html.escape
    items = "".join(f"<li>{esc(s)}</li>" for s in record["not_in_preview"])
    works = "".join(f"<li>{esc(s)}</li>" for s in record["works"])
    return (f'<section class="facts" aria-labelledby="binary-preview">\n<h2 id="binary-preview">Binary developer preview</h2>\n<dl>\n'
            f'<dt>Release</dt><dd>{esc(binary_preview.display_name(record))}</dd>\n'
            f'<dt>Kernel</dt><dd><code>{record["kernel_commit"]}</code></dd>\n'
            f'<dt>Platform</dt><dd><code>{record["platform_commit"]}</code></dd>\n'
            f'<dt>State</dt><dd>{esc(record["state"])}. {ladder(record["qualification"])} '
            '(<a href="/try/">files and limits</a>)</dd>\n</dl>\n</section>\n'
            f'<p>This describes the preview image as released, not the development line. In the image:</p>\n<ul>{works}</ul>\n'
            f'<p>Not in this preview:</p>\n<ul>{items}</ul>\n' + binary_source_note(record))


def release_footer(source):
    """Use the same published record as the downloads, including on older pages."""
    if BINARY and BINARY[0]["state"] == "published" and BINARY[0]["first_party_source"]:
        record = BINARY[0]
        snapshot = record["first_party_source"]
        name = html.escape(binary_preview.display_name(record))
        return f"""<p>Current release · <a href="/releases/{record['tag']}/">{name}</a> · {record['release_date']} · <a href="{record['repository']}/tree/{snapshot['tag']}">Source <code>{snapshot['tag']}</code></a> · <a href="/status/">Release history</a></p>
<p>Preview testing used QEMU. <a href="/hardware/#observations">Development builds booted on physical machines</a>, including a Ryzen 3 5300U mini PC. Physical hardware remains unqualified and unsupported. Earlier <a href="/evidence/">milestone results</a> apply to the builds named there.</p>
<p>ABSD is an experimental operating system by James Beck, <a href="/about/#how">built largely by AI coding agents</a> under the author's direction and not independently audited. ABSD's own code is available under {SOURCE_LICENCE}. <a href="https://github.com/unpingable/absd.dev">Website source</a> · <a href="/status/#labels">Evidence labels</a></p>"""
    # The standalone historical source preview has no selected binary release.
    return f"""<p>ABSD is an experimental operating system by James Beck, <a href="/about/#how">built largely by AI coding agents</a> under the author's direction and not independently audited. Its <a href="{SOURCE_REPO}">source</a> is public under {SOURCE_LICENCE} (source release <code>{source["SOURCE_RELEASE_ID"]}</code>, <a href="/status/#source">what that does and does not establish</a>); it runs under QEMU only, and no physical hardware is supported. <a href="https://github.com/unpingable/absd.dev">This site's source</a> is separate.</p>
<p>Facts on this site are stated as of <a href="/evidence/">{MILESTONE}</a> (kernel {KERNEL}, platform {PLATFORM}) unless labelled otherwise. Those revisions are earlier than the source release. <a href="/status/#labels">How statements are labelled</a>.</p>"""


def layout(url, title, description, body, h1_in_body=True, unlisted=False):
    source = source_values()
    full_title = f"{SITE}" if url == "/" else f"{title} — {SITE}"
    robots = '\n<meta name="robots" content="noindex">' if unlisted else ""
    card, width, height = "og-card.png", 1200, 630
    alt = "ABSD, an experimental capability-based operating system: the trilobite emblem and an SSH session on Developer Preview 4 compiling and running a C program."
    social = ""
    if show_tour() and url in ("/", "/preview-5/", "/doom/", "/try/", "/status/", "/releases/absd-preview-5/"):
        if url == "/":
            description = "ABSD Developer Preview 5. Install a Rust operating system, open the MWM desktop, compile C and play DOOM three ways. Native. Linux. DOS."
            full_title = "ABSD Developer Preview 5"
        card, width, height = "preview-5/santa-trilobite.jpeg", 1476, 672
        alt = "The ABSD trilobite wearing a red Santa hat against a geometric teal and coral background."
        social = (f'<meta name="twitter:title" content="{html.escape(full_title)}">\n'
                  f'<meta name="twitter:description" content="{html.escape(description)}">\n'
                  f'<meta name="twitter:image:alt" content="{alt}">\n')
    nav = []
    for href, label in NAV:
        current = ' aria-current="page"' if url.startswith(href) else ""
        nav.append(f'<li><a href="{href}"{current}>{label}</a></li>')
    nav.append(f'<li><a href="{SOURCE_REPO}">Source</a></li>')
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(full_title)}</title>
<meta name="description" content="{html.escape(description)}">
<link rel="canonical" href="{BASE}{url}">{robots}
<meta name="color-scheme" content="light dark">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{SITE}">
<meta property="og:title" content="{html.escape(full_title)}">
<meta property="og:description" content="{html.escape(description)}">
<meta property="og:url" content="{BASE}{url}">
<meta property="og:image" content="{BASE}/{card}">
<meta property="og:image:width" content="{width}">
<meta property="og:image:height" content="{height}">
<meta property="og:image:alt" content="{alt}">
{social}<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{BASE}/{card}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/style.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="site" role="banner">
<a class="wordmark" href="/">ABSD</a>
<nav aria-label="Site"><ul>{"".join(nav)}</ul></nav>
</header>
<main id="main" role="main">
{body.strip()}
</main>
<footer class="site" role="contentinfo">
{release_footer(source)}
</footer>
</body>
</html>
"""


def check_man_sources():
    sums = {}
    for line in (ROOT / "man" / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(None, 1)
        sums[name.strip()] = digest
    pages = sorted(p for p in (ROOT / "man").iterdir() if re.fullmatch(r"[a-z0-9.-]+\.[1-9]", p.name))
    if sorted(sums) != [p.name for p in pages]:
        fail("man/SHA256SUMS does not list exactly the pages in man/")
    for p in pages:
        if hashlib.sha256(p.read_bytes()).hexdigest() != sums[p.name]:
            fail(f"man/{p.name} differs from man/SHA256SUMS (edit the source upstream, not here)")
    return pages


def groff_version():
    out = subprocess.run(GROFF + ["--version"], capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, check=True).stdout
    return out.splitlines()[0]


def render_man(source):
    result = subprocess.run(GROFF + GROFF_ARGS + [str(source)], capture_output=True,
                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, check=False)
    if result.returncode != 0 or result.stderr:
        fail(f"groff failed on {source.name}: {result.stderr.decode(errors='replace')}")
    text = result.stdout.decode("ascii")
    if re.search(r"[^\x20-\x7e\n]", text):
        fail(f"{source.name}: rendered page has bytes other than printable ASCII")
    return text


def description_of(source):
    m = re.search(r"^\.Nd\s+(.*)$", source.read_text(), re.M)
    if not m:
        fail(f"{source.name}: no .Nd")
    return m.group(1).strip()


def man_html(text, known):
    """Escape the rendered page; link cross-references to pages that exist;
    give section headings anchors. The words are groff's, unchanged."""
    lines = []
    for line in html.escape(text, quote=False).split("\n"):
        if re.fullmatch(r"[A-Z][A-Z ]*[A-Z]", line):
            anchor = line.lower().replace(" ", "-")
            lines.append(f'<span class="sh" id="{anchor}">{line}</span>')
            continue

        def link(m):
            name, sec = m.group(1), m.group(2)
            if (name, sec) in known:
                return f'<a href="/man/{name}.{sec}/">{name}({sec})</a>'
            return m.group(0)

        lines.append(re.sub(r"\b([a-z][a-z0-9.-]*)\(([1-9])\)", link, line))
    return "\n".join(lines).rstrip() + "\n"


def build_manual(version):
    sources = check_man_sources()
    known = {(p.stem, p.suffix[1:]) for p in sources}
    entries = []
    for source in sources:
        name, sec = source.stem, source.suffix[1:]
        desc = description_of(source)
        entries.append((sec, name, desc))
        rendered = render_man(source)
        url = f"/man/{name}.{sec}/"
        body = f"""<article class="manpage">
<h1>{name}({sec})</h1>
<p class="provenance"><span class="label l-mq">MILESTONE-QUALIFIED</span>
Rendered from the page's mdoc source at <code>{MILESTONE}</code> (platform {PLATFORM})
with {html.escape(version)}, using the same command the image build uses; an ABSD session running
<code>man {sec} {name}</code> prints this text. It is dated {MILESTONE_DATE} and is the milestone's page, not the
<a href="/status/#source">source release</a>'s: the release carries a later manual under <code>platform/man/</code>, and
the build commands and repository files this page mentions are the milestone's. To build, follow the
<a href="{SOURCE_REPO}#readme">repository's README</a>. <a href="/status/#since">Later work</a> is not in this page.
<a href="/manual/">All pages</a>.</p>
<pre class="man" tabindex="0" aria-label="{name}({sec}) manual page">{man_html(rendered, known)}</pre>
<p class="note"><a href="/manual/">All manual pages</a></p>
</article>"""
        write(url, layout(url, f"{name}({sec})", f"{name}({sec}): {desc}. ABSD manual page.", body))
    rows = []
    for sec in sorted(SECTIONS):
        items = [e for e in sorted(entries) if e[0] == sec]
        if not items:
            continue
        rows.append(f'<h2 id="section-{sec}">Section {sec}: {SECTIONS[sec]}</h2>\n<dl class="manindex">')
        for _, name, desc in items:
            rows.append(f'<dt><a href="/man/{name}.{sec}/">{name}({sec})</a></dt><dd>{html.escape(desc)}</dd>')
        rows.append("</dl>")
    unknown = sorted({e[0] for e in entries} - set(SECTIONS))
    if unknown:
        fail(f"no section title for {unknown}")
    return "\n".join(rows), len(entries)


def try_page(record=None):
    """The Download / Try page, built only when the record has a binary
    preview: the pinned asset addresses and digests, nothing discovered."""
    selected = record is None
    record = RELEASE if selected else record
    preview = record["binary_preview"]
    esc = html.escape
    if selected and preview['documentation']['state'] == 'withdrawn':
        return (f'<h1>ABSD preview withdrawn</h1><p>Developer preview <code>{esc(record["release_id"])}</code> '
                'is withdrawn. There is no current binary download recommendation.</p><ul>'
                + ''.join(f'<li>{esc(s)}</li>' for s in preview['limitations'])
                + f'</ul><p><a href="/releases/{record["release_id"]}/">Retained release record</a>; '
                'the archived files and instructions remain for history, not a new installation.</p>')
    rows = "".join(
        f'<tr><td><a href="{esc(a["url"], quote=True)}"><code>{esc(a["name"])}</code></a></td>'
        f'<td><code class="digest">{a["sha256"]}</code></td><td>{a["bytes"]}</td></tr>\n'
        for a in preview["assets"])
    evidence = "".join(f'<li>{esc(e["level"])}: <a href="{esc(e["url"], quote=True)}">{esc(e["label"])}</a></li>'
                       for e in preview["evidence"]) or "<li>None recorded.</li>"
    signature = ("These files are not signed. The checksums guard against corruption, not against a compromised account."
                 if preview["signature"] == "unsigned" else
                 f'Verify the signature on the checksums with <code>{esc(preview["signature"])}</code>.')
    return f"""<h1>Try ABSD</h1>
<p>Developer preview <code>{esc(preview["tag"])}</code>, the binary build of source release
<code>{esc(record["release_id"])}</code>. Documentation state:
<strong>{esc(preview['documentation']['state'])}</strong>. Draft/staged records do not establish public availability;
withdrawn records are retained for history and must not be used for a new installation.
It runs under QEMU on the hosts listed below. {ladder(preview["qualification"])}
<a href="/status/#source">What the source release establishes</a>.</p>
<h2 id="files">Files</h2>
<p>Every address is the tagged release asset; nothing here follows a moving pointer.</p>
<table>
<thead><tr><th>File</th><th>SHA-256</th><th>Bytes</th></tr></thead>
<tbody>
{rows}</tbody>
</table>
<p><a href="{esc(preview["sums_url"], quote=True)}">SHA256SUMS</a> ·
<a href="{esc(preview["manifest_url"], quote=True)}">manifest</a> ·
<a href="{esc(preview["quickstart_url"], quote=True)}">quickstart</a></p>
<h2 id="verify">Verify</h2>
<p>Download every file and <code>SHA256SUMS</code> into one directory, then run <code>sha256sum -c SHA256SUMS</code>.
{signature}</p>
<h2 id="hosts">Hosts and QEMU</h2>
<p>QEMU profile: {esc(preview["qemu_profile"])}</p>
<ul>{"".join(f"<li>{esc(t)}</li>" for t in preview["host_tiers"])}</ul>
<h2 id="limits">Limits</h2>
<ul>{"".join(f"<li>{esc(t)}</li>" for t in preview["limitations"])}</ul>
<h2 id="evidence">Evidence</h2>
<ul>{evidence}</ul>
"""


def binary_page(binary=None):
    """The release page and /try/ for the selected binary-only preview. Every
    value is the record's, which was verified against the sealed inputs."""
    record, files = BINARY if binary is None else binary
    esc = html.escape
    tag = record["tag"]
    prefix = f"/releases/{tag}/"
    limits = "".join(f"<li>{esc(t)}</li>" for t in record["limitations"])
    quoted = tomllib.loads(files["MANIFEST.toml"].decode())["limitations"]
    sealed = "".join(f"<li>{esc(t)}</li>" for t in quoted)
    later = [t for t in record["limitations"] if t not in quoted]
    added = (f'<p>Added on this site:</p>\n<ul>{"".join(f"<li>{esc(t)}</li>" for t in later)}</ul>' if later else "")
    sealed_note = ("These limitations are quoted from the release's MANIFEST.toml, written before publication; "
                   f"the release was published on {record['release_date']}." if record["state"] == "published" else
                   "These limitations are quoted from the release's MANIFEST.toml, as sealed.")
    if record["state"] == "withdrawn":
        return (f'<h1>ABSD preview withdrawn</h1><p>Developer preview <code>{esc(tag)}</code> is withdrawn. '
                f'There is no current binary download recommendation.</p><ul>{limits}</ul>'
                f'<p>The <a href="{prefix}QUICKSTART.md">sealed QUICKSTART.md</a> is retained for history, not a new installation.</p>')
    quick = binary_preview.base(record) + "QUICKSTART.md"
    state = ("" if record["state"] == "published" else
             f'<p class="note"><strong>State: {esc(record["state"])}.</strong> A draft record does not make these files '
             'public; the addresses below work only once the release is published.</p>\n')
    rows = "".join(
        f'<tr><td><a href="{esc(a["url"], quote=True)}"><code>{esc(a["name"])}</code></a></td>'
        f'<td><code class="digest">{a["sha256"]}</code></td><td>{a["bytes"]}</td></tr>\n'
        for a in record["assets"])
    kit = record.get("kit")
    # The row a reader checks SHA256SUMS against: the digest published apart
    # from the download. A kit guide's first step depends on it.
    if tag == "absd-preview-2" or kit:
        rows += (f'<tr><td><a href="{esc(binary_preview.base(record) + "SHA256SUMS", quote=True)}">'
                 f'<code>SHA256SUMS</code></a></td><td><code class="digest">{record["sums_sha256"]}</code></td>'
                 f'<td>{len(files["SHA256SUMS"])}</td></tr>\n')
    host_guide = """<p>Host tools on Ubuntu 24.04: <code>sudo apt-get install qemu-system-x86 python3 openssh-client curl xz-utils</code>.
The preview was tested with QEMU 8.2. Newer QEMU versions are untested; the helper does not check the QEMU version,
so it does not refuse them.</p>"""
    if tag == "absd-preview-2":
        host_guide = """<h3 id="host-tools">Host tools</h3>
<p>Use a Linux x86-64 host with QEMU 8.2, Python 3.11+, OpenSSH, curl, xz and sha256sum.
QEMU runs the guest; Python runs <code>absd-try.py</code>; OpenSSH supplies <code>ssh-keygen</code> and
<code>ssh</code>; curl downloads the files, and sha256sum checks them. The helper decompresses the xz disk
with Python's standard library. Ubuntu 24.04 is an example host; its packages are:
<code>sudo apt-get install qemu-system-x86 python3 openssh-client curl xz-utils coreutils</code>.</p>
<p>The sealed guide uses <code>--accel tcg</code>, QEMU's software emulation. KVM is optional and remains a
separate qualification case; follow the TCG commands here. The preview was tested with QEMU 8.2.
Newer QEMU versions are untested; the helper does not check the QEMU version, so it does not refuse them.</p>
<h3 id="headless">Headless boot and SSH</h3>
<p>The guest runs without a graphical display. Keep <code>absd-try.py boot</code> running in one host terminal.
After it prints <code>READY</code>, use the guide's SSH command in a second terminal in the same directory
on the same host, with your new private key and <code>machine/known_hosts</code>. The helper records the guest console in
<code>machine/console.log</code>; interact with ABSD over SSH. On a remote host, use two existing SSH sessions
to that host for these terminals; the guide's <code>127.0.0.1</code> address refers to that host.</p>"""
    if kit:
        host_guide = """<h3 id="host-tools">Host tools</h3>
<p>Use an Ubuntu 24.04 x86-64 host with QEMU 8.2, Python 3.11 or newer, the OpenSSH client and GNU coreutils:
<code>sudo apt-get install qemu-system-x86 python3 openssh-client coreutils</code>.
The guide uses <code>--accel tcg</code>, QEMU's software emulation, which is what the kit was tested with.
KVM is outside this preview. Newer QEMU versions are untested; the helper does not check the QEMU version,
so it does not refuse them.</p>
<h3 id="headless">Headless boot and SSH</h3>
<p>The guest runs without a graphical display. Keep <code>absd-try.py boot</code> running in one host terminal.
After it prints <code>READY</code>, check the host-key fingerprint as the guide says and use the printed SSH command
in a second terminal on the same host. On a remote host, use two SSH sessions to that host for these terminals;
the guide's <code>127.0.0.1</code> address refers to that host.</p>"""
    evidence = "".join(f'<li>{esc(e["level"])}: <a href="{esc(e["url"], quote=True)}">{esc(e["label"])}</a></li>'
                       for e in record["evidence"]) or "<li>None recorded.</li>"
    # Download facts derived from the sealed record and SHA256SUMS bytes, not
    # written by hand: the complete set both verification commands need.
    count = len(record["assets"]) + 1
    total = sum(a["bytes"] for a in record["assets"]) + len(files["SHA256SUMS"])
    largest = max(record["assets"], key=lambda a: a["bytes"])
    helpers = [a["name"] for a in record["assets"] if a["name"].endswith(".py") and a["name"] != "absd-try.py"]
    helper_list = ", ".join(f"<code>{esc(n)}</code>" for n in helpers)
    how = (f'''In a new empty directory: download the files below and
<code>SHA256SUMS</code>, keeping <code>absd-try.py</code> and its helper modules ({helper_list}) together in that directory,
run <code>sha256sum -c SHA256SUMS</code> and <code>python3 absd-try.py verify .</code>, create a machine
with your own new key, boot it, and log in over SSH. Stop if either verification fails.</p>
<p>Both verification commands need all {count} files, including <code>{esc(largest["name"])}</code>
({largest["bytes"]:,} bytes), even if you only want to boot the image. The complete download is {total:,} bytes.</p>''')
    copies = (f'<a href="{prefix}MANIFEST.toml">manifest</a> ·\n'
              f'<a href="{prefix}SHA256SUMS">checksums</a> (copies on this site)')
    if kit:
        first = {kit["name"], *binary_preview.KIT_OUTER}
        kit_bytes = next(a["bytes"] for a in record["assets"] if a["name"] == kit["name"])
        later_bytes = sum(a["bytes"] for a in record["assets"] if a["name"] not in first)
        later_count = len(record["assets"]) - len(first)
        how = (f'''Download <code>SHA256SUMS</code>, <code>{esc(binary_preview.SOURCE_SUMS)}</code>,
<code>QUICKSTART.md</code> and <code>{esc(kit["name"])}</code> ({kit_bytes:,} bytes) into one directory.
The guide's first command checks <code>SHA256SUMS</code> against a digest obtained apart from the download.
That digest is:</p>
<p><code class="digest">{record["sums_sha256"]}</code></p>
<p>The same command then checks the downloaded files against that list, unpacks the kit, checks the kit's own list
and runs <code>python3 absd-try.py verify .</code>; each step runs only if the one before it succeeded.
After that you create a machine with your own new key, boot it, and log in over SSH.</p>
<p>The other {later_count} files are the source and notice archives listed in <code>{esc(binary_preview.SOURCE_SUMS)}</code>
({later_bytes:,} bytes together). They are not needed to run the preview.</p>''')
        copies = (f'<a href="{prefix}MANIFEST.toml">the manifest inside the kit</a> ·\n'
                  f'<a href="{prefix}SHA256SUMS">checksums</a> ·\n'
                  f'<a href="{prefix}{binary_preview.KIT_SUMS}">the kit\'s own checksums</a> ·\n'
                  f'<a href="{prefix}{binary_preview.SOURCE_SUMS}">source checksums</a> (copies on this site)')
    sealed_standing = ("" if record["state"] != "published" or kit else
                       f'<p>The sealed QUICKSTART.md reports its artifact standing as <q>built</q>: it was written and '
                       f'sealed before the release was published on {esc(record["release_date"])}, and it cannot change. '
                       f'This page reports the later publication; the guide\'s instructions are unchanged.</p>\n')
    others = [item for item, _ in ([BINARY] if BINARY else []) + BINARY_ARCHIVES
              if item["tag"] != tag and item["state"] != "draft"]
    other_links = " · ".join(f'<a href="/releases/{esc(item["tag"])}/">{esc(binary_preview.display_name(item))}</a>'
                             for item in others)
    history = f'<p>Other developer previews: {other_links}.</p>\n' if others else ""
    return f"""<h1>{esc(binary_preview.display_name(record))}</h1>
{history}{state}<p>A binary developer preview for QEMU on a Linux x86-64 host: kernel <code>{record["kernel_commit"][:12]}</code>,
platform <code>{record["platform_commit"][:12]}</code>. Unsigned.
{ladder(record["qualification"])}</p>
<h2 id="works">What works</h2>
<ul>{"".join(f"<li>{esc(s)}</li>" for s in record["works"])}</ul>
<h2 id="not-in-preview">What is not in this preview</h2>
<ul>{"".join(f"<li>{esc(s)}</li>" for s in record["not_in_preview"])}</ul>
<h2 id="how">How to try it</h2>
<p>Follow <a href="{esc(quick, quote=True)}">QUICKSTART.md</a> from the release (the same bytes, as sealed:
<a href="{prefix}QUICKSTART.md">copy on this site</a>). {how}
{host_guide}
{sealed_standing}{binary_source_note(record)}
<h2 id="files">Files</h2>
<p>Every address is the tagged release asset; nothing here follows a moving pointer.</p>
<table>
<thead><tr><th>File</th><th>SHA-256</th><th>Bytes</th></tr></thead>
<tbody>
{rows}</tbody>
</table>
<p><a href="{esc(binary_preview.base(record) + "SHA256SUMS", quote=True)}">SHA256SUMS</a>
(sha256 <code class="digest">{record["sums_sha256"]}</code>) · {copies}</p>
<h2 id="limits">Limits</h2>
<p>{sealed_note}</p>
<ul>{sealed}</ul>
{added}
<h2 id="evidence">Evidence</h2>
<ul>{evidence}</ul>
"""


def preview5_commands(guide, manifest):
    """Render the guide's task groups only if they describe the installed files."""
    installed = re.findall(r"^file [0-9a-f]{64} /releases/absd-preview-5/bin/(\S+)$", manifest, re.M)
    names = []
    sections = []
    table = guide.partition("## Find a program by task")[2].partition("\n## ")[0]
    for task, group in re.findall(r"^\| ([^|\n]+) \| (`[^`\n]+`(?:, `[^`\n]+`)*) \|$", table, re.M):
        commands = group[1:-1].split("`, `")
        names.extend(commands)
        entries = " · ".join(f"<code>{html.escape(name)}</code>" for name in commands)
        sections.append(f"<details><summary>{html.escape(task)} ({len(commands)})</summary>"
                        f"<p>{entries}</p></details>")
    if len(names) != 96 or len(set(names)) != 96 or sorted(names) != sorted(installed):
        raise ValueError("command inventory differs from the installation manifest")
    return "\n".join(sections)


def preview5_links(record, body):
    entry = (record["repository"] + "/blob/" + record["first_party_source"]["commit"]
             + "/kernel/src/foreign.rs#L140-L151")
    return body.replace("{{LINUX_ENTRY}}", entry)


def preview5_page(record, files):
    tour = ROOT / "content/preview-5"
    meta, body = parse_page(tour / "download.html")
    commands = preview5_commands(files["system/CAPABILITIES.md"].decode(),
                                 files["system/INSTALLED-MANIFEST"].decode())
    rows = []
    for asset in record["assets"]:
        rows.append(f'<dt><a href="{asset["url"]}"><code>{asset["name"]}</code></a></dt>'
                    f'<dd>{asset["bytes"]} bytes<br>SHA-256 <code>{asset["sha256"]}</code></dd>')
    sums = binary_preview.base(record) + "SHA256SUMS"
    block = ('<dl class="terms">' + "".join(rows) + '</dl>'
             f'<p><a href="{sums}">Download SHA256SUMS</a> · {record["signature"]} · SHA-256 <code>{record["sums_sha256"]}</code></p>'
             f'<p>Release state <strong>{record["qualification"]}</strong>. {HARDWARE_LIMIT}</p>')
    body = body.replace("{{COMMANDS}}", commands).replace("{{ARCHIVES}}", block)
    body = body.replace("{{SYSTEM_SHA}}", next(a["sha256"] for a in record["assets"] if a["name"].endswith("-system.tar.gz")))
    body = body.replace("{{ISO_SHA}}", "16db26a7a1709e633a924f373d82c87cd074a1a606d36edddf5aacfba277a907")
    body = preview5_links(record, body)
    body += binary_source_note(record) + '<p><a href="/status/#previews">Developer preview history</a></p>'
    body = re.sub(r'href="(?![/#]|https:)', 'href="/releases/absd-preview-5/', body)
    return meta, body


def binary_outputs():
    """Site-relative path -> bytes for the binary-only preview."""
    if not BINARY:
        return {}
    record, files = BINARY
    outputs = {}
    if show_tour():
        tour = ROOT / "content/preview-5"
        meta, body = parse_page(tour / "index.html")
        outputs["preview-5/index.html"] = layout("/preview-5/", meta["title"], meta["description"], body).encode()
        meta, body = parse_page(tour / "doom.html")
        outputs["doom/index.html"] = layout("/doom/", meta["title"], meta["description"], body).encode()
        outputs["preview-5/santa-trilobite.jpeg"] = (tour / "santa-trilobite.jpeg").read_bytes()
        outputs["preview-5/editor.png"] = (tour / "editor.png").read_bytes()
    for binary in [BINARY, *BINARY_ARCHIVES]:
        item, inputs = binary
        tag = item["tag"]
        name = binary_preview.display_name(item)
        description = ("Withdrawn ABSD developer preview: read the release notice." if item["state"] == "withdrawn"
                       else f"What works, what does not, and how to try {name} under QEMU.")
        if tag == "absd-preview-5" and item["state"] == "published":
            meta, body = preview5_page(item, inputs)
            for route in [f"releases/{tag}/"] + (["try/"] if tag == record["tag"] else []):
                outputs[route + "index.html"] = layout("/" + route, "Try ABSD" if route == "try/" else meta["title"], meta["description"], body).encode()
            outputs[f"releases/{tag}/RELEASE-NOTES.md"] = (ROOT / "RELEASE-NOTES-PREVIEW-5.md").read_bytes()
            outputs.update({f"releases/{tag}/{key}": data for key, data in inputs.items()})
            continue
        page = binary_page(binary)
        outputs[f"releases/{tag}/index.html"] = layout(f"/releases/{tag}/", name, description, page).encode("utf-8")
        if tag == record["tag"]:
            outputs["try/index.html"] = layout("/try/", "Try ABSD", description, page).encode("utf-8")
        # The sealed inputs, byte for byte; QUICKSTART.md is never re-rendered.
        outputs.update({f"releases/{tag}/{key}": data for key, data in inputs.items()})
    return outputs


def documentation_records():
    records = {}
    for path in sorted((ROOT / "content/releases").glob("*/release.json")):
        record = load_release(path)
        if path.parent != release_docs.release_dir(ROOT, record):
            raise ValueError("documentation: archive path disagrees with release id")
        records[record["release_id"]] = record
    if RELEASE["binary_preview"]:
        old = records.get(RELEASE["release_id"])
        if old is not None and old != RELEASE:
            raise ValueError("documentation: archived and selected release disagree")
        records[RELEASE["release_id"]] = RELEASE
    return list(records.values())


def try_description():
    if RELEASE['binary_preview']['documentation']['state'] == 'withdrawn':
        return 'Withdrawn ABSD developer preview: read the release notice.'
    return 'Download and verify the ABSD developer preview for QEMU.'


def documentation_outputs(record, version):
    """All release-specific output is a deterministic view of one verified
    record. The dated milestone manual remains at its original URLs."""
    doc = release_docs.load(record, ROOT)
    tag = record["release_id"]
    prefix = f"/releases/{tag}/"
    title = f"ABSD {tag}"
    body = try_page(record) + f'<p><a href="{prefix}QUICKSTART.md">Release quickstart</a> · <a href="{prefix}manual/">Release manual</a></p>'
    outputs = {f"releases/{tag}/index.html": layout(prefix, title, f"Files and documentation for ABSD {tag}.", body)}
    outputs.update({f"releases/{tag}/{name}": text for name, text in release_docs.exports(record, doc).items()})
    directory = release_docs.release_dir(ROOT, record) / "manual"
    pages = sorted(p for p in directory.iterdir() if re.fullmatch(r"[a-z0-9.-]+\.[1-9]", p.name))
    known = {(p.stem, p.suffix[1:]) for p in pages}
    links = []
    for page in pages:
        name, sec = page.stem, page.suffix[1:]
        url = prefix + f"man/{name}.{sec}/"
        text = man_html(render_man(page), known).replace('href="/man/', f'href="{prefix}man/')
        provenance = (f'<p>Release <code>{html.escape(tag)}</code>; platform <code>{record["platform_commit"]}</code>. '
                      f'Rendered from the exact source release\'s mdoc with {html.escape(version)}. '
                      'These pages describe that revision; their presence is not a qualification result.</p>')
        body = (f'<h1>{name}({sec})</h1>{provenance}<pre class="man" tabindex="0" '
                f'aria-label="{name}({sec}) manual page">{text}</pre><p><a href="{prefix}manual/">Release manual index</a></p>')
        outputs[f"releases/{tag}/man/{name}.{sec}/index.html"] = layout(url, f"{name}({sec}) — {tag}",
                    f"{name}({sec}): {description_of(page)}. Release {tag}.", body)
        links.append(f'<li><a href="{url}">{name}({sec})</a>: {html.escape(description_of(page))}</li>')
    body = (f'<h1>Manual for {html.escape(tag)}</h1><p>Platform <code>{record["platform_commit"]}</code>; '
            f'<a href="{prefix}">release files and standing</a>. '
            '<a href="/manual/">Historical milestone manual</a>.</p><ul>' + ''.join(links) + '</ul>')
    outputs[f"releases/{tag}/manual/index.html"] = layout(prefix + "manual/", f"Manual — {tag}",
                                                         f"Operator manual for release {tag}.", body)
    return outputs


def write(url, content):
    path = OUT / url.lstrip("/") / "index.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    for item in (SRC / "static").iterdir():
        shutil.copy2(item, OUT / item.name)

    (OUT / "release-source.sha256").write_text(hashlib.sha256(RELEASE_PATH.read_bytes()).hexdigest() + "\n")

    version = groff_version()
    if version != "GNU groff version 1.23.0":
        fail(f"unexpected groff: {version} (the image build pins 1.23.0)")
    manindex, count = build_manual(version)

    transcript = (ROOT / "captures" / "operator-session.txt").read_text(encoding="utf-8")
    replacements = {
        "{{MANINDEX}}": manindex,
        "{{MANCOUNT}}": str(count),
        "{{TRANSCRIPT}}": html.escape(transcript.rstrip("\n"), quote=False),
        "{{MILESTONE}}": MILESTONE,
        "{{MILESTONE_DATE}}": MILESTONE_DATE,
        "{{KERNEL}}": KERNEL,
        "{{PLATFORM}}": PLATFORM,
        "{{GROFF}}": html.escape(version),
    }
    replacements.update({"{{" + k + "}}": v for k, v in source_values().items()})
    replacements["{{RC1_SOURCE_STANDING}}"] = rc1_source_standing()
    replacements["{{RC1_CHECK_STANDING}}"] = rc1_check_standing()
    replacements["{{NATIVE_SCOPE}}"] = (
        'Preview 5 runs one tested Linux program, a build of DOOM, under a supervisor and one tested DOS game inside DOSBox. General Linux and DOS compatibility is outside this preview. Keep your old disk and install on a blank one.' if show_tour() else
        'The published previews do not run Unix or Linux binaries. Existing Unix or Linux software needs porting. The published developer previews have no staged upgrade or rollback; a newer preview requires a new machine.')
    replacements["{{ADMIN_SCOPE}}"] = (
        'with local sign-in and optional SSH in Preview 5.' if show_tour() else
        'administered over SSH.')
    replacements["{{DESKTOP_SCOPE}}"] = (
        'Preview 5 includes the keyboard-driven MWM desktop under QEMU. The demonstrated Linux and DOS paths cover specific programs. Physical hardware remains unqualified.' if show_tour() else
        'the published developer previews run only as a single-operator system under QEMU, and no desktop, physical hardware or foreign-binary support is claimed.')
    replacements["{{PORT_SCOPE}}"] = (
        'General-purpose Unix or Linux binary compatibility, beyond the tested programs —' if show_tour() else
        'Running existing Unix or Linux software without porting;')
    pages = 0
    hidden = set()
    for page in sorted((SRC / "pages").rglob("index.html")):
        rel = page.parent.relative_to(SRC / "pages")
        url = "/" if str(rel) == "." else f"/{rel.as_posix()}/"
        meta, body = parse_page(page)
        if "{{DEVELOPMENT}}" in body:
            section = (ROOT / "content/preview-5" / (rel.name or "home")).with_suffix(".html")
            body = body.replace("{{DEVELOPMENT}}", section.read_text() if show_tour() else "")
        for key, value in replacements.items():
            body = body.replace(key, value)
        leftover = re.search(r"\{\{[A-Z_]+\}\}", body)
        if leftover:
            fail(f"{page}: unknown placeholder {leftover.group(0)}")
        unlisted = meta.get("unlisted") == "yes"
        if unlisted:
            hidden.add(url)
        write(url, layout(url, meta["title"], meta["description"], body, unlisted=unlisted))
        pages += 1
    if RELEASE["binary_preview"]:
        write("/try/", layout("/try/", "Try ABSD", try_description(), try_page()))
        pages += 1
    for relative, data in binary_outputs().items():
        path = OUT / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        pages += relative.endswith(".html")
    for record in documentation_records():
        for relative, text in documentation_outputs(record, version).items():
            path = OUT / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    # GitHub Pages serves /404.html for any path that does not exist.
    not_found = """<h1>Page not found</h1>
<p>There is no page at this address. The site is small; everything is one step from here:</p>
<ul>
<li><a href="/">Home</a></li>
<li><a href="/status/">Status</a>: what works and what has been qualified</li>
<li><a href="/manual/">Manual</a>: the operator's manual pages</li>
<li><a href="/about/">About</a>: what ABSD is and how to follow it</li>
<li><a href="/status/#source">Source</a>: where the source is and what can be run</li>
</ul>"""
    # /man/ is the natural parent of every manual page URL; the index is /manual/.
    write("/man/", layout("/man/", "Manual pages", "ABSD manual pages: the index is at /manual/.",
                          '<h1>Manual pages</h1>\n<p>The index of manual pages is the <a href="/manual/">manual</a>.</p>',
                          unlisted=True))
    hidden.add("/man/")
    (OUT / "404.html").write_text(
        layout("/404.html", "Page not found", "No page at this address on absd.dev.", not_found, unlisted=True),
        encoding="utf-8")
    (OUT / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {BASE}/sitemap.xml\n")
    urls = sorted(str(p.parent.relative_to(OUT)) for p in OUT.rglob("index.html"))
    # Unlisted pages are built and reachable by URL, but carry noindex and
    # stay out of the sitemap until a listed page links to them.
    urls = [u for u in urls if ("/" if u == "." else f"/{u}/") not in hidden]
    sitemap = "".join(f"<url><loc>{BASE}/{'' if u == '.' else u + '/'}</loc></url>\n" for u in urls)
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + sitemap + "</urlset>\n")
    print(f"build: {pages} pages, {count} manual pages -> {OUT.relative_to(ROOT)}/")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
