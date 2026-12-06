#!/usr/bin/env bash
# nijasc-tpm updater: brings an existing installation up to date in one go.
#
#   curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/update.sh | sudo bash
#
# (without sudo when nijasc-tpm is installed in your home folder)
#
# What it does:
#   1. installs the newest release of nijasc-tpm over the one that is there
#      (the same installer as a fresh install, download checked against SHA-256)
#   2. downloads the newest TPM
#   3. brings the systemd service files up to date and restarts the scheduler,
#      which starts the bot again with the new TPM
#
# What it never touches: the bot folder. config.json5, nijasc-tpm.json, the saved
# Microsoft login, the Coflnet session, statistics, logs, the dashboard password and
# the tunnel credentials all stay exactly as they are.
#
# It also works as a repair: the program is installed again even when it already
# is the newest version.
#
# Options (after `bash -s --` when piping):
#   --no-tpm       leave TPM as it is, update only nijasc-tpm
#   --ref NAME     branch or tag of nijasc-tpm to install instead of the newest release, e.g. main
#   -h, --help     show this text

set -euo pipefail

# Where this script lies, when it is a file. Asked here and not inside a function: piped into
# bash (curl ... | bash) the script has no path, and this is empty; inside a function bash
# then answers with its own name, "bash", and a file of that name in the folder somebody
# happens to stand in is not this script.
SELF="${BASH_SOURCE[0]:-}"

main() {
  REPO="${NIJASC_TPM_REPO:-nijasc/TPM-Scheduler}"
  APP_NAME="nijasc-tpm"
  REF=""
  WITH_TPM=1

  while [ "$#" -gt 0 ]; do
    case "$1" in
      --no-tpm) WITH_TPM=0 ;;
      --ref) shift; REF="${1:-}" ;;
      --ref=*) REF="${1#--ref=}" ;;
      -h|--help) usage; exit 0 ;;
      *) setup_colours; die "Unknown option '$1'. Try --help." ;;
    esac
    shift
  done

  setup_colours
  case "$REF" in *[!A-Za-z0-9._/-]*|*..*) die "Invalid --ref '$REF'." ;; esac
  case "$REPO" in ''|*[!A-Za-z0-9._/-]*|*..*) die "Invalid repository '$REPO'." ;; esac
  [ "$(uname -s)" = "Linux" ] || die "nijasc-tpm runs on Linux only (this is $(uname -s))."

  if [ "$(id -u)" -eq 0 ]; then
    BIN_DIR="${NIJASC_TPM_BIN_DIR:-/usr/local/bin}"
    OTHER="a normal user (without sudo)"
  else
    BIN_DIR="${NIJASC_TPM_BIN_DIR:-$HOME/.local/bin}"
    OTHER="root (with sudo)"
  fi
  LAUNCHER="$BIN_DIR/$APP_NAME"

  say ""
  say "${BOLD}nijasc-tpm update${RESET}"

  if [ ! -x "$LAUNCHER" ]; then
    hint=""
    # Installed the other way round? Say so instead of installing a second copy.
    if [ "$(id -u)" -ne 0 ] && [ -x "/usr/local/bin/$APP_NAME" ]; then
      hint="
It is installed system-wide. Run this again with sudo."
    fi
    die "nijasc-tpm is not installed for $(id -un) (nothing at $LAUNCHER).$hint
This script updates an existing installation; it was probably installed as $OTHER.
For a new installation use:
  curl -fsSL https://raw.githubusercontent.com/$REPO/main/install.sh | bash"
  fi

  before="$(version_of)"
  info "Installed now: ${before:-unknown}"

  # 1. the program -------------------------------------------------------------
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/nijasc-tpm-update.XXXXXX")"
  trap 'rm -rf "$WORK"' EXIT
  installer=""
  get_installer
  [ -s "$installer" ] && head -n 1 "$installer" | grep -q '^#!' \
    || die "What was downloaded is not the installer. Try again in a moment."

  install_args=(--upgrade)
  [ -n "$REF" ] && install_args+=(--ref "$REF")
  # The scheduler is restarted further down, once the new TPM is there as well:
  # one short interruption instead of two.
  NIJASC_TPM_NO_RESTART=1 bash "$installer" "${install_args[@]}" </dev/null \
    || die "The new version could not be installed. The version that was there keeps running."

  after="$(version_of)"

  # 2. TPM ----------------------------------------------------------------------
  tpm_note="left as it is (--no-tpm)"
  if [ "$WITH_TPM" -eq 1 ]; then
    say ""
    say "${BOLD}TPM${RESET}"
    if output="$("$LAUNCHER" --no-color update </dev/null 2>&1)"; then
      # (the hint to restart by hand is left out: that happens right below)
      printf '%s\n' "$output" | grep -v 'Apply it with' | sed 's/^/  /' || true
      tpm_note="$(printf '%s\n' "$output" | grep -E 'Downloaded TPM|is the newest version' | tail -n 1 | sed 's/^[^A-Za-z]*//')"
      [ -n "$tpm_note" ] || tpm_note="checked"
    else
      # No TPM update is no reason to stop: the program itself is up to date now.
      printf '%s\n' "$output" | sed 's/^/  /' >&2
      warn "TPM was not updated (see above). nijasc-tpm itself is."
      tpm_note="not updated"
    fi
  fi

  # 3. restart ------------------------------------------------------------------
  say ""
  say "${BOLD}Restart${RESET}"
  "$LAUNCHER" post-update </dev/null \
    || warn "Could not restart the scheduler. Run: $APP_NAME restart --service"

  say ""
  ok "nijasc-tpm: ${before:-unknown} -> ${after:-unknown}"
  ok "TPM: $tpm_note"
  ok "Your settings, accounts, login and statistics were not touched"
  say ""
  say "See how it is doing:  ${BOLD}$APP_NAME status${RESET}"
}

usage() {
  sed -n '2,26p' "${SELF:-/dev/null}" 2>/dev/null | sed 's/^# \{0,1\}//' || true
}

setup_colours() {
  if [ -t 1 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-dumb}" != "dumb" ]; then
    BOLD=$'\033[1m'; RED=$'\033[31m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; CYAN=$'\033[36m'; RESET=$'\033[0m'
  else
    BOLD=""; RED=""; GREEN=""; YELLOW=""; CYAN=""; RESET=""
  fi
}

say() { printf '%s\n' "$*"; }
info() { printf '  %s•%s %s\n' "$CYAN" "$RESET" "$*"; }
ok() { printf '  %s✓%s %s\n' "$GREEN" "$RESET" "$*"; }
warn() { printf '  %s!%s %s\n' "$YELLOW" "$RESET" "$*" >&2; }
die() { printf '\n%serror:%s %s\n' "$RED" "$RESET" "$*" >&2; exit 1; }

version_of() {
  "$LAUNCHER" --version 2>/dev/null | head -n 1 | sed 's/^nijasc-tpm //' || true
}

# True when the folder $1 belongs to the person running this (or to root, or to whoever called
# sudo) and not everybody may write to it. See install.sh. With "f" as $2 the same for a file
# (a link to one is not taken).
own_folder() {
  local dir="$1" kind="${2:-d}" who
  who="$(id -u)"
  [ -n "$(find "$dir" -maxdepth 0 -type "$kind" ! -perm -0002 \( -user "$who" -o -user 0 \) 2>/dev/null)" ] && return 0
  case "${SUDO_UID:-}" in
    ''|*[!0-9]*) return 1 ;;
  esac
  [ "$who" = "0" ] && [ -n "$(find "$dir" -maxdepth 0 -type "$kind" ! -perm -0002 -user "$SUDO_UID" 2>/dev/null)" ]
}

# Sets $installer: the one next to this script when it is run from a copy of the
# repository (it then installs that copy, as install.sh does), otherwise the current
# one from GitHub, which installs the newest release.
get_installer() {
  local target="$WORK/install.sh" here="" url
  if [ -n "${NIJASC_TPM_INSTALLER:-}" ]; then
    [ -f "$NIJASC_TPM_INSTALLER" ] || die "There is no installer at $NIJASC_TPM_INSTALLER."
    installer="$NIJASC_TPM_INSTALLER"
    return 0
  fi
  if [ -n "$SELF" ] && [ -f "$SELF" ]; then
    here="$(cd "$(dirname "$SELF")" && pwd)"
    # only from a folder that is this person's own: next to a script that was saved to /tmp
    # anybody can lay an "install.sh" (the same check as in install.sh), and only an
    # installer that is this person's own file
    if [ -f "$here/install.sh" ] && [ -f "$here/nijasc_tpm/__init__.py" ] && own_folder "$here" \
        && own_folder "$here/nijasc_tpm" && own_folder "$here/install.sh" f; then
      installer="$here/install.sh"
      return 0
    fi
  fi
  installer="$target"
  url="https://raw.githubusercontent.com/$REPO/main/install.sh"
  info "Getting the installer"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --proto '=https' --tlsv1.2 "$url" -o "$target" || die "Could not download the installer from $url."
  elif command -v wget >/dev/null 2>&1; then
    wget -q --https-only -O "$target" "$url" || die "Could not download the installer from $url."
  elif command -v python3 >/dev/null 2>&1; then
    python3 -I -c 'import sys, urllib.request; open(sys.argv[2], "wb").write(urllib.request.urlopen(sys.argv[1], timeout=60).read())' \
      "$url" "$target" || die "Could not download the installer from $url."
  else
    die "Neither curl nor wget was found to download the installer. Install one of them, or run:
  $APP_NAME self-update"
  fi
}

# Everything is inside main so that a download cut short cannot run half a script.
main "$@"
