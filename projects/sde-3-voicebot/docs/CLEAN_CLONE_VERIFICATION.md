# Clean-Clone Setup & Verification Procedure

This document specifies the exact, reproducible verification procedure to validate a fresh clone of the AI Voicebot (`projects/sde-3-voicebot/`) on a clean host.

---

## 1. Prerequisites

- **Python:** Python 3.10 to 3.13 (tested on Python 3.13.14).
- **Git:** Git 2.30+ installed and on system `PATH`.
- **Operating System:** Windows 10/11, macOS, or modern Linux (Ubuntu 22.04+).

---

## 2. Step-by-Step Clean Clone Procedure

### Step 1: Clone the Repository & Switch to Team Branch
```bash
git clone https://github.com/Yashuudevang/acd_voicebot.git ai-voicebot-clean
cd ai-voicebot-clean/projects/sde-3-voicebot
git checkout team/sde-3-voicebot
```

### Step 2: Create and Activate a Fresh Virtual Environment
```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

```bash
# Linux / macOS
python3 -m venv .venv
source .venv/bin/activate
```

### Step 3: Install Dependencies from Manifests
```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

### Step 4: Verify Safe Mock Configuration
Default values work out of the box with `MOCK_MODE=true` and `STT_PROVIDER=mock` (no `.env` file required):

```bash
python -c "from src.config import Settings, validate_configuration; s = Settings(); validate_configuration(s); print('Valid:', s.mock_mode)"
```

---

## 3. Automated Verification Script

Execute the reproducible verification script from `projects/sde-3-voicebot/`:

```bash
# Standard verification (validates config, full pytest suite, live Uvicorn HTTP health/readiness, clean shutdown)
python scripts/verify_clean_clone.py

# Full isolated staging verification (copies only Git-tracked files to temp dir, builds fresh venv, pip installs from requirements.txt)
python scripts/verify_clean_clone.py --isolated

# Full isolated snapshot verification (includes uncommitted non-ignored working project files in fresh venv + live Uvicorn probe)
python scripts/verify_clean_clone.py --snapshot-project
```

---

## 4. Manual Live Server & Probe Verification

```bash
# Start backend
python -m uvicorn src.app:app --host 127.0.0.1 --port 8000

# Verify health and readiness
curl -s http://127.0.0.1:8000/api/v1/health
curl -s http://127.0.0.1:8000/api/v1/ready
```

OpenAPI interactive docs: `http://127.0.0.1:8000/docs`
