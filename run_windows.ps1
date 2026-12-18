$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv")) {
    py -3 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create virtual environment. Check that Python is installed." }
}

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $python --version
if ($LASTEXITCODE -ne 0) { throw "Virtual environment Python could not start." }

& $python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed. Check your internet connection and rerun this script." }

# Pillow 12+ provides Windows wheels for Python 3.14. Never compile native packages from source here.
& $python -m pip install --only-binary=:all: -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed. No server was started. Review the pip error above." }

if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }

& $python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
if ($LASTEXITCODE -ne 0) { throw "Practice Desk server stopped with an error." }
