# -*- coding: utf-8 -*-
"""把 markdown 里的硬换行散文段落重排为自然段(一段一行)。

规则:
- YAML front matter(SKILL.md 开头 --- 块)原样保留;
- 围栏代码块(``` … ```)原样保留;
- 表格(连续 | 开头的行)原样保留;
- 标题(#)原样保留;
- 列表项及其缩进续行合并成一行(中英文边界智能加空格);
- 连续散文行合并成一段;行尾两个以上空格(硬换行)视为段落边界保留。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


def _is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff" or ch in "，。、；：？！“”（）《》·—…"


def _join(a: str, b: str) -> str:
    """拼接两行:中文边界直接连,拉丁词边界补空格。"""
    if not a:
        return b
    ca, cb = a[-1], b[0]
    if _is_cjk(ca) or _is_cjk(cb):
        return a + b
    if re.match(r"[\w)`\]}.%”’]", ca) and re.match(r"[\w(`\[{“]", cb):
        return a + " " + b
    return a + b


# 中英文间距修整:只处理散文(掩码行内代码 span),保留括号紧贴与特定符号
_SPAN_RE = re.compile(r"`[^`]*`")
_ADJ_RE = re.compile(
    "([\u4e00-\u9fff])([A-Za-z0-9`\u2264\u2265\u00b1\u00d7])"   # 中文 + 拉丁
    "|([A-Za-z0-9`])([\u4e00-\u9fff])"                          # 拉丁 + 中文
)
_KEEP_TIGHT = {"M线性"}
_SENTINEL = "\x00"


def fix_cjk_latin_spacing(line: str) -> str:
    """行内:掩码 `code span` 后,中英文直连处补一个空格(括号/标点/例外不动)。"""
    for token in _KEEP_TIGHT:
        line = line.replace(token, token.replace("线性", "\x01线性"))
    spans = _SPAN_RE.findall(line)
    masked = _SPAN_RE.sub(_SENTINEL, line)

    def _sub(m: re.Match) -> str:
        a, b = m.group(1) or m.group(3), m.group(2) or m.group(4)
        return f"{a} {b}"

    masked = _ADJ_RE.sub(_sub, masked)
    # 代码 span 边界:哨兵与中文直连处也补空格
    masked = re.sub(f"{_SENTINEL}([\u4e00-\u9fff])", f"{_SENTINEL} \\1", masked)
    masked = re.sub(f"([\u4e00-\u9fff]){ _SENTINEL}", f"\\1 {_SENTINEL}", masked)
    for span in spans:
        masked = masked.replace(_SENTINEL, span, 1)
    for token in _KEEP_TIGHT:
        masked = masked.replace(token.replace("线性", "\x01线性"), token)
    return masked


LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def reflow(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    # YAML front matter
    if lines and lines[0].strip() == "---":
        out.append(lines[0])
        i = 1
        while i < len(lines):
            out.append(lines[i])
            if lines[i].strip() == "---":
                i += 1
                break
            i += 1
    in_fence = False
    while i < len(lines):
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            i += 1
            continue
        if in_fence or not ln.strip() or ln.lstrip().startswith(("#", "|")):
            out.append(ln)
            i += 1
            continue
        ln = fix_cjk_latin_spacing(ln)
        # 列表项(含缩进续行)合并
        if LIST_RE.match(ln):
            item = ln.rstrip()
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if (not nxt.strip() or LIST_RE.match(nxt)
                        or nxt.lstrip().startswith(("#", "|", "```"))):
                    break
                if nxt[:1] in (" ", "\t") and nxt.strip():
                    item = _join(item.rstrip(), nxt.strip())
                    i += 1
                else:
                    break
            out.append(fix_cjk_latin_spacing(item))
            continue
        # 散文段落合并
        para = ln.rstrip()
        ended_hard = para.endswith("  ")
        i += 1
        while not ended_hard and i < len(lines):
            nxt = lines[i]
            if (not nxt.strip() or LIST_RE.match(nxt)
                    or nxt.lstrip().startswith(("#", "|", "```"))):
                break
            para = _join(para, nxt.strip())
            ended_hard = para.endswith("  ")
            i += 1
        para = fix_cjk_latin_spacing(para)
        out.append(para)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        p = Path(arg)
        p.write_text(reflow(p.read_text(encoding="utf-8")), encoding="utf-8")
        print(f"reflowed {p}")
