#!/bin/bash
# Make one sample into its own fresh git repo, without the answer keys.
#
#   samples/make-repo.sh <name> [dest]
#
# <name>  a project folder next to this script, for example inventory-py
# [dest]  a new or empty folder; its parent must exist. Default: a new folder under the system
#         temp folder. Never inside this checkout or any other git repo.
#
# Prints the path of the new repo and nothing else. Exit code 0 when the repo is ready; otherwise
# an error on standard error, and nothing is left behind. Needs bash and git. No network.

set -eu
unset CDPATH

die() { printf 'make-repo: %s\n' "$*" >&2; exit 1; }

[ $# -eq 1 ] || [ $# -eq 2 ] || die 'usage: samples/make-repo.sh <name> [dest]'
name=$1
samples=$(cd "$(dirname "$0")" && pwd -P)
checkout=$(dirname "$samples")

# A sample is a folder with tickets. Only an exact name matches, so "keys" and paths do not.
known=
found=
for folder in "$samples"/*/; do
  [ -d "${folder}tickets" ] || continue
  sample=$(basename "$folder")
  known="$known $sample"
  [ "$sample" != "$name" ] || found=1
done
[ -n "$found" ] || die "unknown sample '$name'; the samples are:$known"

# Where the repo goes: $parent exists; $dest is a new or empty folder in it.
if [ $# -eq 2 ]; then
  dest=$2
  [ -n "$dest" ] || die 'the destination is empty text'
  case $dest in /*) ;; *) dest=$PWD/$dest ;; esac
  if [ -d "$dest" ]; then
    dest=$(cd "$dest" && pwd -P) || die "cannot open the destination: $2"
    [ -z "$(ls -A "$dest")" ] || die "the destination is not empty: $dest"
    parent=$dest
  elif [ -e "$dest" ] || [ -L "$dest" ]; then
    die "the destination is not a folder: $dest"
  else
    parent=$(dirname "$dest")
    [ -d "$parent" ] || die "the parent folder does not exist: $parent"
    parent=$(cd "$parent" && pwd -P)
    dest=${parent%/}/$(basename "$dest")
  fi
else
  dest=
  parent=${TMPDIR:-/tmp}
  [ -d "$parent" ] || die "the temp folder does not exist: $parent"
  parent=$(cd "$parent" && pwd -P)
fi

folder=$parent
while :; do
  if [ "$folder" -ef "$checkout" ] || [ -e "$folder/.git" ]; then
    die "the destination is inside a git repo or the Flowbook checkout: $folder"
  fi
  [ "$folder" != / ] || break
  folder=$(dirname "$folder")
done

# Use none of the caller's git settings: GIT_DIR and others could point at another repo, and
# global hooks, signing or ignore rules could change the commit.
for var in $(compgen -e | grep '^GIT_'); do unset "$var"; done
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null

created=
if [ -z "$dest" ]; then
  dest=$(mktemp -d "${parent%/}/flowbook-sample-$name.XXXXXX")
  created=1
elif [ ! -d "$dest" ]; then
  mkdir "$dest"
  created=1
fi

# The folder was new or empty, so on failure everything in it is ours to remove.
undo() {
  find "$dest" -mindepth 1 -delete
  [ -z "$created" ] || rmdir "$dest"
}
trap undo EXIT

cp -RP "$samples/$name/." "$dest"
cd "$dest"
git init -q --template= -b main .
git config user.name 'Sample Author'
git config user.email 'sample@example.invalid'
# Drop build leftovers: what the sample itself ignores, and Finder's folder files.
git clean -fdXq
find . -name .DS_Store -delete
git add -A
git commit -q -m 'Initial commit'

trap - EXIT
printf '%s\n' "$dest"
