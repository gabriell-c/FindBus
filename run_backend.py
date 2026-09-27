"""
Script para iniciar a API do FindBus.
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if __name__ == "__main__":
    subprocess.run([
        sys.executable, "-m", "uvicorn", "backend.api:router",
        "--host", "127.0.0.1",
        "--port", "8000"
    ])