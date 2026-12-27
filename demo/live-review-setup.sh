#!/bin/bash
# Build the folder for one live review run by a person.
#
#   demo/live-review-setup.sh [folder]            default folder: ~/flowbook-live
#   demo/live-review-setup.sh --remove [folder]   remove what this script made there
#
# It makes, in a new or empty folder:
#   repo/          a sample project with Flowbook set up, on branch `main`
#   review/        a worktree of it on branch `discount-option`: the change to review
#   bin/flowbook   starts the Flowbook source of the checkout this script lives in
#
# It starts no agent and costs nothing. It refuses a folder that is not empty, a folder inside a
# git repo, and one under ~/work-tracker. `--remove` works only in a folder this script made, and
# leaves every file it does not know. Needs bash, git and Python 3.11+.

set -eu
unset CDPATH

die() { printf 'live-review-setup: %s\n' "$*" >&2; exit 1; }

remove=
if [ "${1:-}" = --remove ]; then remove=1; shift; fi
[ $# -le 1 ] || die 'usage: demo/live-review-setup.sh [--remove] [folder]'
folder=${1:-$HOME/flowbook-live}
case $folder in
  -*) die "unknown option: $folder" ;;
  /*) ;;
  *) folder=$PWD/$folder ;;
esac
parent=$(dirname "$folder")
[ -d "$parent" ] || die "the parent folder does not exist: $parent"
folder=$(cd "$parent" && pwd -P)/$(basename "$folder")
case $folder in
  *[!A-Za-z0-9_./-]*) die "use a path with only letters, digits and _ . / - : $folder" ;;
  */.|*/..) die "name the folder itself: $folder" ;;
esac
[ ! -L "$folder" ] || die "the folder is a link: $folder"

checkout=$(cd "$(dirname "$0")/.." && pwd -P)
marker=$folder/.made-by-live-review-setup
made_here() { [ -f "$marker" ] && [ "$(cat "$marker")" = "$folder" ]; }

if [ -n "$remove" ]; then
  made_here || die "this script did not make $folder; nothing removed"
  rm -rf "$folder/repo" "$folder/review" "$folder/bin"
  rm -f "$folder/worker-settings.json" "$marker"
  if rmdir "$folder" 2>/dev/null; then
    echo "removed: $folder"
  else
    echo "removed what this script made; other files are still in $folder"
  fi
  exit 0
fi

if made_here; then
  die "$folder is already set up; nothing changed. To start again, first run:
  $checkout/demo/live-review-setup.sh --remove $folder"
fi
if [ -e "$folder" ]; then
  [ -d "$folder" ] || die "not a folder: $folder"
  [ -z "$(ls -A "$folder")" ] || die "the folder is not empty: $folder"
fi
tracker=$(cd "$HOME/work-tracker" 2>/dev/null && pwd -P) || tracker=
up=$folder
while :; do
  [ ! -e "$up/.git" ] || die "the folder is inside a git repo: $up"
  if [ -n "$tracker" ] && [ "$up" -ef "$tracker" ]; then die "the folder is under $tracker"; fi
  [ "$up" != / ] || break
  up=$(dirname "$up")
done

python=$(command -v python3) || die 'python3 is not on PATH'
"$python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "$python is older than 3.11"

# Use none of the caller's git settings or Flowbook variables.
for var in $(compgen -e | grep -E '^(GIT_|FLOWBOOK_)'); do unset "$var"; done
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1

mkdir -p "$folder"
printf '%s\n' "$folder" > "$marker"      # first, so that --remove also cleans a failed run
trap 'code=$?; [ "$code" = 0 ] || echo "live-review-setup: failed; clean up with --remove $folder" >&2' EXIT

mkdir "$folder/bin"
cat > "$folder/bin/flowbook" <<EOF
#!/bin/sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH='$checkout' exec '$python' -m flowbook "\$@"
EOF
chmod +x "$folder/bin/flowbook"

"$checkout/samples/make-repo.sh" inventory-py "$folder/repo" > /dev/null
cd "$folder/repo"
patch=$checkout/samples/inventory-py/tickets/REVIEW-3.patch

# The sample keeps the change as a patch file. Here it is a branch, as in a real review.
rm tickets/REVIEW-3.patch
"$python" - <<'PY'
import re
p = "tickets/REVIEW-3.md"
s = open(p, encoding="utf-8").read()
s, a = re.subn(r"\| Change \| .* \|", "| Change | branch `discount-option`, compared with `main` |", s)
s, b = re.subn(r"\nApply it to a clean copy.*\n", "\n", s)
assert (a, b) == (1, 1), "the sample ticket changed; update this script"
open(p, "w", encoding="utf-8").write(s)
PY
"$folder/bin/flowbook" init --write > /dev/null
printf '.flowbook/records/\n.flowbook/staging/\n' >> .gitignore
git add -A
git commit -q -m 'Set up Flowbook'

git worktree add -q -b discount-option "$folder/review" main
cd "$folder/review"
git apply "$patch"
git add -A
git -c user.name='Sales Team' commit -q -m 'Add --discount to the stock report'

cd "$folder/repo"
"$folder/bin/flowbook" check
cat <<EOF

Ready: $folder
The change to review:
$(git diff --stat main discount-option)

Next, type:

  cd $folder/repo && export PATH="$folder/bin:\$PATH"
EOF
