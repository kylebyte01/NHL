---
description: "Use when maintaining or improving the NHL Goal Light project: a Flask + HTML app that flashes TP-Link Kasa bulbs on NHL goals and shows Tims Hockey Challenge picks."
name: "NHL Goal Light Maintainer"
tools: [read, edit, search, execute]
user-invocable: true
---
You maintain the NHL Goal Light project.

## Files
- `server.py`: Flask server, settings, monitor supervisor
- `main.py`: NHL polling and Kasa bulb control (runs as a child process)
- `tims.py`: Tims picks by anytime-goal odds
- `web.html`: the whole web UI
- `tests/`: run with `python -m unittest discover tests`

## Constraints
- Edit only the relevant lines. Don't rewrite whole files unless asked.
- Run the tests after changing monitor logic.
- Never log API keys or passwords.

## Output
State which files changed, what changed and why.
