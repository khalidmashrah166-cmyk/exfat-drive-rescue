---
name: exfat-drive-rescue
description: Rescue files from, and rebuild in place, an exFAT external drive that will not mount on a Mac (shows as "Untitled", empty, or with its folders gone). Use whenever someone says a drive won't mount or lost its folders, and before any First Aid, repair, erase or reformat of a drive that still holds data.
---

# exFAT drive rescue

Follow `README.md` in this folder in order; the tools are in `tools/`. Rules for the agent:

- Everything is read-only until the user has seen a passing dry run and explicitly said to write. Permission to read is not permission to write.
- Never run First Aid, `fsck_exfat` without `-n`, erase or reformat on the damaged drive.
- Never type, read or print the user's password. Use `mk_access_command.py` so they type it into their own Terminal window.
- Identify the drive by volume UUID before every step. Disk numbers change.
- Run the self-test before touching a real drive.
- Rescue and verify sole copies on another drive before proposing a rebuild.
- On read errors or a drive that drops out, stop and recommend a recovery lab.
- Before asking for the write, state plainly what comes back, what is dropped, how many bytes change, and what is not proven.
- A passing checker proves structure, not file contents. Say so.
