#!/usr/bin/env python3
"""Draw the PWA icons (frontend/icons/*.png): a paw print on a forest-green tile.

Run:  python scripts/make_icons.py
"""
from pathlib import Path

import cv2
import numpy as np

OUT = Path(__file__).resolve().parent.parent / "frontend" / "icons"
BG = (38, 58, 30)          # BGR forest green
FG = (200, 235, 215)       # pale mint


def paw(size: int) -> np.ndarray:
    s = 4                   # draw 4x larger, then shrink for smooth edges
    n = size * s
    img = np.full((n, n, 3), BG, np.uint8)
    c = n / 2
    pad = int(n * 0.12)     # keep inside the maskable safe zone
    # main pad
    cv2.ellipse(img, (int(c), int(c + n * 0.13)), (int(n * 0.2), int(n * 0.16)), 0, 0, 360, FG, -1, cv2.LINE_AA)
    # four toes
    for dx, dy, r in ((-0.22, -0.06, 0.075), (-0.085, -0.2, 0.08), (0.085, -0.2, 0.08), (0.22, -0.06, 0.075)):
        cv2.ellipse(img, (int(c + dx * n), int(c + dy * n)), (int(r * n), int(r * n * 1.25)), 0, 0, 360, FG, -1,
                    cv2.LINE_AA)
    cv2.rectangle(img, (pad // 3, pad // 3), (n - pad // 3, n - pad // 3), (60, 90, 50), max(1, n // 120))
    return cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size in (("icon-192.png", 192), ("icon-512.png", 512), ("apple-touch-icon.png", 180)):
        cv2.imwrite(str(OUT / name), paw(size))
        print("wrote", OUT / name)


if __name__ == "__main__":
    main()
