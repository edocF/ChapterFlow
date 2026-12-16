"""发现 workspace 与内置技能，生成带预算的目录；模型按需读取 SKILL.md 正文。"""

from __future__ import annotations

import json
import os
import re
import shutil
from functools import lru_cache
from pathlib import Path

from loguru import logger

from chapterflow.prompts import load_prompt

# Default builtin skills directory (chapterflow/skills/)
BUILTIN_SKILLS_DIR = Path(__file__).parent.parent / "skills"

SKILLS_CATALOG_MAX_CHARS = 8_000
SKILL_DESCRIPTION_MAX_CHARS = 1_024
SOURCE_PRIORITY = {"builtin": 0, "workspace": 1}


def _escape_xml(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class SkillsLoader:
    """Load workspace + builtin skills (workspace wins on name conflict)."""

    def __init__(self, workspace: Path, builtin_skills_dir: Path | None = None):
        self.workspace = workspace
        self.workspace_skills = workspace / "skills"
        self.builtin_skills = builtin_skills_dir or BUILTIN_SKILLS_DIR

    def list_skills(self, filter_unavailable: bool = True) -> list[dict[str, str]]:
        """
        List skills as dicts: name / path / source.

        Workspace skills override builtin ones with the same name.
        """
        skills: list[dict[str, str]] = []

        if self.workspace_skills.exists():
            for skill_dir in self.workspace_skills.iterdir():
                if skill_dir.is_dir():
                    skill_file = skill_dir / "SKILL.md"
                    if skill_file.exists() and skill_file.resolve().is_relative_to(
                        self.workspace_skills.resolve()
                    ):
                        skills.append(
                            {
                                "name": skill_dir.name,
                                "path": str(skill_file),
                                "source": "workspace",
                            }
                        )

        if self.builtin_skills and self.builtin_skills.exists():
            for skill_dir in self.builtin_skills.iterdir():
                if skill_dir.is_dir():
                    skill_file = skill_dir / "SKILL.md"
                    if (
                        skill_file.exists()
                        and skill_file.resolve().is_relative_to(self.builtin_skills.resolve())
                        and not any(s["name"] == skill_dir.name for s in skills)
                    ):
                        skills.append(
                            {
                                "name": skill_dir.name,
                                "path": str(skill_file),
                                "source": "builtin",
                            }
                        )

        if filter_unavailable:
            return [
                skill for skill in skills
                if (entry := self._catalog_metadata(Path(skill["path"]))) is not None
                and not self._missing_requirements(entry[1])
            ]
        return skills

    def load_skill(self, name: str) -> str | None:
        """Load SKILL.md by name (workspace first, then builtin)."""
        skill_file = self._find_skill_file(name)
        if skill_file:
            return skill_file.read_text(encoding="utf-8")
        return None

    def _find_skill_file(self, name: str) -> Path | None:
        workspace_skill = self.workspace_skills / name / "SKILL.md"
        if workspace_skill.exists():
            return workspace_skill

        if self.builtin_skills:
            builtin_skill = self.builtin_skills / name / "SKILL.md"
            if builtin_skill.exists():
                return builtin_skill

        return None

    def build_skills_summary(
        self,
        max_chars: int = SKILLS_CATALOG_MAX_CHARS,
    ) -> str:
        """
        XML catalog of skills (name / description / location / availability).

        Entries are added in SOURCE_PRIORITY order until max_chars is reached;
        the names of skills that did not fit are listed so the model knows they exist.
        """
        skills = self.list_skills(filter_unavailable=False)
        if not skills:
            return ""
        skills.sort(key=lambda s: SOURCE_PRIORITY.get(s["source"], len(SOURCE_PRIORITY)))

        entries: list[str] = []
        omitted: list[str] = []
        used = 0
        for s in skills:
            entry = self._render_catalog_entry(s)
            if not entry:
                continue
            if used + len(entry) > max_chars:
                omitted.append(_escape_xml(s["name"]))
                continue
            entries.append(entry)
            used += len(entry)

        lines = ["<skills>", *entries]
        if omitted:
            lines.append(
                f"  <!-- {len(omitted)} skills omitted (catalog budget {max_chars} chars): "
                f"{', '.join(omitted)} -->"
            )
        lines.append("</skills>")
        return "\n".join(lines)

    def get_skills_context(self) -> str:
        """Usage rules + catalog only. Skill bodies are read through tools on demand."""
        catalog = self.build_skills_summary()
        if not catalog:
            return ""

        parts = [
            load_prompt("skills-instructions", required_variables=("sandbox_skills_dir",)).compile(
                sandbox_skills_dir="/skills",
            )
        ]
        parts.append(f"## Skill catalog\n\n{catalog}")
        return "<skills_instructions>\n" + "\n\n".join(parts) + "\n</skills_instructions>"

    def _render_catalog_entry(self, skill: dict[str, str]) -> str:
        name = skill["name"]
        entry = self._catalog_metadata(Path(skill["path"]))
        if entry is None:
            return ""
        metadata, requires = entry
        missing = self._missing_requirements(requires)
        available = not missing
        desc = metadata.get("description") or name
        if len(desc) > SKILL_DESCRIPTION_MAX_CHARS:
            desc = desc[:SKILL_DESCRIPTION_MAX_CHARS] + "..."

        lines = [
            f'  <skill available="{str(available).lower()}">',
            f"    <name>{_escape_xml(name)}</name>",
            f"    <description>{_escape_xml(desc)}</description>",
            f"    <location>/skills/{_escape_xml(name)}/SKILL.md</location>",
        ]
        if missing:
            lines.append(f"    <requires>{_escape_xml(missing)}</requires>")
        lines.append("  </skill>")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Metadata helpers
    # ------------------------------------------------------------------

    def get_skill_metadata(self, name: str) -> dict | None:
        """Parse YAML-like frontmatter between --- lines into a flat dict."""
        path = self._find_skill_file(name)
        entry = self._catalog_metadata(path) if path else None
        return dict(entry[0]) if entry and entry[0] else None

    @staticmethod
    def _catalog_metadata(path: Path):
        try:
            stat = path.stat()
            return _read_metadata(path, stat.st_mtime_ns, stat.st_size, stat.st_ino)
        except OSError as exc:
            logger.warning("Cannot read skill {}: {}", path, exc)
            return None

    @staticmethod
    def _missing_requirements(requires: dict) -> str:
        missing = [f"CLI: {b}" for b in requires.get("bins", []) if not shutil.which(b)]
        missing.extend(f"ENV: {env}" for env in requires.get("env", []) if not os.environ.get(env))
        return ", ".join(missing)


@lru_cache(maxsize=256)
def _read_metadata(path: Path, mtime_ns: int, size: int, inode: int):
    """Cache parsed file data only. Environment and PATH are checked on every use."""
    try:
        content = path.read_text(encoding="utf-8")
        metadata: dict[str, str] = {}
        if content.startswith("---"):
            match = re.match(r"^---\n(.*?)\n---", content, re.DOTALL)
            if match:
                for line in match.group(1).split("\n"):
                    if ":" in line:
                        key, value = line.split(":", 1)
                        metadata[key.strip()] = value.strip().strip("\"'")
        data = json.loads(metadata.get("metadata") or "{}")
        nanobot = data.get("nanobot", {}) if isinstance(data, dict) else None
        requires = nanobot.get("requires", {}) if isinstance(nanobot, dict) else None
        if not isinstance(requires, dict):
            raise ValueError("expected metadata.nanobot.requires to be an object")
        for key in ("bins", "env"):
            values = requires.get(key, [])
            if not isinstance(values, list) or not all(
                isinstance(v, str) and v.strip() and "\x00" not in v for v in values
            ):
                raise ValueError(f"expected requires.{key} to be a list of names")
        return metadata, requires
    except (ValueError, RecursionError) as exc:
        logger.warning("Skipping invalid skill {}: {}", path, exc)
        return None
