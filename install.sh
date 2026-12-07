#!/usr/bin/env bash
# nijasc-tpm installer.
#
#   curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/install.sh | bash
#
# Run it as root (or with sudo) for a system-wide install: the bot then runs as
# its own unprivileged user in a sandboxed systemd service. Run it as a normal
# user and everything stays in your home folder.
#
# It needs nothing but bash: a suitable Python is found or installed, the
# program is downloaded and unpacked with Python itself (no git, tar or unzip),
# and then `nijasc-tpm setup` guides you through the rest.
#
# What is installed is the newest published release, checked against the
# SHA-256 that GitHub reports for it.
#
# Options (after `bash -s --` when piping):
#   --no-setup     install only, do not start the guided setup
#   --upgrade      update an existing install and restart it (used by self-update)
#   --ref NAME     branch or tag to install instead of the newest release, e.g. main
#   --join CODE    make this server a node of another one (the code comes from the main's
#                  dashboard: Overview > Nodes > Add a node). Asks nothing.
#   anything else  is passed on to `nijasc-tpm setup` (e.g. --web, --yes --ign Name)

set -euo pipefail

# Where this script lies, when it is a file. Asked here and not inside a function: piped into
# bash (curl ... | bash) the script has no path, and this is empty; inside a function bash
# then answers with its own name, "bash", and a file of that name in the folder somebody
# happens to stand in is not this script.
SELF="${BASH_SOURCE[0]:-}"

main() {
  REPO="${NIJASC_TPM_REPO:-nijasc/TPM-Scheduler}"
  REF="${NIJASC_TPM_REF:-latest}"
  APP_NAME="nijasc-tpm"
  RUN_SETUP=1
  UPGRADE=0
  SETUP_ARGS=()

  while [ "$#" -gt 0 ]; do
    case "$1" in
      --no-setup) RUN_SETUP=0 ;;
      --upgrade) UPGRADE=1; RUN_SETUP=0 ;;
      --ref) shift; REF="${1:-}" ;;
      --ref=*) REF="${1#--ref=}" ;;
      -h|--help) usage; exit 0 ;;
      *) SETUP_ARGS+=("$1") ;;
    esac
    shift
  done

  setup_colours
  case "$REF" in ''|*[!A-Za-z0-9._/-]*|*..*) die "Invalid --ref '$REF'." ;; esac
  case "$REPO" in ''|*[!A-Za-z0-9._/-]*|*..*) die "Invalid repository '$REPO'." ;; esac

  [ "$(uname -s)" = "Linux" ] || die "nijasc-tpm runs on Linux only (this is $(uname -s))."

  if [ "$(id -u)" -eq 0 ]; then
    IS_ROOT=1
    PREFIX="${NIJASC_TPM_PREFIX:-/opt/$APP_NAME}"
    BIN_DIR="${NIJASC_TPM_BIN_DIR:-/usr/local/bin}"
  else
    IS_ROOT=0
    PREFIX="${NIJASC_TPM_PREFIX:-${XDG_DATA_HOME:-$HOME/.local/share}/$APP_NAME}"
    BIN_DIR="${NIJASC_TPM_BIN_DIR:-$HOME/.local/bin}"
  fi
  case "$PREFIX$BIN_DIR" in *[!A-Za-z0-9._/@+-]*) die "The install path contains unusual characters: $PREFIX" ;; esac

  say ""
  say "${BOLD}nijasc-tpm installer${RESET}"
  if [ "$IS_ROOT" -eq 1 ]; then
    info "Installing system-wide into $PREFIX"
  else
    info "Installing for $(id -un) into $PREFIX (run with sudo for a system-wide install)"
  fi

  ensure_python
  case "$PYTHON" in /*) ;; *) die "Unexpected Python path: $PYTHON" ;; esac
  case "$PYTHON" in *[!A-Za-z0-9._/@+-]*) die "The Python path contains unusual characters: $PYTHON" ;; esac
  ensure_runtime_libraries
  install_program
  write_launcher

  ok "Installed $("$BIN_DIR/$APP_NAME" --version 2>/dev/null || echo "$APP_NAME")"
  path_hint

  if [ "$UPGRADE" -eq 1 ]; then
    if [ -z "${NIJASC_TPM_NO_RESTART:-}" ]; then
      # The new version brings the service files up to date and restarts the
      # scheduler if it is running.
      "$BIN_DIR/$APP_NAME" post-update </dev/null \
        || warn "Could not restart the scheduler. Run: $APP_NAME restart --service"
    fi
    ok "Update finished"
    return 0
  fi

  if [ "$RUN_SETUP" -eq 0 ]; then
    say ""
    say "Next step:  ${BOLD}$APP_NAME setup${RESET}"
    return 0
  fi

  # The guided setup asks questions. When this script is piped into bash, stdin
  # is the script itself, so talk to the terminal directly.
  if [ -t 0 ]; then
    exec "$BIN_DIR/$APP_NAME" setup ${SETUP_ARGS[@]+"${SETUP_ARGS[@]}"}
  elif wants_no_questions || ! { : </dev/tty; } 2>/dev/null; then
    if wants_no_questions; then
      exec "$BIN_DIR/$APP_NAME" setup ${SETUP_ARGS[@]+"${SETUP_ARGS[@]}"} </dev/null
    fi
    say ""
    say "There is no terminal to ask questions on. Finish with:  ${BOLD}$APP_NAME setup${RESET}"
    return 0
  else
    exec "$BIN_DIR/$APP_NAME" setup ${SETUP_ARGS[@]+"${SETUP_ARGS[@]}"} </dev/tty
  fi
}

usage() {
  sed -n '2,23p' "${SELF:-/dev/null}" 2>/dev/null | sed 's/^# \{0,1\}//' || true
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

wants_no_questions() {
  local arg
  for arg in ${SETUP_ARGS[@]+"${SETUP_ARGS[@]}"}; do
    case "$arg" in -y|--yes|--join|--join=*) return 0 ;; esac
  done
  return 1
}

# ---------------------------------------------------------------------------
# Python
# ---------------------------------------------------------------------------

python_ok() {
  "$1" -I -c '
import sys
if sys.version_info < (3, 9):
    sys.exit(1)
import asyncio, fcntl, hashlib, json, logging.handlers, pty, ssl, tarfile, termios, urllib.request
' >/dev/null 2>&1
}

find_python() {
  local candidate resolved
  for candidate in ${NIJASC_TPM_PYTHON:-} python3 python3.13 python3.12 python3.11 python3.10 python3.9; do
    resolved="$(command -v "$candidate" 2>/dev/null || true)"
    if [ -n "$resolved" ] && python_ok "$resolved"; then
      PYTHON="$resolved"
      return 0
    fi
  done
  return 1
}

pkg_install() {
  # pkg_install <package>...  : install with whatever package manager exists.
  if command -v dnf >/dev/null 2>&1; then
    dnf -y -q install "$@" </dev/null
  elif command -v yum >/dev/null 2>&1; then
    yum -y -q install "$@" </dev/null
  elif command -v apt-get >/dev/null 2>&1; then
    if [ -z "${APT_UPDATED:-}" ]; then
      DEBIAN_FRONTEND=noninteractive apt-get -qq update </dev/null || true
      APT_UPDATED=1
    fi
    DEBIAN_FRONTEND=noninteractive apt-get -y -qq install --no-install-recommends "$@" </dev/null
  elif command -v zypper >/dev/null 2>&1; then
    zypper --non-interactive --quiet install "$@" </dev/null
  elif command -v pacman >/dev/null 2>&1; then
    pacman -Sy --noconfirm --needed "$@" </dev/null
  elif command -v apk >/dev/null 2>&1; then
    apk add --quiet "$@" </dev/null
  else
    return 127
  fi
}

ensure_python() {
  PYTHON=""
  if find_python; then
    ok "Python: $PYTHON ($("$PYTHON" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])'))"
    return 0
  fi
  if [ "$IS_ROOT" -ne 1 ]; then
    die "Python 3.9 or newer is needed but was not found.
Install it (for example: sudo dnf install python3.11, or sudo apt install python3)
or run this installer with sudo so it can do that for you."
  fi
  info "Python 3.9 or newer was not found; installing it"
  local package
  if command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
    # RHEL/AlmaLinux/Rocky 8 ship Python 3.6 as "python3"; newer ones are separate packages.
    for package in python3 python3.12 python3.11 python39; do
      pkg_install "$package" >/dev/null 2>&1 || continue
      find_python && break
    done
  elif command -v apt-get >/dev/null 2>&1; then
    pkg_install python3 ca-certificates >/dev/null 2>&1 || true
  elif command -v pacman >/dev/null 2>&1; then
    pkg_install python >/dev/null 2>&1 || true
  else
    pkg_install python3 >/dev/null 2>&1 || true
  fi
  find_python || die "Could not install Python 3.9 or newer automatically.
Please install it with your system's package manager and run this installer again."
  ok "Python: $PYTHON ($("$PYTHON" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])'))"
}

ensure_runtime_libraries() {
  # HTTPS needs certificate authorities; TPM (a Node.js program) needs libstdc++.
  if ! "$PYTHON" -I -c 'import ssl, sys; sys.exit(0 if ssl.create_default_context().cert_store_stats()["x509_ca"] else 1)' >/dev/null 2>&1; then
    if [ "$IS_ROOT" -eq 1 ]; then
      info "Installing certificate authorities (needed for HTTPS)"
      pkg_install ca-certificates >/dev/null 2>&1 || warn "Could not install ca-certificates; downloads may fail."
    else
      warn "No certificate authorities found; downloads may fail. Install the ca-certificates package."
    fi
  fi
  if command -v ldconfig >/dev/null 2>&1 && ! ldconfig -p 2>/dev/null | grep -q 'libstdc++\.so\.6'; then
    if [ "$IS_ROOT" -eq 1 ]; then
      info "Installing libstdc++ (needed by TPM)"
      if command -v apt-get >/dev/null 2>&1; then
        pkg_install libstdc++6 >/dev/null 2>&1 || warn "Could not install libstdc++6."
      else
        pkg_install libstdc++ >/dev/null 2>&1 || warn "Could not install libstdc++."
      fi
    else
      warn "libstdc++ was not found. TPM needs it; install the libstdc++ package."
    fi
  fi
}

# ---------------------------------------------------------------------------
# the program itself
# ---------------------------------------------------------------------------

# True when the folder $1 can be taken for a copy of the repository that the person running
# this put there: it belongs to them (or to root, or to whoever called sudo), and not
# everybody may write to it. A script that was saved to /tmp and run from there has /tmp as
# its folder, and anybody on the machine can lay a "nijasc_tpm" next to it: that is not a
# copy of the repository, and with sudo it would be installed and run as root.
own_folder() {
  local dir="$1" who
  who="$(id -u)"
  [ -n "$(find "$dir" -maxdepth 0 -type d ! -perm -0002 \( -user "$who" -o -user 0 \) 2>/dev/null)" ] && return 0
  case "${SUDO_UID:-}" in
    ''|*[!0-9]*) return 1 ;;
  esac
  [ "$who" = "0" ] && [ -n "$(find "$dir" -maxdepth 0 -type d ! -perm -0002 -user "$SUDO_UID" 2>/dev/null)" ]
}

install_program() {
  local source_dir="" staging="$PREFIX/app.new" script_dir=""
  if [ -n "$SELF" ] && [ -f "$SELF" ]; then
    script_dir="$(cd "$(dirname "$SELF")" && pwd)"
    if [ -f "$script_dir/nijasc_tpm/__init__.py" ] && [ -f "$script_dir/nijasc-tpm" ]; then
      if own_folder "$script_dir" && own_folder "$script_dir/nijasc_tpm"; then
        source_dir="$script_dir"
      elif [ -z "${NIJASC_TPM_FORCE_DOWNLOAD:-}" ]; then
        warn "Not taking the program that lies next to this script: $script_dir is somebody else's folder, or one everybody may write to. Downloading it instead."
      fi
    fi
  fi

  umask 022
  mkdir -p "$PREFIX" "$BIN_DIR"
  rm -rf "$staging"
  mkdir "$staging"
  # Files are created inside the destination (not moved in from /tmp) so that
  # SELinux gives them the labels of the place they live in.
  if [ -n "$source_dir" ] && [ -z "${NIJASC_TPM_FORCE_DOWNLOAD:-}" ]; then
    info "Copying the program from $source_dir"
    cp -R "$source_dir/nijasc_tpm" "$staging/nijasc_tpm"
    cp "$source_dir/nijasc-tpm" "$staging/nijasc-tpm"
    for extra in LICENSE README.md install.sh; do
      [ -f "$source_dir/$extra" ] && cp "$source_dir/$extra" "$staging/$extra"
    done
    find "$staging" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
  else
    local url="${NIJASC_TPM_TARBALL_URL:-}" file="${NIJASC_TPM_TARBALL_FILE:-}"
    if [ -n "$file" ]; then
      info "Unpacking the downloaded release"
    elif [ -n "$url" ]; then
      info "Downloading nijasc-tpm"
    elif [ "$REF" = "latest" ]; then
      info "Downloading the newest release of nijasc-tpm"
    else
      info "Downloading nijasc-tpm ($REF)"
    fi
    "$PYTHON" -I - "$staging" "$REPO" "$REF" "$url" "$file" <<'PYTHON_EOF' || { rm -rf "$staging"; die "Could not download nijasc-tpm. Check the internet connection and try again."; }
import hashlib, io, json, os, sys, tarfile, urllib.error, urllib.request

dest, repo, ref, url, local = sys.argv[1:6]
KEEP = ("nijasc_tpm", "nijasc-tpm", "LICENSE", "README.md", "install.sh")
LIMIT = 30 * 1024 * 1024
ASSET = "nijasc-tpm.tar.gz"
TEST_API = os.environ.get("NIJASC_TPM_LATEST_API", "")      # test-suite only


def get(address, limit=LIMIT, accept="*/*"):
    if not (address.startswith("https://") or address.startswith("http://127.0.0.1:")):
        sys.exit("refusing to download from %r" % address)
    request = urllib.request.Request(address, headers={"User-Agent": "nijasc-tpm-installer", "Accept": accept})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        sys.exit("the download is unexpectedly large")
    return data


def newest_release():
    """(address, sha256, tag) of the newest published release, or None if there is none.

    None only where GitHub says that there is no release. A question that could not be asked
    (no connection, GitHub's limit of questions an hour) stops the install: installing the
    unreleased "main" instead is not what anybody asked for, and nothing would say so."""
    api = TEST_API or "https://api.github.com/repos/%s/releases/latest" % repo
    try:
        answer = get(api, 2000000, "application/vnd.github+json")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        sys.exit("GitHub did not say which release is the newest (it answered %d; it takes only so many questions an hour). "
                 "Try again in a few minutes." % exc.code)
    except SystemExit:
        raise
    except Exception as exc:
        sys.exit("could not ask GitHub which release is the newest: %s" % exc)
    try:
        release = json.loads(answer.decode("utf-8", "replace"))
        tag = str(release["tag_name"])
        assets = release.get("assets") or []
    except Exception:
        sys.exit("GitHub's answer about the newest release could not be read. Try again in a few minutes.")
    if not tag or tag.strip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"):
        return None
    prefix = "https://github.com/%s/releases/download/" % repo
    for asset in assets:
        if not isinstance(asset, dict) or asset.get("name") != ASSET:
            continue
        address = str(asset.get("browser_download_url") or "")
        digest = str(asset.get("digest") or "").lower()
        if digest.startswith("sha256:") and (address.startswith(prefix) or (TEST_API and address.startswith("http://127.0.0.1:"))):
            return address, digest[7:], tag
    # A release without the checked archive: take the tagged source instead.
    return "https://codeload.github.com/%s/tar.gz/refs/tags/%s" % (repo, tag), "", tag


checksum = ""
try:
    if local:
        with open(local, "rb") as handle:
            data = handle.read(LIMIT + 1)
        if len(data) > LIMIT:
            sys.exit("the download is unexpectedly large")
    else:
        if not url and ref == "latest":
            found = newest_release()
            if found is None:
                print("    no published release was found; installing the development version (main)")
                ref = "main"
            else:
                url, checksum, tag = found
                print("    release %s%s" % (tag, "" if checksum else " (no checksum published for it)"))
        if not url:
            url = "https://codeload.github.com/%s/tar.gz/%s" % (repo, ref)
        data = get(url)
except SystemExit:
    raise
except Exception as exc:
    sys.exit("download failed: %s" % exc)
if checksum and hashlib.sha256(data).hexdigest() != checksum:
    sys.exit("the download does not match the checksum GitHub reports for it; not installing it")
count = 0
try:
    archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    for member in archive:
        parts = member.name.split("/")[1:]          # drop the top-level folder
        if not parts or parts[0] not in KEEP:
            continue
        if any(part in ("", ".", "..") for part in parts) or "__pycache__" in parts:
            continue
        target = os.path.join(dest, *parts)
        if member.isdir():
            os.makedirs(target, exist_ok=True)
        elif member.isreg():                          # links and devices are never unpacked
            os.makedirs(os.path.dirname(target), exist_ok=True)
            source = archive.extractfile(member)
            with open(target, "wb") as out:
                out.write(source.read())
            os.chmod(target, 0o755 if member.mode & 0o100 else 0o644)
            count += 1
except Exception as exc:
    sys.exit("could not unpack the download: %s" % exc)
if not os.path.isfile(os.path.join(dest, "nijasc_tpm", "__init__.py")) or \
        not os.path.isfile(os.path.join(dest, "nijasc-tpm")):
    sys.exit("the download does not contain nijasc-tpm")
PYTHON_EOF
  fi

  [ -f "$staging/nijasc_tpm/__init__.py" ] \
    || { rm -rf "$staging"; die "The program files are incomplete; nothing was changed."; }
  chmod 755 "$staging/nijasc-tpm"
  "$PYTHON" -I "$staging/nijasc-tpm" --version >/dev/null 2>&1 </dev/null \
    || { rm -rf "$staging"; die "The new version does not start with $PYTHON; the previous install was left untouched."; }
  "$PYTHON" -I -m compileall -q "$staging" >/dev/null 2>&1 </dev/null || true

  rm -rf "$PREFIX/app.old"
  if [ -d "$PREFIX/app" ]; then
    mv "$PREFIX/app" "$PREFIX/app.old"
  fi
  mv "$staging" "$PREFIX/app"
  rm -rf "$PREFIX/app.old"
}

write_launcher() {
  local launcher="$BIN_DIR/$APP_NAME" tmp="$BIN_DIR/.$APP_NAME.tmp.$$"
  # -I: Python ignores PYTHON* variables and the current folder, so nothing but
  # the installed code can be imported, even when run through sudo.
  printf '%s\n' '#!/bin/sh' "# $APP_NAME launcher, written by install.sh" \
    "exec '$PYTHON' -I '$PREFIX/app/nijasc-tpm' \"\$@\"" > "$tmp"
  chmod 755 "$tmp"
  mv -f "$tmp" "$launcher"

  if [ "$IS_ROOT" -eq 1 ]; then
    # On RHEL-like systems sudo does not search /usr/local/bin.
    if [ "$BIN_DIR" = "/usr/local/bin" ] && [ -r /etc/os-release ] \
        && grep -Eqi '^(ID|ID_LIKE)=.*(rhel|fedora|centos|almalinux|rocky)' /etc/os-release; then
      ln -sf "$launcher" "/usr/bin/$APP_NAME" 2>/dev/null || true
    fi
    if command -v restorecon >/dev/null 2>&1; then
      restorecon -RF "$PREFIX" "$launcher" >/dev/null 2>&1 || true
    fi
  fi
}

path_hint() {
  case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *)
      warn "$BIN_DIR is not on your PATH, so type the full path for now: $BIN_DIR/$APP_NAME"
      info "To fix that for new shells: echo 'export PATH=\"$BIN_DIR:\$PATH\"' >> ~/.profile"
      ;;
  esac
}

main "$@"
