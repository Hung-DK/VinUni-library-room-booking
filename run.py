"""Start the app: .venv/Scripts/python run.py (macOS / Linux: .venv/bin/python run.py)

Only this computer can open it. To let a phone on the same Wi-Fi open it too:
APP_HOST=0.0.0.0 .venv/Scripts/python run.py
"""

import os

from app import create_app

if __name__ == "__main__":
    # Not Flask's usual port 5000, because macOS already uses that one.
    create_app().run(host=os.environ.get("APP_HOST", "127.0.0.1"),
                     port=int(os.environ.get("APP_PORT", "5001")))
