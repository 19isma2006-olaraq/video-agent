"""`demo`: proves that voice, captions and editing work on this machine, without any key.

This is NOT the agent. It calls the agent's tools with fixed inputs, so a problem seen here is
a problem in the tools, not in the model.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from .budget import Ledger
from .config import Settings
from .jobs import JobStore
from .media import FFmpeg
from .providers.mock import MockImages
from .providers.voice_piper import PiperVoice
from .skills import SkillLibrary
from .tools import Outbox, ToolExecutor
from .trace import Tracer

DEMOS: dict[str, dict[str, Any]] = {
    "tr": {
        "title": "Göbeklitepe", "voice": "tr_TR-dfki-medium",
        "lines": [
            "Piramitlerden yedi bin yıl önce, insanlar bu tepede imkânsızı başardı.",
            "Ortada ne şehir vardı, ne tekerlek, ne de yazı.",
            "Ama Şanlıurfa'da tonlarca ağırlıkta taşlar ayağa kaldırıldı.",
            "Üzerlerine tilkiler, yılanlar ve akbabalar kazındı.",
            "Sonra, bilinmeyen bir nedenle, her şey toprağa gömüldü.",
            "Göbeklitepe on iki bin yıl sessizce bekledi.",
            "Ta ki bir çoban, tarlasında tuhaf bir taş görene kadar.",
            "Sence orada daha ne saklı?",
        ],
    },
    "en": {
        "title": "The lighthouse", "voice": "en_US-ryan-medium",
        "lines": [
            "Every night, one man climbed two hundred steps to save strangers.",
            "The storm took the bridge, the boats, and the power.",
            "But the light never went out.",
            "He turned the lamp by hand, until sunrise.",
            "Forty sailors came home that morning.",
            "Not one of them ever learned his name.",
        ],
    },
    "ru": {
        "title": "Байкал", "voice": "ru_RU-irina-medium",
        "lines": [
            "Под этим льдом прячется пятая часть всей пресной воды планеты.",
            "Байкалу больше двадцати пяти миллионов лет.",
            "Зимой лёд поёт: он трещит, гудит и звенит.",
            "А летом вода прозрачна на сорок метров вглубь.",
            "Ты бы рискнул пройти по этому льду?",
        ],
    },
}
MOVES = ("push_in", "pan_right", "zoom_out", "pan_up", "zoom_in", "pan_left", "pan_down", "zoom_in")
CHANGES = ("cut", "crossfade", "slide_left", "cut", "dip_to_black", "blur", "zoom", "cut")


def run_demo(settings: Settings, language: str, outbox: Outbox, tracer: Tracer) -> Path:
    """Make one sample video with painted placeholder pictures. Returns its path."""
    settings = replace(settings, stt_provider="none")
    spec = DEMOS[language]
    job = JobStore(settings.data_dir / "demo").create(0)
    executor = ToolExecutor(
        job=job, settings=settings, ledger=Ledger(settings.data_dir / "demo" / "ledger.db"),
        skills=SkillLibrary(settings.skills_dir), images=MockImages(), voice=PiperVoice(settings.models_dir / "piper"),
        stt=None, ff=FFmpeg(settings.ffmpeg, settings.ffprobe), outbox=outbox, tracer=tracer,
    )

    def call(name: str, **args: Any) -> dict[str, Any]:
        result = executor.execute(name, args)
        tracer.info(f"{name}: {result.short}")
        if result.is_error:
            raise RuntimeError(result.content)
        return json.loads(result.content)

    numbers = range(1, len(spec["lines"]) + 1)
    call(
        "save_plan", title=spec["title"], language=language, aspect="9:16", style="painted placeholder", characters=[],
        scenes=[
            {"scene": n, "narration": line, "delivery": "neutral", "visual": f"placeholder {n}", "hold_seconds": 0,
             "dramatic_pause": False}
            for n, line in zip(numbers, spec["lines"])
        ],
    )
    for n in numbers:
        call("generate_image", scene=n, prompt=f"{spec['title']} placeholder landscape {n}", reference_scene=None)
    call("inspect_images", scenes=list(numbers))
    call("generate_voiceover", voice=spec["voice"], speed=1.0)
    made = call(
        "render_video",
        scenes=[{"scene": n, "motion": MOVES[(n - 1) % 8], "transition": CHANGES[(n - 1) % 8]} for n in numbers],
        transition_seconds=0.4, caption_style="highlight", caption_position="lower", color="rich", vignette=True,
        music=None, music_level="low",
    )
    report = call("inspect_video", render_id=made["render_id"])
    tracer.info(json.dumps(report, ensure_ascii=False))
    call("send_to_user", kind="video", text=spec["title"], render_id=made["render_id"], scenes=None)
    return job.path(f"renders/{made['render_id']}.mp4")
