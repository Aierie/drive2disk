#!/bin/sh
# Drive folders and shared spaces. Run as: curl -fsSL <service>/get | DRIVE2DISK_TOKEN='<token>' sh
# Mounts the folders and spaces the token may use (links under ~/drive) and adds the `drive2disk` command.
set -eu
BASE="__BASE__"
# With no token, the program says what to do (a machine set up before keys moves to keys with root's old copy).
if [ "$(id -u)" != 0 ]; then
  # Only the token passes through sudo: the program finds the person by SUDO_UID, never by HOME (whatever the person's
  # home holds, .curlrc or Python's user site, must not reach root).
  if command -v sudo >/dev/null 2>&1; then curl -q -fsSL "$BASE/get" | exec sudo --preserve-env=DRIVE2DISK_TOKEN sh; exit; fi
  echo "Mounting needs root. Run the command as root (or with sudo)." >&2; exit 2
fi
# Root from here: the token goes only to the program, never to the package managers below.
T="${DRIVE2DISK_TOKEN:-}"
unset DRIVE2DISK_TOKEN
pkgs=""
command -v python3 >/dev/null 2>&1 || pkgs="python3"
command -v curl >/dev/null 2>&1 || pkgs="$pkgs curl"
if [ -n "$pkgs" ]; then
  echo "Installing $pkgs ..."
  # Another install (an earlier run of this command, the system's own updates) may hold the package lock: wait for it.
  apt="apt-get -o DPkg::Lock::Timeout=300"
  ok=0
  if command -v apt-get >/dev/null 2>&1; then { $apt install -y $pkgs >/dev/null 2>&1 || { $apt update >/dev/null 2>&1 && $apt install -y $pkgs >/dev/null 2>&1; }; } && ok=1
  elif command -v dnf >/dev/null 2>&1; then dnf install -y $pkgs >/dev/null 2>&1 && ok=1
  elif command -v apk >/dev/null 2>&1; then apk add --no-cache $pkgs >/dev/null 2>&1 && ok=1
  else echo "Install $pkgs, then run the command again." >&2; exit 2; fi
  if [ "$ok" != 1 ]; then echo "Could not install $pkgs. Install it, then run the command again." >&2; exit 2; fi
fi
tmp="$(mktemp -d)"
# -q: no .curlrc; -I: Python isolated (no user site, no PYTHON* variables).
curl -q -fsSL "$BASE/r/connect.py" -o "$tmp/connect.py"
curl -q -fsSL "$BASE/r/drive2disk-cli.py" -o "$tmp/drive2disk"
DRIVE2DISK_TOKEN="$T" DRIVE2DISK_BASE="$BASE" DRIVE2DISK_CLI="$tmp/drive2disk" python3 -I "$tmp/connect.py"
