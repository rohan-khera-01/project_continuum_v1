"""
Project Continuum — One-Command Startup Script
================================================
Run from the scripts/ folder (or anywhere):

    python scripts/start.py          # normal start
    python scripts/start.py --check  # check prerequisites only, don't start

What this does:
  1. Verifies prerequisites  (Python venv, Node/npm, PostgreSQL, Ollama)
  2. Starts Ollama if it is installed but not running
  3. Launches the backend  (uvicorn) in a new terminal window
  4. Launches the frontend (npm run dev) in a new terminal window
"""

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# ── Paths ────────────────────────────────────────────────────────────────────

ROOT        = Path(__file__).resolve().parent.parent          # project root
BACKEND_DIR = ROOT / "backend"
FRONTEND_DIR = ROOT / "frontend"
VENV_DIR    = ROOT / "venv"

# venv python / pip binaries (Windows)
VENV_PYTHON = VENV_DIR / "Scripts" / "python.exe"
VENV_PIP    = VENV_DIR / "Scripts" / "pip.exe"

# ── Config (mirrors .env.example defaults) ───────────────────────────────────

BACKEND_HOST   = "127.0.0.1"
BACKEND_PORT   = 8000
FRONTEND_PORT  = 5173
POSTGRES_HOST  = "localhost"
POSTGRES_PORT  = 5432
OLLAMA_URL     = "http://localhost:11434"

# ── Helpers ──────────────────────────────────────────────────────────────────

BOLD   = "\033[1m"
GREEN  = "\033[92m"
YELLOW = "\033[93m"
RED    = "\033[91m"
CYAN   = "\033[96m"
RESET  = "\033[0m"


def header(text: str) -> None:
    print(f"\n{BOLD}{CYAN}{'─' * 60}{RESET}")
    print(f"{BOLD}{CYAN}  {text}{RESET}")
    print(f"{BOLD}{CYAN}{'─' * 60}{RESET}")


def ok(msg: str) -> None:
    print(f"  {GREEN}✔{RESET}  {msg}")


def warn(msg: str) -> None:
    print(f"  {YELLOW}⚠{RESET}  {msg}")


def fail(msg: str) -> None:
    print(f"  {RED}✘{RESET}  {msg}")


def info(msg: str) -> None:
    print(f"     {msg}")


def is_port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ConnectionRefusedError):
        return False


def http_ok(url: str, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status < 500
    except Exception:
        return False


# ── Prerequisite checks ──────────────────────────────────────────────────────

def check_venv() -> bool:
    """Ensure the venv exists and has the key packages installed."""
    if not VENV_PYTHON.exists():
        fail(f"venv not found at {VENV_DIR}")
        info("Create it with:  python -m venv venv")
        info("Then:            venv\\Scripts\\activate && pip install -r backend\\requirements.txt")
        return False
    ok(f"venv found  ({VENV_PYTHON})")

    # Quick check: uvicorn importable?
    result = subprocess.run(
        [str(VENV_PYTHON), "-c", "import uvicorn"],
        capture_output=True,
    )
    if result.returncode != 0:
        warn("uvicorn not installed in venv — running pip install …")
        subprocess.run(
            [str(VENV_PIP), "install", "-r", str(BACKEND_DIR / "requirements.txt")],
            check=False,
        )
    else:
        ok("Backend dependencies present (uvicorn reachable)")
    return True


def check_node() -> bool:
    """Check that node and npm are on PATH."""
    node = shutil.which("node")
    npm  = shutil.which("npm")
    if not node or not npm:
        fail("node / npm not found on PATH")
        info("Install Node.js from https://nodejs.org/")
        return False
    node_ver = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
    npm_ver  = subprocess.run(["npm",  "--version"], capture_output=True, text=True).stdout.strip()
    ok(f"Node {node_ver}  |  npm v{npm_ver}")

    # Check node_modules
    nm = FRONTEND_DIR / "node_modules"
    if not nm.exists():
        warn("node_modules missing — running npm install …")
        subprocess.run(["npm", "install"], cwd=str(FRONTEND_DIR), check=False)
    else:
        ok("Frontend node_modules present")
    return True


def check_postgres() -> bool:
    """Check PostgreSQL connectivity."""
    if is_port_open(POSTGRES_HOST, POSTGRES_PORT):
        ok(f"PostgreSQL reachable at {POSTGRES_HOST}:{POSTGRES_PORT}")
        return True
    else:
        fail(f"PostgreSQL NOT reachable at {POSTGRES_HOST}:{POSTGRES_PORT}")
        info("Make sure PostgreSQL is running and the DB 'project_continuum' exists.")
        info("Start it with:  pg_ctl start   or via pgAdmin / Services panel.")
        return False


def check_ollama() -> tuple[bool, bool]:
    """
    Returns (ollama_installed, ollama_running).
    Tries to start Ollama if installed but not running.
    """
    ollama_exe = shutil.which("ollama")
    if not ollama_exe:
        warn("Ollama not found on PATH — LLM features will be disabled")
        info("Install from https://ollama.com/download")
        return False, False

    if http_ok(f"{OLLAMA_URL}/api/tags"):
        ok(f"Ollama running at {OLLAMA_URL}")
        return True, True

    # Installed but not running — try to start it in background
    warn("Ollama installed but not running — attempting to start …")
    try:
        subprocess.Popen(
            ["ollama", "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        # Give it a moment to come up
        for _ in range(10):
            time.sleep(1)
            if http_ok(f"{OLLAMA_URL}/api/tags"):
                ok(f"Ollama started successfully at {OLLAMA_URL}")
                return True, True
        warn("Ollama did not respond after 10 s — continuing anyway")
    except Exception as e:
        warn(f"Could not start Ollama: {e}")

    return True, False


def check_dot_env() -> bool:
    """Warn if .env is missing in backend."""
    env_file = BACKEND_DIR / ".env"
    if not env_file.exists():
        warn(".env not found in backend/ — creating from .env.example …")
        example = ROOT / ".env.example"
        if example.exists():
            import shutil as _sh
            _sh.copy(str(example), str(env_file))
            info(f"Copied .env.example → backend/.env")
            info("⚠  Edit backend/.env to set your DATABASE_URL password!")
        else:
            fail("No .env.example found either — please create backend/.env manually.")
            return False
    else:
        ok("backend/.env present")
    return True


# ── Launchers ────────────────────────────────────────────────────────────────

def open_new_terminal(title: str, cmd: str, cwd: str) -> None:
    """Open a new visible cmd window running `cmd` in `cwd`."""
    full_cmd = f'start "{title}" cmd /k "{cmd}"'
    subprocess.Popen(full_cmd, shell=True, cwd=cwd)


def start_backend() -> None:
    activate = str(VENV_DIR / "Scripts" / "activate.bat")
    uvicorn_cmd = (
        f'"{activate}" '
        f'&& uvicorn app.main:app --reload --host {BACKEND_HOST} --port {BACKEND_PORT}'
    )
    open_new_terminal("Project Continuum — Backend", uvicorn_cmd, str(BACKEND_DIR))
    ok(f"Backend window opened  →  http://{BACKEND_HOST}:{BACKEND_PORT}")
    info(f"Swagger UI: http://{BACKEND_HOST}:{BACKEND_PORT}/docs")


def start_frontend() -> None:
    npm_cmd = f"npm run dev -- --port {FRONTEND_PORT}"
    open_new_terminal("Project Continuum — Frontend", npm_cmd, str(FRONTEND_DIR))
    ok(f"Frontend window opened →  http://localhost:{FRONTEND_PORT}")


# ── Main ─────────────────────────────────────────────────────────────────────

def run_migrations() -> bool:
    """Run Alembic migrations using the project's virtual environment.
    Returns True if migrations applied successfully, False otherwise.
    """
    # Ensure alembic is installed in the venv
    result = subprocess.run([
        str(VENV_PYTHON), "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        ok("Alembic migrations applied successfully.")
        return True
    else:
        fail("Alembic migration failed.")
        print(result.stdout)
        print(result.stderr)
        return False

def run_checks() -> dict:
    header("Checking prerequisites")
    results = {}
    results["venv"]     = check_venv()
    results["node"]     = check_node()
    results["postgres"] = check_postgres()
    ollama_installed, ollama_running = check_ollama()
    results["ollama_installed"] = ollama_installed
    results["ollama_running"]   = ollama_running
    results["dot_env"]  = check_dot_env()
    return results


def print_summary(results: dict) -> bool:
    header("Summary")
    all_critical_ok = (
        results["venv"]
        and results["node"]
        and results["postgres"]
        and results["dot_env"]
    )

    rows = [
        ("Python venv",      results["venv"]),
        ("Node / npm",       results["node"]),
        ("PostgreSQL",       results["postgres"]),
        ("Ollama",           results["ollama_running"]),
        ("backend/.env",     results["dot_env"]),
    ]
    for label, passed in rows:
        (ok if passed else (warn if label == "Ollama" else fail))(
            f"{label:<20} {'OK' if passed else 'NOT OK'}"
        )

    if not results["ollama_running"]:
        warn("Ollama is not running — pipeline will save snapshots without LLM summaries")

    print()
    if all_critical_ok:
        print(f"  {GREEN}{BOLD}All critical prerequisites satisfied.{RESET}")
    else:
        print(f"  {RED}{BOLD}Some prerequisites are missing — fix them before starting.{RESET}")

    return all_critical_ok


def main() -> None:
    # Enable ANSI on Windows
    if sys.platform == "win32":
        os.system("")

    parser = argparse.ArgumentParser(description="Project Continuum startup script")
    parser.add_argument(
        "--check", action="store_true",
        help="Only check prerequisites, do not start any services"
    )
    args = parser.parse_args()

    print(f"\n{BOLD}{'═' * 60}{RESET}")
    print(f"{BOLD}  🚀  Project Continuum — Startup{RESET}")
    print(f"{BOLD}{'═' * 60}{RESET}")

    results = run_checks()
    all_ok  = print_summary(results)

    if args.check:
        sys.exit(0 if all_ok else 1)

    if not all_ok:
        print(f"\n  {RED}Cannot start — fix the errors above first.{RESET}\n")
        sys.exit(1)

    header("Starting services")
    # Run database migrations before launching services
    if not run_migrations():
        fail("Database migrations failed – aborting startup.")
        sys.exit(1)
    start_backend()
    time.sleep(2)        # give backend a head-start
    start_frontend()

    print()
    print(f"  {BOLD}Both services are launching in separate windows.{RESET}")
    print(f"  Backend  →  http://{BACKEND_HOST}:{BACKEND_PORT}")
    print(f"  API Docs →  http://{BACKEND_HOST}:{BACKEND_PORT}/docs")
    print(f"  Frontend →  http://localhost:{FRONTEND_PORT}")
    print(f"\n  {YELLOW}Tip:{RESET} close those windows or press Ctrl+C in them to stop.")
    print()


if __name__ == "__main__":
    main()
