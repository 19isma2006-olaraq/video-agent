"""Cloudflare Workers AI, FLUX.2 [klein] 4B: free daily allowance, native 9:16, reference images."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Callable

import requests
from PIL import Image

from .base import ImageProvider, Picture, ProviderError
from .http import call

MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
SIZES = {"9:16": (864, 1536), "16:9": (1536, 864), "1:1": (1024, 1024)}
REFERENCE_MAX = 504  # input images must be smaller than 512x512


class CloudflareImages(ImageProvider):
    name = "cloudflare"
    is_paid = False
    supports_reference = True

    def __init__(self, account_id: str, token: str, session: requests.Session | None = None) -> None:
        if not account_id or not token:
            raise ProviderError("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN must be set in .env.")
        self.url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{MODEL}"
        self.session = session or requests.Session()
        self.headers = {"Authorization": f"Bearer {token}"}

    def generate(
        self, prompt: str, aspect: str, reference: Path | None,
        on_submitted: Callable[[str], None] = lambda external_id: None,
    ) -> Picture:
        width, height = SIZES[aspect]
        # The model takes multipart form data even when there is only a prompt.
        form: dict[str, tuple] = {
            "prompt": (None, prompt), "width": (None, str(width)), "height": (None, str(height)),
        }
        if reference is not None:
            form["input_image_0"] = ("reference.jpg", _small_jpeg(reference), "image/jpeg")
        response = call(
            lambda: self.session.post(self.url, headers=self.headers, files=form, timeout=120), "Cloudflare"
        )
        return Picture(_decode(response))


def _small_jpeg(path: Path) -> bytes:
    with Image.open(path) as opened:
        image = opened.convert("RGB")
    image.thumbnail((REFERENCE_MAX, REFERENCE_MAX), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def _decode(response: requests.Response) -> bytes:
    if response.headers.get("content-type", "").startswith("image/"):
        return response.content
    body = response.json()
    encoded = (body.get("result") or body).get("image")
    if not encoded:
        raise ProviderError("Cloudflare returned no image. Rephrase the prompt and try again.")
    return base64.b64decode(encoded)
