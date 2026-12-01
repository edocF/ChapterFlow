"""限制发送给模型的工具文本，保留明确的截断提示。"""


def limit_output(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    notice = "\n[Output truncated; narrow the command or request to get the remaining detail.]"
    return text[: max(0, max_chars - len(notice))] + notice[:max_chars]
