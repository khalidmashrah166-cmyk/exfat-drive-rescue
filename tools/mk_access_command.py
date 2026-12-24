"""Make a double-clickable .command that asks the user for their Mac password and opens raw access to ONE volume.

  mk_access_command.py <diskNsM> <volume UUID> <read|write> <output folder OUTSIDE Downloads/Documents/Desktop>

Then:  open -a Terminal <output>/drive_<read|write>_access.command
The user types only their password. read = chmod o+r on the whole disk and the slice; write = chmod o+rw on the slice.
Never type the password for them, and make the write one only after they have seen a passing dry run and said go."""
import sys, os, re
slice_, uuid, mode, out = sys.argv[1:5]
m = re.fullmatch(r'(disk\d+)s\d+', slice_)
assert m and mode in ('read', 'write')
whole = m.group(1)
cmd = 'chmod o+r /dev/r%s /dev/r%s' % (whole, slice_) if mode == 'read' else 'chmod o+rw /dev/r%s' % slice_
title = 'allow the drive to be READ' if mode == 'read' else 'allow the rebuild to be WRITTEN'
body = '''#!/bin/zsh
WANT="%s"
clear
echo "=============================================="
echo "  DRIVE RESCUE  -  %s"
echo "=============================================="
echo
GOT=$(diskutil info %s 2>/dev/null | awk -F': *' '/Volume UUID/{print $2}')
if [ "$GOT" != "$WANT" ]; then
  echo "The drive is not where it was (it may have been unplugged)."
  echo "Nothing was changed. Close this window and go back to the README."
  exit 1
fi
echo "Type your Mac password below and press Return."
echo "Nothing shows on screen while you type. That is normal."
echo
if sudo -p "Mac password: " %s; then
  echo
  echo "ACCESS ON. You can close this window and go back to what you were doing."
else
  echo
  echo "That did not work. Nothing was changed. Close this window and go back to the README."
fi
''' % (uuid, title, slice_, cmd)
p = os.path.join(out, 'drive_%s_access.command' % mode)
open(p, 'w').write(body)
os.chmod(p, 0o755)
print(p)
