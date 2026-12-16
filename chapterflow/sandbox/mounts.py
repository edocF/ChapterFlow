"""书稿与只读 Skill/Memory 挂载；不向模型开放宿主路径或挂载参数。"""

import os
from pathlib import Path, PurePosixPath, PureWindowsPath

from opensandbox.models.sandboxes import Host, Volume

from chapterflow.agent.skills import SkillsLoader
from chapterflow.livingbook.workspace import BookWorkspace


def host_storage_path(root: Path, configured: str | None) -> str:
    if configured is not None:
        if not configured.startswith("/") or not configured.strip("/") or ".." in configured.split("/"):
            raise ValueError("host_storage_root must be an absolute Docker host path")
        return configured.rstrip("/")
    if os.name == "nt":
        path = PureWindowsPath(str(root.resolve()).removeprefix("\\\\?\\"))
        if len(path.drive) != 2 or path.drive[1] != ":":
            raise ValueError("Configure host_storage_root for network storage")
        return "/run/desktop/mnt/host/" + path.drive[0].lower() + "/" + "/".join(path.parts[1:])
    return root.resolve().as_posix()


def book_volumes(book: BookWorkspace, host_root: str) -> list[Volume]:
    return [Volume(
        name="book-workspace",
        host=Host(path=str(PurePosixPath(host_root) / "books" / book.book_id)),
        mountPath="/workspace", readOnly=False,
    )]


def resource_volumes(workspace: Path) -> list[Volume]:
    memory = workspace / "memory"
    if not memory.resolve().is_relative_to(workspace.resolve()):
        raise ValueError("Memory directory cannot leave the configured workspace")
    volumes = [Volume(name="memory", host=Host(path=host_storage_path(memory, None)),
                      mountPath="/memory", readOnly=True)]
    # Use the same selection as the catalog: workspace skills override builtin names.
    for index, skill in enumerate(sorted(SkillsLoader(workspace).list_skills(filter_unavailable=False), key=lambda s: s["name"])):
        name = skill["name"]
        if name in (".", "..") or any(c in name for c in ("/", "\\", ":")):
            raise ValueError("Invalid skill directory name")
        volumes.append(Volume(name=f"skill-{index}",
                              host=Host(path=host_storage_path(Path(skill["path"]).parent, None)),
                              mountPath=f"/skills/{name}", readOnly=True))
    return volumes
