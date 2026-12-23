# DOOM on ABSD Developer Preview 5

Play Freedoom Phase 1 with a native ABSD engine, a Linux executable under
the ABSD supervisor, or a DOS game inside DOSBox. The base installer does
not install games. The native route needs no external game download.
The Linux route requires you to build the Linux program on a separate
x86-64 Linux computer. The DOS route requires files you obtain from FreeDOS.

Keep this directory next to the matching `system` directory. On a Linux
computer, verify the handoff against a trusted copy of its checksums.
From this directory run

    sha256sum --strict -c SHA256SUMS
    (cd ../system && sha256sum --strict -c ../games/SYSTEM.sha256)

Then follow [LAUNCH.md](LAUNCH.md). It uses the local console and copies
the executable files into your home directory. It makes no change to
the boot image or base installation.

## Sources and permissions

Keep these attachments together. Keep copyright notices and the upstream
terms with each copy.

* `freedoom-0.13.0.tgz` supplies the Phase 1 data and its BSD terms in
  `root/licenses/freedoom-COPYING.txt`. No commercial game data is included.
* `native/doom-20261211.tgz` contains the native engine, its receipt and
  notices. Its combined executable uses GPLv3. Accompany it with
  `native/doom-source.tar.gz` and `native/doomgeneric.map`. Read
  `root/notices/LINKAGE.txt` in the engine package and `REBUILD.md` in
  the source tree for the changes and build command.
* `linux/supervisor.tar.gz` includes the supervisor, matching build recipe,
  notice inventory and instructions for building the separate Linux engine.
  Read its README.md for the supervisor rebuild. Use the shared source
  archive, Rust sources and notices listed in SYSTEM.sha256. The static
  Linux game executable is outside this distribution.
* `dos/dosbox.tar.gz` includes the emulator, source, ports, SDL headers,
  link inputs and rebuild instructions. Its combined executable uses GPLv3.
  Keep `dos/supplement.tar.gz` and all source attachments named by its
  ATTACHMENTS.sha256. The supplement covers the emulator's C++ libraries
  and compiler builtins. See the emulator's `notices/README.md` and the
  supplement's README.md. Supply SMMU.EXE and SMMU.WAD separately.

The shared attachments under `../system` include the matched ABSD source,
source notices, binary notices, LLVM, Picolibc, Rust and crate archives.
Rebuilding and using the games does not require changing the system source.
