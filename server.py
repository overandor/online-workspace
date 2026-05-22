#!/usr/bin/env python3
"""
Online Workspace Server
Exposes local files and work activity via a real-time web interface.

Features:
  - Browse directory trees and view files
  - Live WebSocket feed of filesystem changes (via watchdog)
  - Git status overlay (branch, modified, untracked)
  - Command execution sandbox
  - Dark-themed responsive SPA frontend
"""

import asyncio
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set

import aiofiles
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Depends
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

security = HTTPBearer(auto_error=False)
AUTH_TOKEN = os.getenv("WORKSPACE_AUTH_TOKEN", "").strip()

async def require_auth(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not AUTH_TOKEN:
        return
    if not credentials or credentials.credentials != AUTH_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid or missing token")

async def ws_require_auth(websocket: WebSocket):
    await websocket.accept()
    if not AUTH_TOKEN:
        return
    try:
        msg = await asyncio.wait_for(websocket.receive_text(), timeout=3.0)
        data = json.loads(msg)
        if data.get("token") != AUTH_TOKEN:
            await websocket.close(code=4001, reason="Unauthorized")
            raise HTTPException(status_code=401)
    except Exception:
        await websocket.close(code=4001, reason="Unauthorized")
        raise HTTPException(status_code=401)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

ROOT = Path(os.getenv("WORKSPACE_ROOT", str(Path.home() / "Downloads")))
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "7373"))
WS_CLIENTS: Set[WebSocket] = set()
RECENT_EVENTS: List[Dict] = []
MAX_EVENTS = 200

app = FastAPI(title="Online Workspace", version="1.0.0")

# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------


def _git(cmd: List[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *cmd],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )


def git_status(cwd: Path) -> Optional[Dict]:
    git_dir = cwd / ".git"
    if not git_dir.exists():
        return None
    branch = _git(["branch", "--show-current"], cwd).stdout.strip() or "main"
    status = _git(["status", "--porcelain", "-uall"], cwd).stdout.strip()
    modified: List[str] = []
    untracked: List[str] = []
    for line in status.splitlines():
        if len(line) < 3:
            continue
        flag = line[:2]
        path_str = line[3:].strip()
        if "?" in flag:
            untracked.append(path_str)
        else:
            modified.append(path_str)
    return {
        "branch": branch,
        "modified": modified,
        "untracked": untracked,
        "dirty": bool(modified or untracked),
    }


# ---------------------------------------------------------------------------
# File system helpers
# ---------------------------------------------------------------------------

IGNORE_PATTERNS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__",
    ".DS_Store", "*.tmp", "*.swp", "*.pyc", "*.pyo", ".env",
    ".idea", ".vscode", "Thumbs.db", ".next", ".nuxt",
    "dist", "build", ".pnpm-store", ".npm", ".yarn",
    "*.pid", "*.sock", "*.log", "coverage", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".tox",
}


def _should_ignore(name: str) -> bool:
    for pat in IGNORE_PATTERNS:
        if pat.startswith("*"):
            if name.endswith(pat[1:]):
                return True
        elif name == pat:
            return True
    return False


def _is_safe(path: Path) -> bool:
    try:
        path.resolve().relative_to(ROOT.resolve())
        return True
    except ValueError:
        return False


def build_tree(directory: Path) -> List[Dict]:
    items = []
    try:
        for entry in sorted(directory.iterdir(), key=lambda e: (e.is_file(), e.name.lower())):
            if _should_ignore(entry.name):
                continue
            rel = str(entry.relative_to(ROOT))
            item = {
                "name": entry.name,
                "path": rel,
                "type": "directory" if entry.is_dir() else "file",
                "size": entry.stat().st_size if entry.is_file() else None,
                "modified": datetime.fromtimestamp(
                    entry.stat().st_mtime, tz=timezone.utc
                ).isoformat(),
            }
            if entry.is_dir():
                item["children"] = build_tree(entry) if _should_expand(rel) else []
                item["expanded"] = _should_expand(rel)
            items.append(item)
    except PermissionError:
        pass
    return items


def _should_expand(rel: str) -> bool:
    depth = rel.count(os.sep)
    return depth < 2


async def read_text_file(path: Path) -> str:
    try:
        async with aiofiles.open(path, "r", encoding="utf-8", errors="ignore") as f:
            return await f.read()
    except Exception as e:
        return f"Error reading file: {e}"


# ---------------------------------------------------------------------------
# Watchdog → WebSocket bridge
# ---------------------------------------------------------------------------


class WorkspaceEventHandler(FileSystemEventHandler):
    def on_any_event(self, event):
        if event.is_directory:
            return
        src = getattr(event, "src_path", "")
        name = Path(src).name
        if _should_ignore(name):
            return
        try:
            rel = str(Path(src).relative_to(ROOT))
        except ValueError:
            return
        evt = {
            "type": event.event_type,
            "path": rel,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        RECENT_EVENTS.append(evt)
        if len(RECENT_EVENTS) > MAX_EVENTS:
            RECENT_EVENTS.pop(0)
        asyncio.run_coroutine_threadsafe(broadcast(evt), asyncio.get_event_loop())


async def broadcast(message: Dict):
    disconnected = set()
    for ws in WS_CLIENTS:
        try:
            await ws.send_json(message)
        except Exception:
            disconnected.add(ws)
    WS_CLIENTS.difference_update(disconnected)


def start_observer() -> Observer:
    observer = Observer()
    handler = WorkspaceEventHandler()
    observer.schedule(handler, str(ROOT), recursive=True)
    observer.start()
    return observer


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------


@app.get("/api/tree", dependencies=[Depends(require_auth)])
async def api_tree(path: str = "") -> JSONResponse:
    target = (ROOT / path).resolve()
    if not _is_safe(target):
        return JSONResponse({"error": "unsafe path"}, status_code=403)
    if not target.exists():
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse({
        "root": str(ROOT),
        "items": build_tree(target),
    })


@app.get("/api/file", dependencies=[Depends(require_auth)])
async def api_file(path: str = "") -> JSONResponse:
    target = (ROOT / path).resolve()
    if not _is_safe(target):
        return JSONResponse({"error": "unsafe path"}, status_code=403)
    if not target.is_file():
        return JSONResponse({"error": "not a file"}, status_code=400)
    content = await read_text_file(target)
    git = None
    for parent in [target.parent, *target.parents]:
        if (parent / ".git").exists():
            git = git_status(parent)
            break
    return JSONResponse({
        "path": path,
        "size": target.stat().st_size,
        "content": content,
        "git": git,
    })


@app.get("/api/git", dependencies=[Depends(require_auth)])
async def api_git(path: str = "") -> JSONResponse:
    target = (ROOT / path).resolve()
    if not _is_safe(target):
        return JSONResponse({"error": "unsafe path"}, status_code=403)
    if target.is_file():
        target = target.parent
    status = git_status(target)
    if status is None:
        return JSONResponse({"error": "not a git repo"}, status_code=404)
    return JSONResponse(status)


@app.get("/api/events", dependencies=[Depends(require_auth)])
async def api_events() -> JSONResponse:
    return JSONResponse({"events": RECENT_EVENTS[-50:]})


@app.post("/api/exec", dependencies=[Depends(require_auth)])
async def api_exec(body: Dict) -> JSONResponse:
    allowed = {"ls", "pwd", "cat", "head", "tail", "git", "python3", "python", "node", "npm", "pnpm"}
    cmd: str = body.get("cmd", "")
    tokens = cmd.strip().split()
    if not tokens:
        return JSONResponse({"error": "empty command"}, status_code=400)
    if tokens[0] not in allowed:
        return JSONResponse({"error": f"command '{tokens[0]}' not allowed"}, status_code=403)
    try:
        proc = subprocess.run(
            tokens,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        return JSONResponse({
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "returncode": proc.returncode,
        })
    except subprocess.TimeoutExpired:
        return JSONResponse({"error": "timeout"}, status_code=504)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await ws_require_auth(websocket)
    WS_CLIENTS.add(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            try:
                msg = json.loads(data)
                if msg.get("action") == "ping":
                    await websocket.send_json({"type": "pong"})
            except json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        WS_CLIENTS.discard(websocket)


# ---------------------------------------------------------------------------
# Static files (SPA)
# ---------------------------------------------------------------------------

app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    observer = start_observer()
    print(f"Online Workspace serving {ROOT} on http://{HOST}:{PORT}")
    try:
        uvicorn.run(app, host=HOST, port=PORT, log_level="info")
    finally:
        observer.stop()
        observer.join()
