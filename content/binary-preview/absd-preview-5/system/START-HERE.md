# ABSD Developer Preview 5

Start on a blank virtual disk. Allow time for the installer to write and verify the system.

1. Check SHA256SUMS against a trusted copy. Run `sha256sum -c SHA256SUMS` here before extracting anything.
2. Use [Installation](INSTALLATION.md) with installer.iso and a new virtual disk. Preserve your current disk. No in-place upgrade or physical installation is qualified by this kit.
3. Follow [Your first session](QUICKSTART.md). Try the editor, then [compile a program](DEVELOPER.md). Save a file and check that you can read it after shutdown and restart.
4. On the host, keep the VM in a separate directory. In the directory with `installer.iso`, run `tar -xzf absd-preview-5-software.tar.gz` and then `(cd kit && sha256sum --strict -c SHA256SUMS)`. Stop if either fails. Read `kit/README.md` for commands with the supplied digests.
5. Follow the [isolated transfer example](OPERATOR.md#isolated-qemu-transfer). The source helper `offer.py` is also supplied beside `installer.iso`. Copy it beside the VM disk. In that VM directory create a fresh `kit` subdirectory and copy only `kit/cal.tgz` and `kit/longest.c` into it. Keep the original kit with its instructions and checksums separately. Never take a digest from the same unauthenticated connection as a download.

The release ID is `absd-preview-5`. [Capabilities](CAPABILITIES.md) records the commands and the observed results by build. [Known limitations](LIMITATIONS.md) and the [changelog](CHANGELOG.md) describe scope. The software example, optional game files and operating system are separate.

## Contents

The installed files are listed in INSTALLED-MANIFEST. STOCK-PLAN.json describes the blank attended setup. Use SBOM.json and notices.tar.gz with the corresponding sources in sources/. Keep source-notices.tar.gz with absd-preview-5-source.tar.gz as described in [Source notices](SOURCE-NOTICES.md). Keep the entire source directory with this image.

## Other materials

Keep the games directory next to this one for the optional [game
instructions](../games/LAUNCH.md). For the full source references, verify
the archive using the checksums above. In a fresh directory, extract
`sources/absd-preview-5-source.tar.gz` with `tar -xzf` and read
`absd-preview-5/README.md`. The standalone C guide points to two deeper
references by their paths inside that archive.
