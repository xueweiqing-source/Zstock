"""单只深度分析历史报告：随项目发布的凡人资本分析 HTML 报告（无脚本、无外链）

文件存放：`services/value_reports/`，命名约定 `代码_名称_日期.html`：
- 代码：`600519`（A股 6 位）/ `00700`（港股 5 位）/ `PDD`（美股字母）
- 多标的合集用 `-` 拼接：`000333-000651-600690_美的格力海尔_20261210.html`
- 日期：`YYYYMMDD`

新增报告：把 HTML 按上述命名放进目录即可自动出现在「单只深度分析」列表，无需改代码；
四层结论摘要维护在同目录 `_layers.json`（键为文件名去扩展名，值为各层 [结论, 色调]）。
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

_DIR = Path(__file__).with_name("value_reports")
_LAYERS_FILE = _DIR / "_layers.json"

# 四层分析：key → 列表列标题
LAYER_TITLES = (
    ("fundamental", "第一层·基本面"),
    ("valuation", "第二层·估值"),
    ("technical", "第三层·技术面"),
    ("master", "第四层·大师视角"),
)

_NAME_RE = re.compile(r"^([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)_([^_]+)_(\d{8})$")
_A_RE = re.compile(r"^\d{6}$")
_HK_RE = re.compile(r"^\d{5}$")
_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S | re.I)

MARKETS = {"a": "A股", "hk": "港股", "us": "美股"}

# 文件名推断不出的个别标注（ANT 为非上市公司的简称，不是美股代码）
_OVERRIDES = {
    "ANT_Anthropic_20261119": {"code_label": "—", "unlisted": True},
}


def _read_title(path: Path) -> str:
    try:
        with path.open(encoding="utf-8") as f:
            head = f.read(4096)
        m = _TITLE_RE.search(head)
        return html.unescape(m.group(1)).strip() if m else ""
    except OSError:
        return ""


def _load_layers() -> dict:
    try:
        with _LAYERS_FILE.open(encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _parse_layers(path: Path, layers_map: dict) -> list[dict]:
    entry = layers_map.get(path.stem) or {}
    out = []
    for key, title in LAYER_TITLES:
        raw = entry.get(key)
        text, tone = "", "neutral"
        if isinstance(raw, (list, tuple)) and raw:
            text = str(raw[0] or "").strip()
            if len(raw) > 1 and raw[1] in ("good", "warn", "bad", "neutral"):
                tone = raw[1]
        out.append({"key": key, "title": title, "text": text, "tone": tone})
    return out


def _parse(path: Path, layers_map: dict) -> dict | None:
    m = _NAME_RE.match(path.stem)
    if not m:
        return None
    code_part, name, ymd = m.groups()
    codes = code_part.split("-")
    if all(_A_RE.match(c) for c in codes):
        market = "a"
    elif all(_HK_RE.match(c) for c in codes):
        market = "hk"
    else:
        market = "us"
    item = {
        "id": path.stem,
        "file": path.name,
        "codes": codes,
        "code_label": " / ".join(codes),
        "name": name,
        "market": market,
        "market_label": MARKETS[market],
        "date": f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}",
        "title": _read_title(path),
        "size_kb": round(path.stat().st_size / 1024),
        "multi": len(codes) > 1,
        "unlisted": False,
        "layers": _parse_layers(path, layers_map),
    }
    item.update(_OVERRIDES.get(path.stem, {}))
    return item


def _scan() -> list[tuple[Path, dict]]:
    if not _DIR.is_dir():
        return []
    layers_map = _load_layers()
    out = []
    for path in _DIR.glob("*.html"):
        item = _parse(path, layers_map)
        if item:
            out.append((path, item))
    return out


def list_reports() -> list[dict]:
    items = [item for _, item in _scan()]
    items.sort(key=lambda x: (x["date"], x["id"]), reverse=True)
    return items


def read_report(report_id: str) -> str | None:
    for path, item in _scan():
        if item["id"] == report_id:
            return path.read_text(encoding="utf-8")
    return None
