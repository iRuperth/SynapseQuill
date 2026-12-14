#!/bin/bash
# f88ball_scheduler_ctl.sh — install / start / stop / status the background
# scheduler as a macOS launchd agent. It survives closing the terminal and the
# IDE, and restarts on crash or at login.
#
# Usage:
#   bash scripts/f88ball_scheduler_ctl.sh install   # install + start
#   bash scripts/f88ball_scheduler_ctl.sh stop      # stop (and disable autostart)
#   bash scripts/f88ball_scheduler_ctl.sh start     # start again
#   bash scripts/f88ball_scheduler_ctl.sh status    # is it running?
#   bash scripts/f88ball_scheduler_ctl.sh logs      # tail the log
#   bash scripts/f88ball_scheduler_ctl.sh uninstall # remove completely

set -euo pipefail

LABEL="com.f88ball.scheduler"
# Locate the project from this script's own path (scripts/..) so a moved repo
# keeps working without editing hardcoded paths.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
SRC_PLIST="$PROJECT_DIR/scripts/$LABEL.plist"
DEST_PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
# Logs live under ~/Library/Logs (NOT ~/Documents): the Documents tree is
# TCC-protected and launchd can be denied opening a log file there, which kills
# the agent at spawn with EX_CONFIG (78) and no output.
LOG="$HOME/Library/Logs/f88ball/scheduler.log"

case "${1:-status}" in
  install)
    mkdir -p "$HOME/Library/LaunchAgents" "$(dirname "$LOG")"
    # Render the plist template with the project's real location so launchd's
    # ProgramArguments/WorkingDirectory always point at wherever the repo lives.
    sed "s|__PROJECT_DIR__|$PROJECT_DIR|g" "$SRC_PLIST" > "$DEST_PLIST"
    launchctl unload "$DEST_PLIST" 2>/dev/null || true
    launchctl load "$DEST_PLIST"
    echo "✅ Installed and started. Runs in the background (even if you close the IDE)."
    echo "   Logs: $LOG"
    ;;
  start)
    launchctl load "$DEST_PLIST" 2>/dev/null || launchctl start "$LABEL"
    echo "▶️  Started."
    ;;
  stop)
    launchctl unload "$DEST_PLIST" 2>/dev/null || true
    echo "⏹  Stopped (won't start again until you run 'start'/'install')."
    ;;
  status)
    # Grab the full list first; piping straight into `grep -q` can SIGPIPE
    # launchctl, which under `pipefail` makes the pipe report failure even when
    # the agent IS loaded (false "Not running").
    line="$(launchctl list | grep "$LABEL" || true)"
    if [ -z "$line" ]; then
      echo "🔴 Not running."
    elif [ "$(echo "$line" | awk '{print $1}')" != "-" ]; then
      echo "🟢 Running:"
      echo "$line"
    else
      # Loaded is not running. With no pid, KeepAlive is relaunching a process
      # that keeps dying — this said "Running" for five days while every spawn
      # died on a missing uv. The exit code is the part that tells the truth.
      echo "🔴 Loaded but NOT running — last exit $(echo "$line" | awk '{print $2}'):"
      tail -n 5 "${LOG%.log}.err.log" 2>/dev/null || true
    fi
    ;;
  logs)
    tail -n 40 -f "$LOG"
    ;;
  uninstall)
    launchctl unload "$DEST_PLIST" 2>/dev/null || true
    rm -f "$DEST_PLIST"
    echo "🗑  Uninstalled."
    ;;
  *)
    echo "Usage: bash scripts/f88ball_scheduler_ctl.sh {install|start|stop|status|logs|uninstall}"
    exit 1
    ;;
esac
