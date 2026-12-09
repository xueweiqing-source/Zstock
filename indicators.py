"""技术指标：MA / MACD / RSI / KDJ（输入为升序日线列表）

参数化（PRD §8.1 指标管理）：
- 底层函数（ma/macd/rsi/kdj…）保持显式参数签名，默认值 = 行业常用口径；
- `compute_all` / `compute_series` 接受可选 `tech_params`（indicator_versions
  technical 组的参数快照）。**不传时读库内 active 版本**（无库回落默认值），
  传了就用传入值——回测执行器据此保证"用创建时冻结的快照跑"，不受后续改参影响。
- 口径一致性硬约束：rsi_series(v,p)[-1] == rsi(v,p)（Cutler 简单平均），
  kdj 委托 kdj_series。参数化只改周期，不改口径。
"""
from __future__ import annotations

from typing import Dict, List, Optional


def resolve_params(tech_params: Optional[Dict] = None) -> Dict:
    """取生效技术指标参数：显式传入 > 库 active 版本 > DEFAULT_TECH。

    库不可达时静默回落默认（离线脚本/测试不依赖 MySQL）。
    结果一定含全部键（merge_active 补齐），消费方不必 .get 兜底。
    """
    import indicator_params as IP
    if isinstance(tech_params, dict) and tech_params:
        return IP.merge_active("technical", tech_params)
    try:
        import db as _db
        active = _db.get_active_indicator("technical")
        if active and isinstance(active.get("params"), dict):
            return IP.merge_active("technical", active["params"])
    except Exception:  # noqa: BLE001  无库/连接失败 → 默认值
        pass
    return IP.defaults("technical")


def _closes(klines: List[dict]) -> List[float]:
    return [k["close"] for k in klines]


def ma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def ma_series(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i >= period:
            acc -= values[i - period]
            out.append(acc / period)
        elif i == period - 1:
            out.append(acc / period)
        else:
            out.append(None)
    return out


def macd(values: List[float], fast: int = 12, slow: int = 26, signal: int = 9):
    """返回 (dif_list, dea_list, hist_list)，与国内口径一致（EMA12/26，DEA=EMA9(DIF)）"""
    n = len(values)
    if n < slow + signal:
        return [], [], []

    def ema_series(vals, period):
        k = 2.0 / (period + 1)
        emas = [vals[0]]
        for v in vals[1:]:
            emas.append(v * k + emas[-1] * (1 - k))
        return emas

    ema_fast = ema_series(values, fast)
    ema_slow = ema_series(values, slow)
    dif = [a - b for a, b in zip(ema_fast, ema_slow)]
    dea = ema_series(dif, signal)
    hist = [2 * (d - e) for d, e in zip(dif, dea)]
    return dif, dea, hist


def rsi(values: List[float], period: int = 14) -> Optional[float]:
    if len(values) < period + 1:
        return None
    gains, losses = 0.0, 0.0
    for i in range(-period, 0):
        diff = values[i] - values[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    if losses == 0:
        return 100.0
    rs = (gains / period) / (losses / period)
    return 100.0 - 100.0 / (1.0 + rs)


def rsi_series(values: List[float], period: int = 14) -> List[Optional[float]]:
    """RSI 序列（简单平均/Cutler 口径，与 rsi() 逐位一致：rsi_series(v,p)[-1] == rsi(v,p)）。

    返回与 values 等长；下标 < period 处为 None（样本不足）。
    注：与 ta-lib 的 Wilder 平滑口径数值不同，项目内统一用本口径，保证
    分析打分（rsi）与回测信号（rsi_series）可比。
    """
    n = len(values)
    out: List[Optional[float]] = [None] * n
    if n < period + 1:
        return out
    diffs = [values[i] - values[i - 1] for i in range(1, n)]   # diffs[j] 对应 values[j+1]-values[j]
    for i in range(period, n):
        gains, losses = 0.0, 0.0
        for j in range(i - period, i):
            d = diffs[j]
            if d >= 0:
                gains += d
            else:
                losses -= d
        if losses == 0:
            out[i] = 100.0
        else:
            out[i] = 100.0 - 100.0 / (1.0 + gains / losses)
    return out


def kdj_series(klines: List[dict], n: int = 9, m1: int = 3, m2: int = 3):
    """KDJ 序列版，国内常用 RSV→SMA 平滑口径。

    返回 (k_list, d_list, j_list)，与 klines 等长；下标 < n-1 处为 None。
    """
    length = len(klines)
    ks: List[Optional[float]] = [None] * length
    ds: List[Optional[float]] = [None] * length
    js: List[Optional[float]] = [None] * length
    if length < n:
        return ks, ds, js
    k, d = 50.0, 50.0
    for i in range(n - 1, length):
        window = klines[i - n + 1:i + 1]
        hh = max(x["high"] for x in window)
        ll = min(x["low"] for x in window)
        rsv = (klines[i]["close"] - ll) / (hh - ll) * 100 if hh > ll else 50.0
        k = (m1 - 1) / m1 * k + 1 / m1 * rsv
        d = (m2 - 1) / m2 * d + 1 / m2 * k
        ks[i], ds[i] = k, d
        js[i] = 3 * k - 2 * d
    return ks, ds, js


def kdj(klines: List[dict], n: int = 9, m1: int = 3, m2: int = 3):
    """返回 (K, D, J) 最新值（委托 kdj_series，保证序列/标量口径一致）"""
    ks, ds, js = kdj_series(klines, n, m1, m2)
    if not ks or ks[-1] is None:
        return None, None, None
    return round(ks[-1], 2), round(ds[-1], 2), round(js[-1], 2)


def compute_all(klines: List[dict], tech_params: Optional[Dict] = None) -> Dict:
    """一次性计算技术指标包。

    输出键：固定语义键 `rsi14`（RSI 值，周期可配但键名保持兼容）+
    动态均线键 `ma{p}`（p 来自 ma_periods，默认 5/10/20/60/120/250）。
    tech_params 缺省时读库 active 版本（见 resolve_params）。
    """
    if not klines:
        return {}
    P = resolve_params(tech_params)
    closes = _closes(klines)
    price = closes[-1]
    out: Dict = {
        "price": price,
        "date": klines[-1]["date"],
        "rsi14": rsi(closes, P["rsi_period"]),
    }
    for p in P["ma_periods"]:
        out[f"ma{p}"] = ma(closes, p)
    dif, dea, hist = macd(closes, P["macd_fast"], P["macd_slow"], P["macd_signal"])
    if hist:
        out["macd_dif"] = round(dif[-1], 4)
        out["macd_dea"] = round(dea[-1], 4)
        out["macd_hist"] = round(hist[-1], 4)
    else:
        out["macd_dif"] = out["macd_dea"] = out["macd_hist"] = None

    k, d, j = kdj(klines, P["kdj_n"], P["kdj_m1"], P["kdj_m2"])
    out["kdj_k"], out["kdj_d"], out["kdj_j"] = k, d, j

    # 52 周（默认约 250 交易日）区间位置，收盘口径
    w52 = P["week52_win"]
    win = closes[-w52:] if len(closes) >= w52 else closes
    hi, lo = max(win), min(win)
    out["high_52w"] = hi
    out["low_52w"] = lo
    out["pos_52w"] = round((price - lo) / (hi - lo) * 100, 1) if hi > lo else 50.0

    # 量能：短均量 vs 长均量（默认 5/20 日）
    vs, vl = P["vol_short"], P["vol_long"]
    vols = [k["volume"] for k in klines]
    v5 = sum(vols[-vs:]) / vs if len(vols) >= vs else None
    v20 = sum(vols[-vl:]) / vl if len(vols) >= vl else None
    out["vol_ratio"] = round(v5 / v20, 2) if (v5 and v20 and v20 > 0) else None

    # 近 5 / 20 日涨幅（用原始收盘价重算）
    if len(closes) >= 6:
        out["chg_5d"] = round((closes[-1] / closes[-6] - 1) * 100, 2)
    if len(closes) >= 21:
        out["chg_20d"] = round((closes[-1] / closes[-21] - 1) * 100, 2)

    return out


def compute_series(klines: List[dict], tech_params: Optional[Dict] = None) -> Dict[str, list]:
    """序列版指标包：与 klines 等长的对齐序列（样本不足处置 None），供回测/因子研究。

    键：date / open / high / low / close / volume / ma{p}（每个配置周期一条）/
        rsi14 / dif / dea / hist / k / d / j。
    与 compute_all 同口径同参数源：rsi 为简单平均（Cutler），KDJ 为 RSV→SMA 平滑，
    MACD 周期可配（默认 EMA12/26 + DEA9）。标量用途请继续用 compute_all。
    """
    if not klines:
        return {}
    P = resolve_params(tech_params)
    n = len(klines)
    closes = _closes(klines)
    ks, ds, js = kdj_series(klines, P["kdj_n"], P["kdj_m1"], P["kdj_m2"])
    dif, dea, hist = macd(closes, P["macd_fast"], P["macd_slow"], P["macd_signal"])

    def _pad(seq: List[float]) -> List[Optional[float]]:
        return [None] * (n - len(seq)) + list(seq)

    out = {
        "date": [k["date"] for k in klines],
        "open": [k["open"] for k in klines],
        "high": [k["high"] for k in klines],
        "low": [k["low"] for k in klines],
        "close": closes,
        "volume": [k.get("volume") for k in klines],
        "rsi14": rsi_series(closes, P["rsi_period"]),
        "dif": _pad(dif), "dea": _pad(dea), "hist": _pad(hist),
        "k": ks, "d": ds, "j": js,
    }
    for p in P["ma_periods"]:
        out[f"ma{p}"] = ma_series(closes, p)
    return out
