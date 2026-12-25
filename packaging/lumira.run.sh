#!/bin/sh
# Lumira Studio for Linux. Puts Lumira in a "Lumira" folder next to this file and starts it.
# It needs no root and installs nothing: delete the folder and it is gone.
#   --dir FOLDER   put the Lumira folder somewhere else
#   --extract      only unpack, do not start
set -e
size=@SIZE@ sum=@SHA256@
self=$(readlink -f "$0") start=1
dir=$(dirname "$self")
while [ $# -gt 0 ]; do
  case $1 in
    --dir) dir=$2; shift 2 ;;
    --extract) start=0; shift ;;
    -h|--help) sed -n '2,5s/^# \{0,1\}//p' "$self"; exit ;;
    *) break ;;
  esac
done
[ "$(basename "$dir")" = Lumira ] || dir=$dir/Lumira
mkdir -p "$dir"
app=$dir/Lumira-linux
if [ ! -f "$app" ] || [ "$(sha256sum < "$app" | cut -d' ' -f1)" != $sum ]; then
  tail -c $size "$self" > "$app.part"
  if [ "$(sha256sum < "$app.part" | cut -d' ' -f1)" != $sum ]; then
    rm -f "$app.part"; echo "This download is damaged. Please download it again." >&2; exit 1
  fi
  chmod +x "$app.part"; mv -f "$app.part" "$app"
fi
[ $start = 1 ] || { echo "Unpacked to $dir"; exit; }
exec "$app" "$@"
