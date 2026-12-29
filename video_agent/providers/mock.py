"""Offline stand-ins for tests and the demo. They cost nothing and need no key."""

from __future__ import annotations

import hashlib
import io
import math
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw

from .base import ImageProvider, Picture
from .image_cloudflare import SIZES


class MockImages(ImageProvider):
    """Paints a simple landscape whose colours depend on the prompt, so scenes look different."""

    name = "mock"
    is_paid = False
    supports_reference = True

    def generate(
        self, prompt: str, aspect: str, reference: Path | None,
        on_submitted: Callable[[str], None] = lambda external_id: None,
    ) -> Picture:
        width, height = SIZES[aspect]
        seed = hashlib.sha256(prompt.encode("utf-8")).digest()
        warm = (200 + seed[0] % 56, 120 + seed[1] % 70, 70 + seed[2] % 60)
        cool = (30 + seed[3] % 50, 70 + seed[4] % 60, 130 + seed[5] % 80)
        image = Image.new("RGB", (width, height))
        draw = ImageDraw.Draw(image)
        for y in range(height):
            t = y / height
            draw.line([(0, y), (width, y)], fill=tuple(round(c + (w - c) * t) for c, w in zip(cool, warm)))
        sun_x, sun_y = width * (0.25 + seed[6] / 510), height * (0.25 + seed[7] / 1020)
        radius = width * 0.11
        draw.ellipse([sun_x - radius, sun_y - radius, sun_x + radius, sun_y + radius], fill=(255, 236, 190))
        for layer in range(3):
            base = height * (0.62 + 0.12 * layer)
            shade = 0.62 - 0.17 * layer
            points = [(0, height)]
            for x in range(0, width + 24, 24):
                wave = math.sin(x / width * (4 + layer * 2) + seed[8 + layer]) + 0.5 * math.sin(x / 70 + seed[12 + layer])
                points.append((x, base + wave * height * 0.035))
            points.append((width, height))
            draw.polygon(points, fill=tuple(round(c * shade) for c in (70 + seed[16] % 40, 130, 95 + seed[17] % 40)))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=92)
        return Picture(buffer.getvalue())
