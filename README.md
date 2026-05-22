# Online Workspace

A real-time, web-based file explorer and activity dashboard for your local machine.

## Features

- **Live file tree** — Browse directories with git status overlay (modified / untracked badges)
- **File viewer** — View text files with a clean dark editor
- **Live activity feed** — WebSocket stream of filesystem changes via watchdog
- **Command palette** — Run safe commands (`ls`, `git`, `python3`, `node`, `npm`, `pnpm`) from the browser
- **Git integration** — Shows branch, modified files, and untracked files for any git repo
- **Responsive dark UI** — Single-page app optimized for desktop and tablet

## Quick start

```bash
cd /Users/alep/Downloads/online_workspace
source .venv/bin/activate
WORKSPACE_ROOT=/Users/alep/Downloads PORT=7373 python server.py
```

Open `http://localhost:7373` in your browser.

## Publish online (ngrok)

```bash
cd /Users/alep/Downloads/online_workspace
./launch.sh
```

This generates a random bearer token, starts the server, and creates an ngrok tunnel. The public URL and token are printed to stdout. Paste the token into the **Token…** box in the top-right of the UI.

## Environment variables

| Variable              | Default                         | Description                     |
|-----------------------|----------------------------------|---------------------------------|
| `WORKSPACE_ROOT`      | `~/Downloads`                    | Root directory to expose        |
| `HOST`                | `0.0.0.0`                        | Bind host                       |
| `PORT`                | `7373`                           | Bind port                       |
| `WORKSPACE_AUTH_TOKEN`| *(random hex)*                   | Bearer token for API/WebSocket  |

## Keyboard shortcuts

- `Ctrl/Cmd + K` — Open command palette
- `Esc` — Close command palette

## Architecture

- **Backend**: FastAPI + `watchdog` + `aiofiles`
- **Frontend**: Vanilla JS SPA with WebSocket live feed
- **Security**: Path traversal blocked via resolve checks; command execution limited to an allowlist

## Integration with safe_git_watcher

Set `WORKSPACE_ROOT` to the parent of your watched repositories to see live git status and file changes as the watcher stages and commits them.

```bash
WORKSPACE_ROOT=/Users/alep/Projects PORT=7373 python server.py
```
