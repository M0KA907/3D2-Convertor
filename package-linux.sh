#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run ./package-linux.sh from this checkout to rebuild the v1.0.2 assets in dist/.
set -euo pipefail
cd -- "$(dirname -- "$0")"
umask 022
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
root=3D2-Convertor
archive=$root-linux-source.tar.gz

# Only the packaged README comes from outside the released source tree.
git archive --prefix="$root/" v1.0.2 LICENSE NOTICE convert install.sh sources.json tools |
    tar -xf - -C "$stage"
cat > "$stage/$root/README.md" <<'README'
# 3D2-Convertor

Tested and working on GDO-101M.

## Requirements

All dependencies must be installed or obtained separately before running `install.sh`. The installer validates your dependencies and saves their locations for subsequent builds.

| Install on x86-64 Linux | Required |
| --- | --- |
| Tools | [Bash](https://www.gnu.org/software/bash/), [Git](https://git-scm.com/), [Python 3.11+](https://www.python.org/) |
| [32-bit glibc](https://www.gnu.org/software/libc/) | `/lib/ld-linux.so.2` |
| [FluidSynth](https://github.com/FluidSynth/fluidsynth) | `libfluidsynth.so.3` |

| Local input | What to supply |
| --- | --- |
| `--engine` | [Olde-Skuul/doom3do](https://github.com/Olde-Skuul/doom3do/tree/8a5cdae476e09f2bedd2cc4dcd105dae4b35d4af) Git checkout |
| `--devkit` | [trapexit/3do-devkit](https://github.com/trapexit/3do-devkit/tree/54c277b1f2eb7b50961c56ea39a23b85075af305) Git checkout with ARM tools, libraries, `modbin`, `3dt`, `AppStartup` and `System` |
| `--soundfont` | General MIDI soundfont (`.sf2`) |
| `--wad` | Doom II IWAD (`DOOM2.WAD`) |
| `--iso` | US 3DO Doom ISO with movie intro and 2048-byte sectors |

Both repositories must be Git checkouts at the exact revisions linked above. GitHub ZIP downloads are unsupported.

[Source revisions](sources.json) · [Credits and licenses](NOTICE)

## 1. Configure once

Run from the extracted folder without `sudo`. Replace the paths with yours.

```bash
./install.sh \
  --engine "/path/to/doom3do" \
  --devkit "/path/to/3do-devkit" \
  --soundfont "/path/to/bank.sf2"
```

Configuration is saved in `~/.cache/3d2/`. Keep the supplied dependencies accessible. Rerun `install.sh` if their locations change.

## 2. Build the disc

```bash
./convert \
  --wad "/path/to/DOOM2.WAD" \
  --iso "/path/to/3DO Doom.iso"
```

**Output** · `~/3D2-Disc/D2-preview.iso`

- **Rebuild** · Add `--output "$HOME/3D2-Disc-2"` to use a new folder.
- **Audio stall** · Prefix the affected command with `ALSA_CONFIG_PATH=/dev/null`.

## 3. Disc signing and verification

The converter automatically signs and verifies the generated ISO using [3dt](https://github.com/trapexit/3dt), included in the required 3DO devkit.

No additional signing is required for retail hardware.

To manually verify the generated ISO:

```bash
"/path/to/3do-devkit/bin/tools/linux/3dt" verify \
  "$HOME/3D2-Disc/D2-preview.iso"
```

Do not burn an image that fails verification.

## 4. Burn the disc

Physical hardware requires a CD writer and a blank CD-R.

Recommended software:

- [K3b](https://apps.kde.org/k3b/) · Linux
- [ImgBurn](https://www.imgburn.com/) · Windows

1. Insert a blank CD-R.
2. Open your preferred disc-burning software.
3. Select **Burn Image** or **Write image file to disc**.
4. Select `D2-preview.iso`.
5. Select your CD writer and a supported write speed.
6. Enable disc finalization and verification where available.
7. Burn the disc and wait for verification to complete.
8. Insert the finished disc into your 3DO and power on the console.

**Important:** Burn the ISO as a disc image. Do not copy the ISO onto a data CD or extract its contents before burning.
README

# Match the original archive's order, permissions, ownership and fixed timestamp.
LC_ALL=C tar --format=ustar --sort=name --owner=root --group=root \
    --mode='u=rwX,go=rX' --mtime=@946684800 -C "$stage" -cf - "$root" |
    gzip -n > "$stage/$archive"
(cd "$stage" && sha256sum "$archive" > SHA256SUMS)
mkdir -p dist
mv "$stage/$archive" "$stage/SHA256SUMS" dist/
