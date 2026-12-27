"""Best-effort live-view frames while a scan runs.

The customer watches their own site being tested: a throttled JPEG
of the current page, atomically replaced, plus small metadata.
Capture failure must never fail or slow the scan materially, frames
are deleted when the scan ends, and only the latest frame is kept.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MIN_INTERVAL_S = 2.5
MAX_WIDTH = 960
JPEG_QUALITY = 60


def _downscale_jpeg(raw: bytes) -> bytes:
    """Shrink to MAX_WIDTH and re-encode; original bytes on failure."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw)).convert("RGB")
        if img.width > MAX_WIDTH:
            img = img.resize(
                (MAX_WIDTH, max(1, int(img.height * MAX_WIDTH / img.width))))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=JPEG_QUALITY)
        return out.getvalue()
    except Exception:
        return raw


class LiveFrameSink:
    """Writes latest.jpg + meta.json under one scan's live dir."""

    def __init__(self, directory: str | Path,
                 min_interval_s: float = MIN_INTERVAL_S) -> None:
        self.dir = Path(directory)
        self.min_interval_s = min_interval_s
        self.frame = 0
        self._last_capture = 0.0
        self._lock = asyncio.Lock()

    async def capture(self, page: Any, *, stage: str,
                      persona: str | None, page_url: str,
                      gate: str | None = None) -> bool:
        # gate: plain entry-gate action for the live view, e.g.
        # "Chose country: Egypt" — the customer sees why the site
        # suddenly changed language/region mid-scan.
        """Capture one frame if the throttle allows. Never raises."""
        now = time.monotonic()
        if now - self._last_capture < self.min_interval_s:
            return False
        if self._lock.locked():
            return False
        async with self._lock:
            if time.monotonic() - self._last_capture < self.min_interval_s:
                return False
            self._last_capture = time.monotonic()
            try:
                raw = await asyncio.wait_for(
                    page.screenshot(type="jpeg", quality=JPEG_QUALITY),
                    timeout=5)
            except Exception as exc:  # mid-navigation, crashed page...
                logger.debug("live frame capture skipped: %s", exc)
                return False
            try:
                data = await asyncio.to_thread(_downscale_jpeg, raw)
                self.frame += 1
                meta = {
                    "stage": stage,
                    "persona": persona,
                    "page": page_url,
                    "gate": gate,
                    "frame": self.frame,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                await asyncio.to_thread(self._write, data, meta)
                return True
            except Exception as exc:
                logger.debug("live frame write skipped: %s", exc)
                return False

    def _write(self, data: bytes, meta: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "latest.tmp.jpg"
        tmp.write_bytes(data)
        tmp.replace(self.dir / "latest.jpg")
        meta_tmp = self.dir / "meta.tmp.json"
        meta_tmp.write_text(json.dumps(meta), encoding="utf-8")
        meta_tmp.replace(self.dir / "meta.json")

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def read_live_meta(directory: str | Path) -> dict[str, Any] | None:
    try:
        data = json.loads(
            (Path(directory) / "meta.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None
