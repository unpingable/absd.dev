#!/usr/bin/env python3
"""Render, stage, select or check release docs locally; never publishes.

render produces unsealed documentation before the producer hashes it.
stage verifies sealed assets and imports exact source metadata/manual pages.
stage-preview5 renders a held two-archive review outside the checkout.
select archives the previous binary record and selects a verified new one.
export/check writes or compares the release README fragment and quickstart.
"""
import argparse
import html
import re
import json
import pathlib
import sys
import datetime
import hashlib
import tarfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import release_docs


def write_exact(path, data):
    if path.exists() and path.read_bytes() != data:
        raise ValueError(f"refusing to overwrite historical record {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)


def stage_preview5(assets, out):
    """Render the held recipient guides without selecting a public release."""
    import build
    assets = assets.resolve()
    if not build.show_tour() or any(out.resolve().is_relative_to(p) for p in (ROOT, assets)):
        raise ValueError("use the Preview 5 selection and a fresh review directory outside the site and assets")
    tag = "absd-preview-5"
    tour = ROOT / "content/preview-5"
    sums = release_docs.file_bytes(tour, "SHA256SUMS")
    if sums != release_docs.file_bytes(assets, "SHA256SUMS"):
        raise ValueError("archive checksums differ from the reviewed cut")
    guides = set("""
        system/START-HERE.md system/INSTALLATION.md system/QUICKSTART.md system/DEVELOPER.md
        system/OPERATOR.md system/CAPABILITIES.md system/CHANGELOG.md system/LIMITATIONS.md
        system/SOURCE-NOTICES.md system/SOURCE-MANIFEST.toml system/offer.py system/INSTALLED-MANIFEST
        system/platform/docs/C-INTERFACE.md system/platform/docs/MWM.md
        system/platform/docs/NATIVE-PACKAGES.md system/platform/runtime/src/civil_clock.rs
        system/platform/man/sysinfo.1 system/platform/man/date.1 system/platform/man/clock.1
        system/platform/man/time.conf.5 games/README.md games/LAUNCH.md
    """.split())
    files = {"SHA256SUMS": sums, "RELEASE-NOTES.md": release_docs.file_bytes(ROOT, "RELEASE-NOTES-PREVIEW-5.md")}
    rows = []
    iso = None
    for part, line in zip(("system", "games"), sums.decode().splitlines(), strict=True):
        name = f"{tag}-{part}.tar.gz"
        path = assets / name
        with path.open("rb") as archive:
            digest = hashlib.file_digest(archive, "sha256").hexdigest()
            if line != f"{digest}  {name}":
                raise ValueError(f"{name} does not match the staged digest")
            rows.append(f"<dt><code>{name}</code></dt>"
                        f"<dd>{path.stat().st_size:,} bytes<br>SHA-256 <code>{digest}</code></dd>")
            archive.seek(0)
            with tarfile.open(fileobj=archive, mode="r|gz") as packed:
                for item in packed:
                    if item.name not in guides and item.name != "system/installer.iso":
                        continue
                    target = assets / "recipient" / item.name
                    if not item.isfile() or target.resolve() != target.absolute() or not target.is_file():
                        raise ValueError(f"expected regular recipient file {item.name}")
                    reader = packed.extractfile(item)
                    if item.name == "system/installer.iso":
                        iso = hashlib.file_digest(reader, "sha256").hexdigest()
                        with target.open("rb") as stream:
                            if hashlib.file_digest(stream, "sha256").hexdigest() != iso:
                                raise ValueError("recipient installer differs from the archive")
                        continue
                    data = reader.read()
                    if data != target.read_bytes():
                        raise ValueError(f"recipient guide differs from the archive: {item.name}")
                    files[item.name] = data
        if part == "system":
            system_digest = digest
    if not iso or guides - files.keys():
        raise ValueError("missing recipient guide")
    # The source tar belongs inside the system download, never in Pages.
    guide = "system/platform/docs/C-INTERFACE.md"
    files[guide] = files[guide].replace(b"../../sources/absd-preview-5-source.tar.gz", b"../../../index.html#source")
    meta, body = build.parse_page(tour / "download.html")
    commands = build.preview5_commands(files["system/CAPABILITIES.md"].decode(),
                                 files.pop("system/INSTALLED-MANIFEST").decode())
    body = build.preview5_links(build.BINARY[0], body).replace("{{COMMANDS}}", commands)
    body = body.replace("{{ARCHIVES}}", '<dl class="terms">' + "".join(rows) + "</dl>")
    body = body.replace("{{SYSTEM_SHA}}", system_digest).replace("{{ISO_SHA}}", iso)
    files["index.html"] = build.layout(f"/releases/{tag}/", meta["title"], meta["description"],
                                       body, unlisted=True).encode()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, data in files.items():
        write_exact(out / "releases" / tag / name, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("render", "stage-preview5", "stage", "select", "export", "check", "reachable"))
    parser.add_argument("--record", type=pathlib.Path)
    parser.add_argument("--manifest", type=pathlib.Path)
    parser.add_argument("--assets", type=pathlib.Path)
    parser.add_argument("--source", type=pathlib.Path)
    parser.add_argument("--out", type=pathlib.Path)
    args = parser.parse_args()
    if args.command == "stage-preview5":
        if not args.assets or not args.out or args.record or args.source or args.manifest:
            parser.error("stage-preview5 requires only --assets and --out")
        stage_preview5(args.assets, args.out)
        print("Staged private Preview 5 review. No download links or release selection change.")
        return
    if args.record is None:
        parser.error("--record is required")
    record = json.loads(args.record.read_text())
    import build
    record = build.load_release(args.record, check_documentation=False)
    if args.command == "render":
        if args.manifest is None or args.out is None:
            parser.error("render requires --manifest and --out")
        doc = release_docs.manifest(record, args.manifest.read_bytes())
        args.out.mkdir(parents=True, exist_ok=True)
        for name, text in release_docs.exports(record, doc).items():
            (args.out / name).write_text(text)
        print("Rendered draft documentation; asset verification has not run.")
        return
    # Importing build validates the current selected record as well. A new
    # input is staged separately before it can replace that record.
    if record["binary_preview"] is None:
        raise ValueError("binary documentation requires a binary preview")
    if args.command == "stage":
        if args.assets is None or args.source is None:
            parser.error("stage requires --assets and --source")
        record = release_docs.stage(record, ROOT, args.assets, args.source)
        args.record.write_text(json.dumps(record, indent=2) + "\n")
        print("Staged verified asset metadata and exact source manual; no publication.")
        return
    doc = release_docs.load(record, ROOT)
    if args.command == "reachable":
        if args.out is None:
            parser.error("reachable requires --out for its separate receipt")
        if record['binary_preview']['documentation']['state'] != 'published':
            raise ValueError('reachable is a post-publication check; record state must be published')
        receipt = {'schema_version': 1, 'release_id': record['release_id'],
                   'time': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   'record_sha256': release_docs.digest(args.record.read_bytes()), 'files': [],
                   'disposition': 'INCOMPLETE', 'scope': 'Public bytes at pinned URLs; no authenticity, authorization or boot claim.'}
        try:
            for asset in record['binary_preview']['assets']:
                h, size = hashlib.sha256(), 0
                with urllib.request.urlopen(asset['url'], timeout=45) as response:
                    if not response.geturl().startswith('https://'):
                        raise ValueError('asset redirected away from HTTPS')
                    while chunk := response.read(1024 * 1024):
                        h.update(chunk)
                        size += len(chunk)
                        if size > asset['bytes']:
                            raise ValueError('published asset is larger than recorded: ' + asset['name'])
                if size != asset['bytes'] or h.hexdigest() != asset['sha256']:
                    raise ValueError('published asset differs: ' + asset['name'])
                receipt['files'].append({'url': asset['url'], 'bytes': size, 'sha256': h.hexdigest()})
            with urllib.request.urlopen(record['binary_preview']['sums_url'], timeout=45) as response:
                sums = response.read(1024 * 1024 + 1)
                if len(sums) > 1024 * 1024 or sums.decode('ascii').splitlines() != record['binary_preview']['sums']:
                    raise ValueError('published SHA256SUMS disagrees')
            receipt['disposition'] = 'PASS'
        except Exception as error:
            receipt['disposition'] = 'FAIL'
            receipt['error_type'] = type(error).__name__
            raise
        finally:
            # Never store redirect URLs: provider redirects may contain
            # temporary query parameters. The canonical public URL is enough.
            with args.out.open('x') as handle:
                handle.write(json.dumps(receipt, indent=2)+'\n')
        print('Public release reachability: PASS; boot rehearsal remains separate.')
        return
    if args.command == "select":
        if build.RELEASE["binary_preview"] is not None and build.RELEASE["release_id"] != record["release_id"]:
            old = release_docs.release_dir(ROOT, build.RELEASE) / "release.json"
            write_exact(old, build.RELEASE_PATH.read_bytes())
        build.RELEASE_PATH.write_text(args.record.read_text())
        print("Selected local release record; prior binary record preserved; no publication.")
        return
    if args.out is None:
        parser.error("export/check requires --out")
    for name, text in release_docs.exports(record, doc).items():
        path = args.out / name
        if args.command == "check":
            if not path.is_file() or path.read_text() != text:
                raise ValueError(f"release documentation disagrees: {name}")
        else:
            args.out.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    print(f"Release documentation {args.command}: PASS")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        print(f"release-docs: REFUSED {error}", file=sys.stderr)
        sys.exit(1)
