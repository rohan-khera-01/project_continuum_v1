import subprocess
import sys
from pathlib import Path

# Paths
ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
VENV_DIR = ROOT / "venv"
VENV_PYTHON = VENV_DIR / "Scripts" / "python.exe"

def run_migrations() -> bool:
    """Run Alembic migrations using the project's virtual environment.
    Returns True on success, False otherwise.
    """
    result = subprocess.run([
        str(VENV_PYTHON), "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        print("✅ Alembic migrations applied successfully.")
        return True
    else:
        print("❌ Alembic migration failed.")
        print(result.stdout)
        print(result.stderr)
        return False

if __name__ == "__main__":
    sys.exit(0 if run_migrations() else 1)
