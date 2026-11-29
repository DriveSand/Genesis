"""Efficiency Nodes ED: Simple Text / Get Booru Tag 文本节点。

- Simple Text 💬ED: 输出 text, 可选 text_a 以前缀形式拼入。
- Get Booru Tag 💬ED: 输出 text_a + text_b + text_c, 各段去掉首尾的
  空格/逗号/换行后以 ",\\n\\n" 连接 (最后一段除外), 与节点实现一致。
两个节点都会先移除 // 与 /* */ 注释。
"""
import re

PROMPT_TYPES = ("Simple Text 💬ED", "Get Booru Tag 💬ED")

_COMMENT_RE = re.compile(
    r'//.*?$|/\*.*?\*/|\'(?:\\.|[^\\\'])*\'|"(?:\\.|[^\\"])*"',
    re.DOTALL | re.MULTILINE,
)
_STRIP_CHARS = " ,\n"


def _strip_comments(text: str) -> str:
    """与 ED_Util.strip_comments 一致: 注释替换为单个空格。"""
    def replacer(match):
        value = match.group(0)
        return " " if value.startswith("/") else value
    return _COMMENT_RE.sub(replacer, text)


def _trim(text: str) -> str:
    return text.lstrip(_STRIP_CHARS).rstrip(_STRIP_CHARS)


def _simple_text(inputs, side, ctx) -> str:
    prefix = _strip_comments(ctx.prompt(inputs.get("text_a"), side) or "")
    text = _strip_comments(ctx.prompt(inputs.get("text"), side) or "")
    out = ""
    if prefix != "":
        out = f"{_trim(prefix)},\n\n"
    out += _trim(text)
    return out


def _get_booru_tag(inputs, side, ctx) -> str:
    values = [_strip_comments(ctx.prompt(inputs.get(key), side) or "")
              for key in ("text_a", "text_b", "text_c")]
    out = ""
    if values[0] != "":
        out = f"{_trim(values[0])},\n\n"
    if values[1] != "":
        out += f"{_trim(values[1])},\n\n"
    if values[2] != "":
        out += _trim(values[2])
    return out.rstrip(_STRIP_CHARS)


def extract_prompt(inputs, side, ctx):
    # Get Booru Tag 拥有 text_b/text_c; Simple Text 只有 text(+text_a)
    if "text_b" in inputs or "text_c" in inputs:
        return _get_booru_tag(inputs, side, ctx)
    return _simple_text(inputs, side, ctx)
