#!/usr/bin/env python3
"""Record the demo walkthrough of the live assistant as a video.

    python3 tools/record_demo.py                      # records the live deployment
    python3 tools/record_demo.py http://localhost:8000

Drives a headless Chrome through the three demo questions plus one follow-up,
opens "How I got this" on the first answer, and leaves a .webm in /tmp/rec plus
an mp4 next to it (ffmpeg). The video is the page as a viewer sees it; nothing is
staged or edited apart from trimming the loading frames.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "https://namma-oota-finance-assistant.vercel.app"
OUT_DIR = Path("/tmp/rec")
FFMPEG = shutil.which("ffmpeg") or "/opt/instinct/media/bin/ffmpeg"

STEPS = [
    # (question, a figure that must appear in the answer, open the provenance panel)
    ("How much did Zomato pay us in October, and does it match our sales?", "23,00,066.65", True),
    ("and Swiggy?", "Swiggy paid", False),
    ("Which vendors haven't we paid, and how much do we owe them?", "42,11,215.50", False),
    ("Which outlet did best last month?", "24,01,319", False),
]


def scroll_answer(page, where: str, pause: float):
    page.evaluate(
        """(where) => {
            const bubbles = [...document.querySelectorAll('.msg.bot')];
            const el = bubbles[bubbles.length - 1];
            if (!el) return;
            el.scrollIntoView({block: where === 'top' ? 'start' : 'end', behavior: 'smooth'});
        }""",
        where,
    )
    page.wait_for_timeout(int(pause * 1000))


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for f in OUT_DIR.glob("*.webm"):
        f.unlink()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path="/usr/bin/google-chrome",
            headless=True,
            args=["--force-device-scale-factor=1", "--hide-scrollbars", "--disable-lcd-text"],
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            record_video_dir=str(OUT_DIR),
            record_video_size={"width": 1280, "height": 800},
            device_scale_factor=1,
        )
        page = context.new_page()
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_selector("#input")
        page.wait_for_timeout(2200)

        for i, (question, expect, open_provenance) in enumerate(STEPS):
            page.click("#input")
            page.type("#input", question, delay=28)
            page.wait_for_timeout(400)
            page.keyboard.press("Enter")
            # wait for the answer that contains the figure we expect
            page.wait_for_function(
                """(needle) => {
                    const bubbles = [...document.querySelectorAll('.msg.bot')];
                    const last = bubbles[bubbles.length - 1];
                    return last && last.innerText.includes(needle);
                }""",
                arg=expect,
                timeout=45000,
            )
            page.wait_for_timeout(1600)
            scroll_answer(page, "top", 4.2)
            scroll_answer(page, "bottom", 2.4)
            if open_provenance:
                summary = page.query_selector_all(".msg.bot:last-child details summary")
                if summary:
                    summary[-1].click()
                    page.wait_for_timeout(600)
                    scroll_answer(page, "bottom", 4.2)
            page.wait_for_timeout(600)

        page.wait_for_timeout(1200)
        video = page.video.path()
        context.close()
        browser.close()

    video = Path(video)
    print("webm:", video, video.stat().st_size)
    mp4 = Path("/downloads/karbon-demo-recording.mp4")
    subprocess.run([
        FFMPEG, "-y", "-i", str(video),
        "-vf", "fps=30,scale=1280:800:flags=lanczos,format=yuv420p",
        "-c:v", "libx264", "-preset", "medium", "-crf", "26", "-movflags", "+faststart",
        "-an", str(mp4),
    ], check=True, capture_output=True)
    print("mp4:", mp4, mp4.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
