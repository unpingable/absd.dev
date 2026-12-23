# ABSD Developer Preview 5

You can play DOOM.
Native. Linux. DOS.

An operating system is also included.

Start with a blank virtual disk. Set your password at the local console,
open MWM and write a program. Edit it, run it and start the computer
again. Your files and your package selections stay on the installed disk.

## Coming from Preview 4

Keep your old disk. Preview 4 used a prepared image, workstation
enrollment and an SSH login. Preview 5 uses an attended installer and a
local operator account. The installer takes over a whole disk. Back up
your work and move personal files separately. No in-place upgrade or
physical installation has been qualified.

The C compiler is on the ordinary command path. The 96 entries in
`/bin` include the editor, MWM, package manager, compiler, make, Awk,
search and archive tools. Run `man software` to explore. Use
`graphical mwm` for the desktop or stay at the shell and follow the C example in
`system/DEVELOPER.md`. Save your work and use `shutdown` to power off.

Transfer the included line-length program and calendar archive on an
isolated network. Inspect the source and compile it locally. Check the
package digest, inspect its declared access and choose the version you
want to run. For GitHub downloads the two-stage HTTPS command checks
both hosts and requires the expected file digest. SSH enrollment is
optional. See `system/OPERATOR.md` for enrollment, transfer and file recovery.

## Files and first boot

Use a Linux x86-64 workstation with KVM, QEMU and OVMF. The tested setup
for the December 23 installation used QEMU 8.2.2 with KVM,
4 GiB of guest RAM and an empty 4 GiB SATA disk. Extract in a new
directory after verifying the release checksums against a trusted copy.

```sh
sha256sum --strict -c SHA256SUMS
tar -xzf absd-preview-5-system.tar.gz
(cd system && sha256sum --strict -c SHA256SUMS)
```

The outer list covers both archives. If you have only the system,
replace the first command with the single-file check on the
[download page](https://absd.dev/releases/absd-preview-5/). Read `system/START-HERE.md` and
`system/INSTALLATION.md` before starting `system/installer.iso`. Keep
the notices, source notices, SBOM and source archives together. The
system archive also includes the software exercises, full changelog,
capability inventory and known limitations.

## One level three ways

The separate `absd-preview-5-games.tar.gz` extracts beside `system/`.
Verify both files before unpacking the games. The [download page](https://absd.dev/releases/absd-preview-5/)
includes the checks for the inner files and shared materials.
Start with `games/README.md` and `games/LAUNCH.md`. The native port and
Freedoom data are included in this optional download. Build the Linux
game on a separate x86-64 Linux machine. For DOSBox, obtain the specified
FreeDOS ZIP and check its digest before extracting the SMMU files.

Select **ABSD with one processor** to play all three paths in one session.
The Linux game needs that entry. Hold Right Ctrl to fire, then release
it. In each test the ammunition count fell from 50 to 45. Hold Up to
move, tap Space to use and hold Right to turn. Press F10, then Y to
quit. Check `echo $?` for status 0, then run `why graphical`.
Each game started again on the same boot. A serial interrupt ended
a separate DOSBox session with status 130 and restored the console.
The December 23 test covered keyboard gameplay under virtualization.
See [the capability inventory](https://absd.dev/releases/absd-preview-5/system/CAPABILITIES.md) for the installer
identity and which results apply to each build. Sound, mouse
input, scaling, Quake and physical hardware remain unverified.

## Limits

The system is experimental. Check long commands before pressing Enter.
Fast simulated USB input sometimes dropped or repeated a key. Storage
drained on the tested shutdown path, but completion of pending network
DMA remained unconfirmed. Check the machine's isolation warnings
before deciding where to run it.

## Acknowledgements

This product includes software developed at Cygnus Support, Inc.

This product includes software developed by the University of California, Berkeley.

This product includes software developed by the University of California, Berkeley and its contributors

This software includes regular-expression code written by Henry Spencer
(Copyright 1992, 1993, 1994 Henry Spencer), derived from software contributed
to Berkeley by Henry Spencer. It is an altered version: OpenBSD libc/regex as
adapted by the LLVM project.

The root store data comes from the Common CA Database (CCADB) and is used under CDLA-Permissive-2.0 and the CCADB Data Usage Terms. Its use implies no endorsement by the CCADB or its contributors.
