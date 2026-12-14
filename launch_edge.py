# -*- coding: utf-8 -*-
"""Launch Edge (or Chrome fallback) with CDP port 9222 using Unicode-safe Win32 subprocess."""
import os
import subprocess
import sys
import requests

CANDIDATE_BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]
TARGET_URL = "https://www.ilab-x.com/details/page?id=11770&isView=true"


def is_cdp_alive() -> bool:
    try:
        r = requests.get(os.environ.get("CDP_ENDPOINT", "http://127.0.0.1:9222") + "/json", timeout=1.2)
        return r.status_code == 200
    except Exception:
        return False


def main():
    dry_run = "--dry-run" in sys.argv
    base_dir = os.path.dirname(os.path.abspath(__file__))
    profile_dir = os.path.join(base_dir, "edge_profile")
    os.makedirs(profile_dir, exist_ok=True)

    browser = next((p for p in CANDIDATE_BROWSERS if os.path.exists(p)), None)
    if not browser:
        print("Error: Neither Microsoft Edge nor Google Chrome was found.")
        sys.exit(1)

    if not dry_run and is_cdp_alive():
        print("Edge CDP port 9222 is already active! Opening target URL in a new tab...")
        cmd = [browser, f"--user-data-dir={profile_dir}", TARGET_URL]
        subprocess.Popen(cmd, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        return

    cmd = [
        browser,
        "--remote-debugging-port=9222",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        TARGET_URL,
    ]
    if dry_run:
        print("DRY_RUN:", cmd)
        return

    subprocess.Popen(cmd, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    print("Started browser with CDP port 9222:", browser)


if __name__ == "__main__":
    main()
