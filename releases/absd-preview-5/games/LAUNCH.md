# Launch one level three ways

Start with an installed ABSD Developer Preview 5 system and its local
console. Use the operator account. Save your work and leave MWM before
launching a game. These instructions use `/home/operator`. Use fresh
filenames and a new directory for the game data.

## Prepare files on Linux

After checking the handoff as described in README.md, run the following
commands from the games directory. Use a fresh working directory on
each attempt.

    mkdir play
    cd play
    mkdir native data linux dos supplement upload
    tar -xzf ../native/doom-20261211.tgz -C native
    tar -xzf ../freedoom-0.13.0.tgz -C data
    tar -xzf ../linux/supervisor.tar.gz -C linux
    tar -xzf ../dos/dosbox.tar.gz -C dos
    tar -xzf ../dos/supplement.tar.gz -C supplement
    (cd ../../system/sources && sha256sum --strict -c ../../games/play/supplement/ATTACHMENTS.sha256)
    cp native/root/bin/doom upload/doom
    cp data/root/data/freedoom1.wad upload/DOOM.WAD
    cp linux/linux upload/linux
    cp dos/bin/dosbox upload/dosbox

For **native** play, use just `upload/doom` and `upload/DOOM.WAD`.

For **Linux** play, follow `linux/BUILD.md` in a fresh directory. Copy
the resulting file to `upload/foreign`. That program and the supervisor
`upload/linux` are separate executables.

For **DOS** play, follow `linux/DOOM-DATA.md` in a fresh directory. The
recipe checks the entire upstream FreeDOS ZIP before it extracts files.
From the play directory, set `extracted` to the absolute path of the
resulting `doom-dos` directory and run

    cmp "$extracted/DOOM.WAD" upload/DOOM.WAD
    cp "$extracted/SMMU.EXE" "$extracted/SMMU.WAD" upload/

Stop if either the ZIP check or the comparison fails. Keep the ZIP and
its upstream documentation. Do not share the upload directory.

## Transfer only the files for your route

On Linux, run `sha256sum upload/*` and keep the results. On ABSD, sign in
at the local console and run

    cd /home/operator
    mkdir doom-dos

Transfer the files over enrolled SFTP. Put `doom`, `linux`, `foreign` and
`dosbox` directly under `/home/operator` as needed. Put `DOOM.WAD` and
any `SMMU.EXE` and `SMMU.WAD` in `/home/operator/doom-dos` with those
uppercase names. Leave unrelated files out of the writable DOS directory.

For example, start SFTP from the play directory on Linux using the
enrollment and host-key checks in [the operator handbook](../system/OPERATOR.md).
The remote session starts in the operator home. For all three routes, use
the following SFTP commands. Omit files you do not need.

    put upload/doom doom
    put upload/linux linux
    put upload/foreign foreign
    put upload/dosbox dosbox
    put upload/DOOM.WAD doom-dos/DOOM.WAD
    put upload/SMMU.EXE doom-dos/SMMU.EXE
    put upload/SMMU.WAD doom-dos/SMMU.WAD
    quit

Alternatively, use a trusted isolated file server that serves the required
files privately and temporarily. For example, replace HOST with the server
address and run only the commands for your chosen routes. The isolated
HTTP transfer was exercised on the candidate. Enrolled SFTP was not
exercised in the game session. HTTP does not authenticate the server.
Check long commands before pressing Enter, especially with an automated
virtual keyboard.

    net fetch http://HOST/linux linux
    net fetch http://HOST/foreign foreign
    net fetch http://HOST/doom doom
    net fetch http://HOST/dosbox dosbox
    net fetch http://HOST/SMMU.EXE doom-dos/SMMU.EXE
    net fetch http://HOST/SMMU.WAD doom-dos/SMMU.WAD
    net fetch http://HOST/DOOM.WAD doom-dos/DOOM.WAD

Check every transferred file against the digests recorded on Linux,
using `sha256sum FILE` for each one. The common DOOM.WAD must have SHA-256
`7323bcc168c5a45ff10749b339960e98314740a734c30d4b9f3337001f9e703d`.
Do not run any file with a mismatched digest. Run `sync` before rebooting.

## Play

For the Linux route, select **ABSD with one processor** in the installed
boot menu. Low-address Linux applications cannot run with multiple active
user processors. The selection applies to this boot. You can play all
three routes on that entry. Reboot normally to restore automatic selection.

Sign in locally, run `cd /home/operator` and choose one command. Enter the
entire line even if it wraps. Each route starts on E1M1.

### Native ABSD

    graphical ./doom -iwad /home/operator/doom-dos/DOOM.WAD -warp 1 1

### Linux compatibility supervisor

    graphical ./linux --read /home/operator/doom-dos/DOOM.WAD /home/operator/foreign -iwad /home/operator/doom-dos/DOOM.WAD -nosound -nomusic -warp 1 1

### DOSBox

    graphical access run --only /home/operator/doom-dos -- /home/operator/dosbox

The Linux supervisor gets read access to the IWAD. DOSBox gets the
specified writable directory so it can save its configuration.

At the start of E1M1, hold Right Ctrl to fire, then release it.
Watch the ammunition count fall from 50. Hold Up to move forward,
tap Space to use and hold Right to turn. Check that the view changes.
Press F10, then Y to quit. At the shell, `echo $?` should print 0 after
a normal exit. Use `why graphical` to inspect how the session ended.
Repeat the launch command to play again. A forced end can return 130.
A serial interrupt and a USB keyboard shortcut are different inputs.
Save work before playing. Sound and mouse operation are outside this
keyboard walkthrough.
