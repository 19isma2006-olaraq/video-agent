"""Progressive disclosure of skills: names and descriptions up front, bodies on demand.

The same folder (`.claude/skills/<name>/SKILL.md`) is read by this agent and by Claude Code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", re.DOTALL)


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str


class SkillLibrary:
    def __init__(self, folder: Path) -> None:
        self.skills: dict[str, Skill] = {}
        for path in sorted(folder.glob("*/SKILL.md")):
            skill = parse_skill(path)
            self.skills[skill.name] = skill

    def index(self) -> str:
        """What every session sees: one line per skill."""
        return "\n".join(f"- {s.name}: {s.description}" for s in self.skills.values())

    def get(self, name: str) -> Skill | None:
        return self.skills.get(name.strip().lower())


def parse_skill(path: Path) -> Skill:
    match = _FRONTMATTER.match(path.read_text(encoding="utf-8").replace("\r\n", "\n"))
    if not match:
        raise ValueError(f"{path}: missing '---' frontmatter")
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip().strip("\"'")
    name, description = fields.get("name", ""), fields.get("description", "")
    if name != path.parent.name or not description:
        raise ValueError(f"{path}: 'name' must equal the folder name and 'description' must not be empty")
    return Skill(name, description, match.group(2).strip())
