# f88ball_env.sh — shared setup for the launchd launchers. Sourced, not run.
#
# Finds uv, and makes it LOUD when it cannot. launchd starts these scripts with
# a bare PATH and uv is not a system binary: the standalone installer puts it in
# ~/.local/bin, Homebrew in /opt/homebrew/bin. On 31 October 2026 ~/.local was
# wiped from outside the repo, taking uv and the Python the .venv points at
# with it, and both agents died at spawn with "uv: not found" — once a minute,
# for five days, in an error log nobody reads, while `ctl.sh status` went on
# calling them running. Nothing was generated or published in that time, and
# the first sign of it was a channel with no new videos.
#
# uv is the only piece that has to be found here: handed a .venv whose
# interpreter has vanished, `uv run` downloads a Python and rebuilds it on its
# own, which is exactly what brought the services back that time.

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

# Unbuffered stdout so the log file shows activity live (stdout is a file
# under launchd, which would otherwise block-buffer prints for hours).
export PYTHONUNBUFFERED=1

# Exit 127 unless a WORKING uv is on PATH. Run, not just looked up: a pyenv
# shim named uv is found by `command -v` and then fails on every call.
f88_require_uv() {
  uv --version >/dev/null 2>&1 && return 0
  echo "[$1] FATAL: uv not found or not working (PATH=$PATH)." >&2
  echo "[$1] reinstall it: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  # launchd relaunches the scheduler every 30s and the uploader every minute,
  # so one shared stamp keeps it to a single notification an hour.
  local stamp="$HOME/Library/Logs/f88ball/.uv_missing_notified"
  if [ -z "$(find "$stamp" -mmin -60 2>/dev/null)" ]; then
    /usr/bin/osascript -e 'display notification "Falta uv: el scheduler y el uploader no pueden arrancar y no se publica nada. Reinstálalo: curl -LsSf https://astral.sh/uv/install.sh | sh" with title "F88tball — servicios caídos"' >/dev/null 2>&1 || true
    mkdir -p "$(dirname "$stamp")" && touch "$stamp" 2>/dev/null || true
  fi
  exit 127
}
