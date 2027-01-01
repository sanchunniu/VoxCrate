"""Text preparation and conservative request chunking."""

from __future__ import annotations

import re

from .models import ProviderError

BOUNDARY = set("。！？；…!?;\n")
SOFT_BOUNDARY = set("，、,：:）)】」』》 \t")


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    return text.strip()


def count_chars(text: str) -> int:
    return len(text)


def split_text(text: str, max_chars: int, max_bytes: int | None = None,
               encoding: str = "gbk") -> list[str]:
    """Split into the smallest number of pieces while preferring readable boundaries.

    The function never drops characters.  A single character larger than a byte
    limit is rejected instead of producing an endless loop.
    """
    text = normalize_text(text)
    if not text:
        return []
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")

    def fits(piece: str) -> bool:
        if len(piece) > max_chars:
            return False
        if max_bytes is not None:
            try:
                return len(piece.encode(encoding)) <= max_bytes
            except UnicodeEncodeError:
                return False
        return True

    result: list[str] = []
    rest = text
    while rest:
        if fits(rest):
            result.append(rest)
            break
        lo, hi = 1, min(len(rest), max_chars)
        best = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if fits(rest[:mid]):
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        if best == 0:
            raise ProviderError(
                "文本中含有当前接口无法编码的字符（例如生僻字或表情符号）。",
                "请改用 WAV / UTF-8 接口，或删除特殊字符后重试。",
            )
        window_start = max(1, int(best * 0.55))
        cut = best
        for index in range(best, window_start - 1, -1):
            if rest[index - 1] in BOUNDARY:
                cut = index
                break
        else:
            for index in range(best, window_start - 1, -1):
                if rest[index - 1] in SOFT_BOUNDARY:
                    cut = index
                    break
        piece = rest[:cut].strip()
        if piece:
            result.append(piece)
        rest = rest[cut:].lstrip()
    return result


def safe_filename(text: str, limit: int = 28) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", " ".join(text.split()))
    cleaned = cleaned.strip(" .")[:limit].strip(" .")
    return cleaned or "语音"


def parse_role_script(script: str, roles: tuple[str, ...]) -> list[tuple[str, str]]:
    """Parse '角色：台词' lines.  Continuation lines join the preceding role."""
    if not roles:
        raise ProviderError("请先配置至少一个角色。")
    alternation = "|".join(re.escape(role) for role in sorted(roles, key=len, reverse=True))
    pattern = re.compile(rf"^\s*({alternation})\s*[：:]\s*(.*)$")
    turns: list[tuple[str, str]] = []
    for raw in script.replace("\r\n", "\n").split("\n"):
        if not raw.strip():
            continue
        match = pattern.match(raw)
        if match:
            turns.append((match.group(1), match.group(2).strip()))
        elif turns:
            role, content = turns[-1]
            turns[-1] = (role, (content + "\n" + raw.strip()).strip())
        else:
            raise ProviderError(
                f"无法识别这一行：{raw[:24]}。每段台词应以“角色名：”开头。",
            )
    if not any(content for _, content in turns):
        raise ProviderError("脚本里还没有可合成的台词。")
    return [(role, content) for role, content in turns if content]
