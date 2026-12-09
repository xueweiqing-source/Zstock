"""汉字 → 拼音首字母（零依赖）

PRD §6.3.2 要求股票池支持「代码 / 名称 / 拼音首字母」搜索，而输入 `贵州茅台`
要能用 `GZMT` 命中。引入 `pypinyin` 只为这一个功能不值（多一个依赖 + 词库 10MB + 
容器重建），所以用经典的 **GB2312 区位码分段** 实现。

原理：GB2312 一级汉字按拼音排序存放，因此可以用 23 个"边界字"的 GBK 编码把
6763 个常用汉字切成 23 段，每段落在一个声母区间。落在哪段就取哪段的首字母。

准确性边界（**如实说明，不夸大**）：
- 一级汉字（3755 个，覆盖日常用字 99% 以上）准确率接近 100%
- 二级汉字（次常用）与生僻字可能落到相邻段，**多音字按 GB2312 排序的读音取**，
  不结合词义（例如「长」在「长安」与「成长」里都取 C）
- 非汉字（英文、数字、符号）原样保留并大写

对股票名这类专有名词，实际影响极小：即便个别字首字母偏一位，搜索仍走名称
`LIKE` 兜底，拼音只影响"能不能用首字母命中"，不影响搜得到。
"""
from __future__ import annotations

# 23 个边界字，对应 GB2312 一级汉字按拼音排序的段落起点（拼音无 I / U / V）
_BOUNDARY_CHARS = "啊芭擦搭蛾发噶哈击喀垃妈拿哦啪期然撒塌挖昔压匝"
_BOUNDARY_LETTERS = "ABCDEFGHJKLMNOPQRSTWXYZ"
def _gbk_code(ch: str) -> int:
    raw = ch.encode("gbk")
    return raw[0] * 256 + raw[1]


_BOUNDS = tuple(_gbk_code(ch) for ch in _BOUNDARY_CHARS)

assert len(_BOUNDS) == len(_BOUNDARY_LETTERS), "边界字与字母必须一一对应"


def first_letter(ch: str) -> str:
    """单个字符的拼音首字母。非汉字返回原字符（大写）。"""
    if not ch:
        return ""
    if ch.isascii():
        return ch.upper()
    try:
        raw = ch.encode("gbk")
    except UnicodeEncodeError:
        # GBK 编不出来（生僻字 / 扩展区）→ 不给猜测值
        return ""
    if len(raw) != 2:
        return ""
    code = raw[0] * 256 + raw[1]
    if code < _BOUNDS[0]:
        return ""
    letter = ""
    for bound, alpha in zip(_BOUNDS, _BOUNDARY_LETTERS):
        if code >= bound:
            letter = alpha
        else:
            break
    return letter


def is_cjk(ch: str) -> bool:
    """是否汉字（基本区 + 扩展 A）。GBK 都编不出来的扩展 B 区也算汉字。"""
    if not ch:
        return False
    o = ord(ch)
    return (0x4E00 <= o <= 0x9FFF) or (0x3400 <= o <= 0x4DBF) or o > 0xFFFF


def initials(text: str, keep_non_cjk: bool = True) -> str:
    """整串的拼音首字母（大写）。

    keep_non_cjk=False 时丢掉非汉字字符（用于纯拼音键）；默认保留，
    这样「TCL科技」→「TCLKJ」、「*ST海航」→「*STHH」仍可被含符号的输入命中。
    """
    out = []
    for ch in (text or ""):
        if ch.isspace():
            continue
        if not is_cjk(ch):
            if keep_non_cjk:
                out.append(ch.upper())
            continue
        letter = first_letter(ch)
        if letter:
            out.append(letter)
    return "".join(out)


def pinyin_key(text: str) -> str:
    """只保留汉字首字母的紧凑键（查询时与 stock_master.name_pinyin 比对）"""
    return initials(text, keep_non_cjk=False)
