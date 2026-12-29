"""Burned-in captions as an ASS file: short phrases inside the TikTok/Reels safe zone."""

from __future__ import annotations

from typing import Any, Sequence

from .timing import Word

STYLES = ("highlight", "clean", "none")
POSITIONS = ("lower", "center")
FONT = "Montserrat ExtraBold"
MAX_WORDS = 4
MAX_CHARS = 21
MIN_GAP = 0.9  # a pause this long ends the phrase on screen

WHITE, YELLOW, BLACK = "&H00FFFFFF", "&H0000D7FF", "&H00101010"


def group_words(words: Sequence[Word]) -> list[list[Word]]:
    """Phrases of a few words that follow the sentence and never leave a lonely last word."""
    phrases: list[list[Word]] = []
    clause: list[Word] = []
    for word in words:
        if clause:
            last = clause[-1]
            ends = (
                word.scene != last.scene
                or word.start - last.end > MIN_GAP
                or last.text[-1] in ".!?…"
                or (last.text[-1] in ",;:" and len(clause) >= 3)
            )
            if ends:
                phrases += _balance(clause)
                clause = []
        clause.append(word)
    return phrases + (_balance(clause) if clause else [])


def _balance(clause: list[Word]) -> list[list[Word]]:
    """Split a clause into lines of similar length (least total raggedness, few lines)."""
    best: list[tuple[float, int]] = [(0.0, 0)]  # (cost, start of the last line) for every prefix
    for end in range(1, len(clause) + 1):
        options = []
        for start in range(max(0, end - MAX_WORDS), end):
            length = len(" ".join(w.text for w in clause[start:end]))
            if length <= MAX_CHARS or end - start == 1:  # one very long word: the renderer wraps it
                options.append((best[start][0] + (MAX_CHARS - length) ** 2 + 30, start))
        best.append(min(options))
    lines: list[list[Word]] = []
    end = len(clause)
    while end:
        start = best[end][1]
        lines.insert(0, clause[start:end])
        end = start
    return lines


def _time(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _clean(text: str) -> str:
    """Braces and backslashes would be read as ASS commands."""
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(words: Sequence[Word], size: tuple[int, int], style: str, position: str, total: float) -> str:
    width, height = size
    font_size = round(0.102 * min(width, height))
    margin_h = round(0.09 * width)
    portrait = height > width
    if position == "center":
        alignment, margin_v = 5, 0
    else:  # keep clear of the platform's own buttons and caption
        alignment, margin_v = 2, round((0.25 if portrait else 0.09) * height)
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Main,{FONT},{font_size},{WHITE},{WHITE},{BLACK},&H80000000,0,0,0,0,100,100,0,0,1,"
        f"{max(3, font_size // 14)},{max(1, font_size // 40)},{alignment},{margin_h},{margin_h},{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    groups = group_words(words)
    lines: list[str] = []
    for g, group in enumerate(groups):
        start = group[0].start
        follow = groups[g + 1][0].start if g + 1 < len(groups) else total
        end = min(follow, group[-1].end + 0.35)
        if style == "clean":
            text = " ".join(_clean(w.text) for w in group)
            lines.append(f"Dialogue: 0,{_time(start)},{_time(end)},Main,,0,0,0,,{{\\fad(90,60)}}{text}")
            continue
        for k, word in enumerate(group):
            until = group[k + 1].start if k + 1 < len(group) else end
            if until - word.start < 0.01:
                continue
            parts = [
                f"{{\\c{YELLOW}}}{_clean(w.text)}{{\\c{WHITE}}}" if i == k else _clean(w.text)
                for i, w in enumerate(group)
            ]
            lines.append(f"Dialogue: 0,{_time(word.start)},{_time(until)},Main,,0,0,0,,{' '.join(parts)}")
    return header + "\n".join(lines) + "\n"


def words_from_state(raw: Sequence[dict[str, Any]]) -> list[Word]:
    return [Word(w["w"], w["s"], w["e"], w["scene"]) for w in raw]
