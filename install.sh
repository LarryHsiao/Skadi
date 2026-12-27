#!/usr/bin/env bash
set -euo pipefail

# The digest maps below need associative arrays (bash 4.0) and namerefs (4.3).
# macOS still ships 3.2 as /bin/bash, so say why rather than fail cryptically.
if ((BASH_VERSINFO[0] < 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] < 3))); then
  echo "install.sh needs bash 4.3 or newer (found $BASH_VERSION)" >&2
  exit 1
fi

# Use git rev-parse so the form ("C:/..." vs "/c/...") matches what the
# /install skill passes when invoking this script. Fall back to pwd outside a
# git repo (rare; install.sh always lives inside the skadi clone).
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && (git rev-parse --show-toplevel 2>/dev/null || pwd))"

MODE="claude"
CLAUDE_DIR="$HOME/.claude"
CODEX_DIR="$HOME/.codex"
PAIR_CLAUDE=""
PAIR_CODEX=""

case "${1:-}" in
  --claude)
    MODE="claude"
    CLAUDE_DIR="${2:-$HOME/.claude}"
    [ "$#" -le 2 ] || { echo "usage: $0 --claude [root]" >&2; exit 2; }
    ;;
  --codex)
    MODE="codex"
    CODEX_DIR="${2:-$HOME/.codex}"
    [ "$#" -le 2 ] || { echo "usage: $0 --codex [root]" >&2; exit 2; }
    ;;
  --pair)
    MODE="pair"
    PAIR_CLAUDE="${2:-}"
    PAIR_CODEX="${3:-}"
    [ -n "$PAIR_CLAUDE" ] && [ -n "$PAIR_CODEX" ] && [ "$#" -eq 3 ] \
      || { echo "usage: $0 --pair <claude-root> <codex-root>" >&2; exit 2; }
    ;;
  --all)
    MODE="all"
    [ "$#" -eq 1 ] || { echo "usage: $0 --all" >&2; exit 2; }
    ;;
  --help|-h)
    cat <<'EOF'
Usage:
  install.sh [claude-root]                  legacy Claude-only install
  install.sh --claude [claude-root]
  install.sh --codex [codex-root]
  install.sh --pair <claude-root> <codex-root>
  install.sh --all                          install every registered pair
EOF
    exit 0
    ;;
  "") ;;
  --*) echo "unknown option: $1" >&2; exit 2 ;;
  *) CLAUDE_DIR="$1" ;;
esac

# Content digests, keyed by absolute path, for the source tree and the live one.
# Filled once per run by hash_tree; read by install_file.
declare -A SRC_MD5 DST_MD5

# Hash every file under the given paths (directories or single files) into the
# named map. One md5sum for the whole tree replaces the per-file `diff` this
# script used to fork: on Windows a process spawn costs 40-170ms, and at ~260
# files that dominated the run. md5sum prints "<32-char digest> *<path>", so the
# digest and the path sit at fixed offsets.
hash_tree() {
  local -n map="$1"
  shift
  local line
  while IFS= read -r line; do
    # `map` is a nameref (local -n), so this writes into the caller's array — a
    # genuine use. shellcheck cannot follow namerefs and reads the name as unused.
    # shellcheck disable=SC2034
    map["${line:34}"]="${line:0:32}"
  done < <(find "$@" -name '.*' -prune -o -type f -print0 | xargs -0 -r md5sum)
}

# The repo writes paths to installed files as ~/.claude/… . Any other root gets
# them rewritten to itself, so its sessions run its own hooks and skills. Only
# the installed artifacts are named here: data folders under ~/.claude are
# shared by every root and keep their path.
INSTALLED_PATHS='(~|\$HOME|\$\{HOME\})/\.claude/(hooks|skills|docs|output-styles|statusline\.sh|settings\.json|CLAUDE\.md)'
# The sed program for this root; empty for ~/.claude, which needs none.
PATH_REWRITE=""
# Where install_file reads from: the repo, or a rewritten copy of it.
SOURCE="$REPO"
STAGE=""

plan_path_rewrite() { # claude-root
  local root home name prefix
  # -ef compares the folders themselves, so a linked ~/.claude still matches.
  if [ "$1" -ef "$HOME/.claude" ]; then
    return 0
  fi
  root="$(cd "$1" && pwd -P)"
  home="$(cd "$HOME" && pwd -P)"
  if [ "${root#"$home"/}" != "$root" ]; then
    name="${root#"$home"/}"
    prefix="\\1/$name"
  else
    # Outside home there is no ~ form; Windows programs need the C:/ spelling.
    command -v cygpath >/dev/null 2>&1 && root="$(cygpath -m "$root")"
    name="$root"
    prefix="$root"
  fi
  # The name lands unquoted in hook commands and inside a sed program.
  case "$name" in
    *[!A-Za-z0-9._/:~-]*)
      echo "cannot rewrite paths for $1: its name holds a space or a symbol" >&2
      exit 2
      ;;
  esac
  PATH_REWRITE="s#$INSTALLED_PATHS#$prefix/\\2#g"
}

# Copy the installable tree aside and rewrite it there, leaving the repo as is.
stage_source() {
  local part
  STAGE="$(mktemp -d)"
  trap 'rm -rf "$STAGE"' EXIT
  for part in hooks skills docs output-styles CLAUDE.md statusline.sh; do
    if [ -e "$REPO/$part" ]; then
      cp -a "$REPO/$part" "$STAGE/$part"
    fi
  done
  # --null and -i with a suffix are the spellings GNU and BSD tools share.
  # grep answers 1 for "no match"; anything above that is a real failure.
  { grep -rIlE --null "$INSTALLED_PATHS" "$STAGE" || [ "$?" -eq 1 ]; } \
    | xargs -0 -r sed -i.skadibak -E "$PATH_REWRITE"
  find "$STAGE" -name '*.skadibak' -delete
  SOURCE="$STAGE"
}

install_file() {
  local src="$1"
  local dst="$2"

  # Remove stale symlink if present
  [ -L "$dst" ] && rm "$dst"

  # Distinct fallbacks on the two lookups, so a path absent from either map
  # never reads as a match.
  if [ -e "$dst" ] && [ "${SRC_MD5[$src]-src}" = "${DST_MD5[$dst]-dst}" ]; then
    # Content matches; ensure the executable bit matches too.
    # cp without -p drops mode, so older installs of hook scripts ended up
    # non-executable in dst even when source was +x.
    if [ -x "$src" ] && [ ! -x "$dst" ]; then
      chmod +x "$dst"
      echo "chmod +x:       $dst"
    elif [ ! -x "$src" ] && [ -x "$dst" ]; then
      chmod -x "$dst"
      echo "chmod -x:       $dst"
    else
      echo "up to date:     $dst"
    fi
    return
  fi

  cp -p "$src" "$dst"
  echo "installed:      $dst"
}

# Render settings.json with {{SKADI_ROOT}} substituted to this machine's repo root.
# Source-of-truth uses the placeholder so the file stays portable across machines;
# the rendered live copy carries the per-machine absolute path that the harness needs.
install_settings() {
  local src="$1"
  local dst="$2"
  local profile
  profile="$(profile_for_root "$CLAUDE_DIR")"

  [ -L "$dst" ] && rm "$dst"

  local rendered
  rendered=$(sed -e "s|{{SKADI_ROOT}}|$REPO|g" \
                 -e "s|{{SKADI_PROFILE}}|$profile|g" "$src")

  # Settings that belong to one profile on this machine are merged over the
  # rendered text. An overlay that cannot be read stops the install here, before
  # the live file is touched: dropping its settings quietly would be worse.
  local overlay="$HOME/.skadi/profiles/$profile/settings.overlay.json"
  if [ -f "$overlay" ]; then
    rendered=$(printf '%s' "$rendered" | python3 "$REPO/hooks/settings-overlay.py" "$overlay")
    echo "overlay:        $overlay"
  fi

  # After the merge, so a path written in an overlay follows the root too.
  if [ -n "$PATH_REWRITE" ]; then
    rendered=$(printf '%s' "$rendered" | sed -E "$PATH_REWRITE")
  fi

  if [ -e "$dst" ] && [ "$(cat "$dst")" = "$rendered" ]; then
    echo "up to date:     $dst"
    return
  fi

  printf '%s' "$rendered" > "$dst"
  echo "installed:      $dst"
}

# Recreate a source tree's directory skeleton under dst in a single mkdir,
# rather than one call per copied file.
mirror_dirs() {
  local src="$1"
  local dst="$2"
  local dirs=("$dst")
  local dir
  while IFS= read -r -d '' dir; do
    dirs+=("$dst/${dir#$src/}")
  done < <(find "$src" -mindepth 1 -name '.*' -prune -o -type d -print0)
  mkdir -p "${dirs[@]}"
}

# Remove files in dst that have no counterpart in src, then sweep empty dirs.
# Hidden files and directories under dst are left alone — those belong to the
# user, not to skadi. An optional third argument names a top-level child of
# dst to skip entirely (e.g. "synced", which Claude Code's own plugin-sync
# mechanism populates under skills/ — skadi does not own it).
prune_tree() {
  local src="$1"
  local dst="$2"
  local exclude="${3:-}"
  [ -d "$dst" ] || return 0

  while IFS= read -r -d '' path; do
    local rel="${path#$dst/}"
    if [ -n "$exclude" ] && [ "$rel" = "$exclude" -o "${rel#$exclude/}" != "$rel" ]; then
      continue
    fi
    if [ ! -e "$src/$rel" ]; then
      rm -f "$path"
      echo "pruned:         $path"
    fi
  done < <(find "$dst" -name '.*' -prune -o -type f -print0)

  find "$dst" -depth -mindepth 1 -type d -empty -not -name '.*' -not -name "$exclude" -delete 2>/dev/null || true
}

profile_for_root() {
  if [ -n "${SKADI_PROFILE_OVERRIDE:-}" ]; then
    printf '%s\n' "$SKADI_PROFILE_OVERRIDE"
    return
  fi
  case "${1##*/}" in
    .claude-personal|.codex-personal) echo personal ;;
    .claude-work|.codex-work) echo work ;;
    .claude|.codex) echo default ;;
    *)
      local profile="${1##*/}"
      profile="${profile#.claude-}"
      profile="${profile#.codex-}"
      printf '%s\n' "${profile:-default}"
      ;;
  esac
}

record_pair() {
  local claude_root="$1" codex_root="$2" profile registry tmp
  profile="$(profile_for_root "$claude_root")"
  registry="$HOME/.skadi/install/roots.tsv"
  mkdir -p "$(dirname "$registry")"
  tmp="${registry}.tmp.$$"
  if [ -f "$registry" ]; then
    awk -F '\t' -v p="$profile" '$1 != p' "$registry" > "$tmp"
  else
    : > "$tmp"
  fi
  printf '%s\t%s\t%s\n' "$profile" "$claude_root" "$codex_root" >> "$tmp"
  mv "$tmp" "$registry"
  echo "registered:     $profile -> $claude_root | $codex_root"
}

install_codex() {
  local root="$1" profile
  profile="$(profile_for_root "$root")"
  command -v python3 >/dev/null 2>&1 \
    || { echo "Codex installation needs python3" >&2; exit 1; }
  python3 "$REPO/hooks/install-codex.py" "$REPO" "$root" "$profile"
  if [ -f "$REPO/previews/henneth/skadi-theme.css" ]; then
    mkdir -p "$HOME/.skadi/henneth"
    cp -p "$REPO/previews/henneth/skadi-theme.css" "$HOME/.skadi/henneth/skadi-theme.css"
  fi
  echo ""
  echo "Done: Codex $profile profile at $root"
}

# A Codex root of "-" marks a Claude-only profile: its Claude root installs and
# nothing is installed for Codex.
NO_CODEX="-"
install_codex_pair() { # profile codex-root
  [ "$2" = "$NO_CODEX" ] || SKADI_PROFILE_OVERRIDE="$1" "$REPO/install.sh" --codex "$2"
}

# Printed at the close of an `--all` run while a single pair stands — the one
# moment the user has no second profile yet and may not know one is on offer.
# It falls silent as soon as a second row is registered, so a machine that
# already keeps separate homes is not lectured on every install.
#
# The standing pair is named from the registry rather than assumed to be the
# default one: `--pair` on a fresh machine can register a single custom home,
# and a hint that announced ~/.claude there would be telling the user something
# untrue about their own install. Only that first line varies, so the rest is a
# quoted heredoc — $HOME must reach the terminal literally, the lines being
# meant for a shell rc rather than read as this run's own paths.
print_profile_hint() {
  local profile="$1" claude_root="$2" codex_root="$3"
  echo ""
  echo "One profile is registered: $profile — $claude_root | $codex_root"
  cat <<'HINT'
To keep a second, isolated profile (a work one, say):

  ./install.sh --pair ~/.claude-work ~/.codex-work

Launch it by naming its home:

  CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude
  CODEX_HOME="$HOME/.codex-work" codex

Or bind each to a word — add to ~/.zshrc or ~/.bashrc:

  alias claude-work='CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude'
  alias codex-work='CODEX_HOME="$HOME/.codex-work" codex'

Registered profiles live in ~/.skadi/install/roots.tsv; --all installs every row.
HINT
}

# The machine's skadi root, recorded once where an installed hook can read it.
# hooks/board.sh needs it to serve the handbook and the preview theme: both live
# in the repo, never in a config root, and a hook copied into ~/.claude has no
# way back to the repo otherwise. Written for every mode, since hooks land in
# Claude and Codex homes alike.
record_skadi_root() {
  local record="$HOME/.skadi/install/skadi-root"
  mkdir -p "$(dirname "$record")"
  if [ ! -f "$record" ] || [ "$(cat "$record")" != "$REPO" ]; then
    printf '%s\n' "$REPO" > "$record"
    echo "recorded root:  $REPO"
  fi
}
record_skadi_root

case "$MODE" in
  codex)
    install_codex "$CODEX_DIR"
    exit 0
    ;;
  pair)
    pair_profile="$(profile_for_root "$PAIR_CLAUDE")"
    SKADI_PROFILE_OVERRIDE="$pair_profile" "$REPO/install.sh" --claude "$PAIR_CLAUDE"
    install_codex_pair "$pair_profile" "$PAIR_CODEX"
    record_pair "$PAIR_CLAUDE" "$PAIR_CODEX"
    exit 0
    ;;
  all)
    registry="$HOME/.skadi/install/roots.tsv"
    # A fresh machine is registered with one pair, not three. A second profile
    # is a choice the user makes with --pair, never a default they never asked
    # for: two of the three homes would stand empty, and the mere existence of
    # a ~/.claude-* sibling makes the next run remove ~/.claude/CLAUDE.md — a live
    # root quietly stripped of its rules. print_profile_hint below names
    # how to add one, so the capability stays discoverable without being taken.
    if [ ! -s "$registry" ]; then
      mkdir -p "$(dirname "$registry")"
      printf 'default\t%s/.claude\t%s/.codex\n' "$HOME" "$HOME" > "$registry"
    fi
    if awk -F '\t' 'NF != 3 || $1 == "" || $2 == "" || $3 == "" {bad=1} END {exit !bad}' "$registry"; then
      echo "malformed install registry: $registry (expected profile<TAB>claude-root<TAB>codex-root)" >&2
      exit 2
    fi
    while IFS=$'\t' read -r _profile claude_root codex_root; do
      SKADI_PROFILE_OVERRIDE="$_profile" "$REPO/install.sh" --claude "$claude_root"
      install_codex_pair "$_profile" "$codex_root"
    done < "$registry"
    # Every row is three fields by the check above, so a line is a pair.
    if [ "$(wc -l < "$registry" | tr -d ' ')" -le 1 ]; then
      # The registry always ends in a newline, so this read reaches the row
      # rather than EOF; `|| true` keeps a hand-truncated file from taking the
      # whole install down over a closing note.
      IFS=$'\t' read -r _profile claude_root codex_root < "$registry" || true
      print_profile_hint "$_profile" "$claude_root" "$codex_root"
    fi
    exit 0
    ;;
esac

# A first-time profile may not have been launched by Claude Code yet.
mkdir -p "$CLAUDE_DIR"

plan_path_rewrite "$CLAUDE_DIR"
if [ -n "$PATH_REWRITE" ]; then
  stage_source
fi

# Digest both trees up front — every install_file below reads these maps.
# settings.json is absent: install_settings compares the rendered text instead.
hash_tree SRC_MD5 \
  "$SOURCE/hooks" "$SOURCE/skills" "$SOURCE/docs" "$SOURCE/output-styles" \
  "$SOURCE/CLAUDE.md" "$SOURCE/statusline.sh" \
  "$REPO/previews/henneth/skadi-theme.css"

live=()
for path in hooks skills docs output-styles CLAUDE.md statusline.sh; do
  if [ -e "$CLAUDE_DIR/$path" ]; then
    live+=("$CLAUDE_DIR/$path")
  fi
done
if [ -e "$HOME/.skadi/henneth/skadi-theme.css" ]; then
  live+=("$HOME/.skadi/henneth/skadi-theme.css")
fi
if [ ${#live[@]} -gt 0 ]; then
  hash_tree DST_MD5 "${live[@]}"
fi

# Global CLAUDE.md — the full file, save for one case. Where a profile root
# stands beside ~/.claude, Claude Code (with CLAUDE_CONFIG_DIR set) no longer
# loads ~/.claude/CLAUDE.md, and warns that it is being ignored; so the default
# root carries none. What an earlier install left there is removed: the old
# one-line stub, or a full copy, known by matching a past version of this
# repo's CLAUDE.md. Any other content is the user's own and stays. Where no profile root
# stands, ~/.claude *is* the active root and must carry the rules — keying on
# the path alone (as this once did) left them nowhere. compgen's trailing slash
# matches directories only, so ~/.claude.json cannot pass for one.
legacy_stub='# Active config lives in the profile root (e.g. ~/.claude-personal or ~/.claude-work).'
skadi_wrote() { # path
  local blob
  [ "$(cat "$1")" = "$legacy_stub" ] && return 0
  blob="$(git hash-object "$1")" || return 1
  # Not grep -q: it would end git log early, and pipefail reads that as a miss.
  git -C "$REPO" log --format= --raw --no-abbrev -- CLAUDE.md 2>/dev/null \
    | grep -F "$blob" >/dev/null
}
if [ "$CLAUDE_DIR" = "$HOME/.claude" ] && compgen -G "$HOME/.claude-*/" >/dev/null; then
  if [ -f "$CLAUDE_DIR/CLAUDE.md" ] && skadi_wrote "$CLAUDE_DIR/CLAUDE.md"; then
    rm "$CLAUDE_DIR/CLAUDE.md"
    echo "removed:        $CLAUDE_DIR/CLAUDE.md (a profile root carries the rules)"
  fi
else
  install_file "$SOURCE/CLAUDE.md" "$CLAUDE_DIR/CLAUDE.md"
  # A session inside this clone loads the repo's CLAUDE.md and the installed copy
  # of it, the same rules twice. Name each full copy in the clone's git-ignored
  # local settings, so only the repo's loads here; other repos are unaffected.
  # SKADI_LOCAL_SETTINGS lets the tests aim this away from the real file.
  python3 "$REPO/hooks/claude-md-excludes.py" \
    "${SKADI_LOCAL_SETTINGS:-$REPO/.claude/settings.local.json}" "$CLAUDE_DIR/CLAUDE.md" \
    || echo "warning: $CLAUDE_DIR/CLAUDE.md not excluded from this clone; the install continues" >&2
fi

# Global settings (with {{SKADI_ROOT}} substitution)
install_settings "$REPO/settings.json" "$CLAUDE_DIR/settings.json"

# Status line script
install_file "$SOURCE/statusline.sh" "$CLAUDE_DIR/statusline.sh"

# Hooks
mkdir -p "$CLAUDE_DIR/hooks"
for hook in "$SOURCE/hooks/"*; do
  [ -f "$hook" ] || continue
  hook_name="${hook##*/}"
  [[ "$hook_name" == ".gitkeep" ]] && continue
  install_file "$hook" "$CLAUDE_DIR/hooks/$hook_name"
done
prune_tree "$SOURCE/hooks" "$CLAUDE_DIR/hooks"

# Skills
mirror_dirs "$SOURCE/skills" "$CLAUDE_DIR/skills"
for skill in "$SOURCE/skills/"*; do
  skill_name="${skill##*/}"
  [[ "$skill_name" == ".gitkeep" ]] && continue
  if [ -d "$skill" ]; then
    # Mirror every file under the skill directory, preserving structure.
    while IFS= read -r -d '' src; do
      rel="${src#$skill/}"
      dst="$CLAUDE_DIR/skills/$skill_name/$rel"
      install_file "$src" "$dst"
    done < <(find "$skill" -name '.*' -prune -o -type f -print0)
  elif [ -f "$skill" ]; then
    skill_name="${skill_name%.*}"
    mkdir -p "$CLAUDE_DIR/skills/$skill_name"
    install_file "$skill" "$CLAUDE_DIR/skills/$skill_name/SKILL.md"
  fi
done
prune_tree "$SOURCE/skills" "$CLAUDE_DIR/skills" "synced"

# Docs
if [ -d "$SOURCE/docs" ]; then
  mirror_dirs "$SOURCE/docs" "$CLAUDE_DIR/docs"
  while IFS= read -r -d '' src; do
    rel="${src#$SOURCE/docs/}"
    dst="$CLAUDE_DIR/docs/$rel"
    install_file "$src" "$dst"
  done < <(find "$SOURCE/docs" -name '.*' -prune -o -type f -print0)
  prune_tree "$SOURCE/docs" "$CLAUDE_DIR/docs"
fi

# Output styles
if [ -d "$SOURCE/output-styles" ]; then
  mirror_dirs "$SOURCE/output-styles" "$CLAUDE_DIR/output-styles"
  while IFS= read -r -d '' src; do
    rel="${src#$SOURCE/output-styles/}"
    dst="$CLAUDE_DIR/output-styles/$rel"
    install_file "$src" "$dst"
  done < <(find "$SOURCE/output-styles" -name '.*' -prune -o -type f -print0)
  prune_tree "$SOURCE/output-styles" "$CLAUDE_DIR/output-styles"
fi

# Preview theme — a single shared stylesheet for Henneth previews to link.
# Henneth's folder is fixed at ~/.skadi/henneth regardless of which profile root
# is being installed, so this copy targets that one shared path, not $CLAUDE_DIR.
# Copy the one file only; never prune the folder — it holds the user's rendered
# artifacts, which are runtime, not ours to delete.
if [ -f "$REPO/previews/henneth/skadi-theme.css" ]; then
  mkdir -p "$HOME/.skadi/henneth"
  install_file "$REPO/previews/henneth/skadi-theme.css" "$HOME/.skadi/henneth/skadi-theme.css"
fi

# The profile's external subagent runner is a choice, not a detection: a
# machine may hold codex and still want it only in the work profile. So the
# install never seeds it — it names the profile whose pointer is unset and the
# one command that writes it, and leaves the writing to the user, or to the
# first session there that wants a subagent (CLAUDE.md, *Delegation Discipline*).
hint_subagent_runner() {
  local profile
  profile="$(profile_for_root "$CLAUDE_DIR")"
  [ -f "$HOME/.skadi/profiles/$profile/subagent-runner.md" ] && return
  echo "subagent runner unset for $profile — SKADI_PROFILE=$profile hooks/subagent-runner.sh init  (or: init --none)"
}
hint_subagent_runner

# The work root is declared by the user, never guessed from a ~/work that
# happens to stand (hooks/work-root.sh).
hint_work_root() {
  [ "$(bash "$REPO/hooks/work-root.sh" show)" = "unset" ] || return 0
  echo "work root undeclared — hooks/work-root.sh set <path to the folder your work projects live in>"
}
hint_work_root

echo ""
echo "Done."
