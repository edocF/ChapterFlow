"""Utility functions for chapterflow."""

from pathlib import Path


def ensure_dir(path: Path) -> Path:
    """Ensure a directory exists, creating it if necessary."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_data_path() -> Path:
    """Get the chapterflow data directory (~/.chapterflow)."""
    return ensure_dir(Path.home() / ".chapterflow")


def get_workspace_path(workspace: str | None = None) -> Path:
    """
    Get the workspace path.

    Args:
        workspace: Optional workspace path. Defaults to ~/.chapterflow/workspace.

    Returns:
        Expanded and ensured workspace path.
    """
    if workspace:
        path = Path(workspace).expanduser()
    else:
        path = Path.home() / ".chapterflow" / "workspace"
    return ensure_dir(path)


def truncate_with_notice(text: str, max_chars: int, source: str) -> str:
    """
    Keep the head of text within max_chars for prompt injection.

    The appended notice tells the model the content is incomplete and where
    the full version lives, so it can read_file the rest when needed.
    """
    if len(text) <= max_chars:
        return text
    return (
        text[:max_chars]
        + f"\n\n[... truncated: {source} has {len(text)} chars, showing the first {max_chars}."
        " Use read_file to see the rest.]"
    )
