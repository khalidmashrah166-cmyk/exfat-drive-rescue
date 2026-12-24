# exFAT drive rescue (Mac)

Your external drive will not mount, shows up as "Untitled", or lost all its folders. Often the files are still there and only the drive's index is damaged. These tools:

1. **Rescue:** read the raw disk, find the folders nothing points at any more, and copy the files to another drive. Read-only.
2. **Rebuild:** write a new top-level folder list, name table and used-space map, so the drive mounts again with its folders. A small write that you approve after a dry run.

They were written to save a 4 TB drive with 3.1 TB of footage on it. It mounts again, and all 26,100 rescued files on it matched their checksums.

> **Read this first**
> - That is one real drive, plus a practice image. No guarantees. If the data is priceless and has no copy, a professional recovery lab is the safer choice.
> - **Do not run First Aid, repair, erase or reformat on the drive before the rescue.** With a blank folder list, a repair can treat your folders as free space.
> - **If the drive clicks, disappears or gives read errors, stop.** That is failing hardware, which these tools do not handle.
> - Rescue first, rebuild second. Never rebuild a drive that holds the only copy of something.

## Is this your problem?

It fits if the drive is **exFAT**, shows in `diskutil list` at its full size, and does not mount or mounts with folders missing. It does not cover APFS, HFS+ or NTFS, hardware failure, or a drive that was reformatted and then filled again.

The rebuild also needs the layout macOS makes when it formats exFAT (space map, name table and top folder in a row) and 512-byte sectors. If yours differs, it stops without writing. The rescue half still works with other layouts if the space map starts at cluster 2 or the root still lists it.

You need a Mac, Python 3.9 or newer (`xcode-select --install` provides one) and a healthy drive with room for the files. There is nothing else to install.

## 0. Prove the tools work on your Mac

This uses a made-up 1 GB practice image and touches no real drive.

```bash
git clone https://github.com/khalidmashrah166-cmyk/exfat-drive-rescue.git && cd exfat-drive-rescue
export TOOLS="$PWD/tools"
python3 "$TOOLS/make_practice.py" /private/tmp/rescue-practice
python3 "$TOOLS/selftest.py" /private/tmp/rescue-practice
```

Look for `checker on the rebuilt image: rc 0`, `different: 0`, `expected to be missing: True` and `after undo the image equals the damaged one: True`. **Do not skip this:** it also creates `upcase_apple.bin`, the standard name table, which the later steps need.

## 1. Find the drive and allow reading

```bash
diskutil list
diskutil info disk10s2 | grep -E "Volume UUID|Protocol"
```

`disk10s2` is an example. Match yours by size, and note the UUID. **The number changes when you replug, so check the UUID again before every step.** Then:

```bash
python3 "$TOOLS/mk_access_command.py" disk10s2 YOUR-UUID read /private/tmp
open -a Terminal /private/tmp/drive_read_access.command
```

A window opens and asks for your Mac password. It allows reading of that one drive until you unplug it or restart. Only type the password at the `Mac password:` prompt.

## 2. Scan

Work in an empty folder on a healthy drive, because the tools write their results where you run them.

```bash
mkdir ~/rescue && cd ~/rescue
export EXFAT_DEV=/dev/rdisk10s2        # note the r in rdisk
python3 "$TOOLS/dump_bitmap.py"
python3 "$TOOLS/scan.py"               # can take a long time; safe to stop and restart
python3 "$TOOLS/audit.py"              # shows damage and overwritten areas
python3 "$TOOLS/pass2.py"              # searches "free" space too, since the map can be out of date
python3 "$TOOLS/list_orphans.py"
```

The last one lists the folders it found with a peek at what is inside. Their names were in the damaged part, so **open `names.json`, name each folder, and delete the lines you do not want** (such as system folders).

## 3. Copy the files off

```bash
python3 "$TOOLS/build_jobs.py" "MY DRIVE"      # the drive's name, at most 11 characters
python3 "$TOOLS/recover.py" jobs.json "/Volumes/HEALTHY/rescued"
python3 "$TOOLS/verify_copy.py" "/Volumes/HEALTHY/rescued" recover_log.jsonl
python3 "$TOOLS/zeroscan.py" "/Volumes/HEALTHY/rescued"
```

`broken.json` lists files that cannot be copied whole. Files reported as `LOOKS DAMAGED` were probably overwritten earlier. Matching checksums only prove that the copy equals what the drive held, so **open a good sample of files yourself.** To copy only part of it, remove entries from `jobs.json`.

**You can stop here.** Your files are safe, and you can reformat the drive. The rebuild is for when you want the drive itself back, for example because you have no room to copy everything.

## 4. Dry run of the rebuild

```bash
mkdir -p out /private/tmp/standin
python3 "$TOOLS/dryrun.py" $EXFAT_DEV out spec.json /private/tmp/standin
```

This reads the drive and writes only to a stand-in image. It plans the change, applies it to the stand-in, runs Apple's own checker, mounts it and compares every file name and size. It must end with **`DRY RUN PASSED`**. `spec.json` treats every file in `jobs.json` as already rescued, so finish step 3 first.

Read the **retired records**. Those files disappear from the drive because their data was overwritten or their map is lost. Each one should be a known loss or safely copied. Then save the raw space they leave behind:

```bash
python3 "$TOOLS/retired_clusters.py" $EXFAT_DEV out spec.json
python3 "$TOOLS/savefreed.py" $EXFAT_DEV out "/Volumes/HEALTHY/leftovers" out/extra_runs.json
```

## 5. Write it

This is the only step that changes your drive. Copy `out/patch.pkl` somewhere safe first: it holds the old bytes and is your undo. Allow writing the same way as in step 1, with `write` instead of `read`, then:

```bash
SHA=$(shasum -a 256 out/patch.pkl | cut -d' ' -f1)
EXPECT_UUID=YOUR-UUID python3 "$TOOLS/write_real.py" $EXFAT_DEV out/patch.pkl $SHA drive
```

It checks every spot before writing, reads each one back, and runs Apple's checker. If the check fails, it puts the old bytes back.

To undo it yourself, add `reverse` to the end of that command. This only works **before** the drive has been mounted for writing.

## 6. Verify, then use it

```bash
diskutil mount readOnly disk10s2
python3 "$TOOLS/verify_mounted.py" $EXFAT_DEV "/Volumes/MY DRIVE" out/plan.json out jobs.json recover_log.jsonl
```

After `VERIFY PASSED`:

```bash
diskutil unmount disk10s2 && diskutil mount disk10s2
```

Keep the rescued copy. **Always eject before unplugging:** exFAT keeps no journal, and pulling the drive is a common way to end up here.

## If something goes wrong

- **`Permission denied`:** the drive was replugged. Repeat step 1.
- **`no mountable file systems` in the dry run:** the mount folder must be outside Downloads, Documents and Desktop.
- **`UNRESOLVED overlaps`:** two files claim the same space, and the tool will not guess. Work out which is newer, and add the name of its top-level folder to `prefer` in `spec.json`.
- **`NOTE ... first cluster is full, may continue`:** that folder may be longer than the tool can see. Check it before you rebuild.

## Using it with Claude Code

`SKILL.md` is included. Clone this repo into `~/.claude/skills/exfat-drive-rescue` and tell Claude your drive will not mount.

## License

MIT. Use at your own risk.
