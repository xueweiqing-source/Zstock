"""指标参数注册表：技术指标（technical）与分析规则（rule）的定义、默认值与校验

PRD §8.1 指标管理的**单一参数定义源**：
- `DEFAULT_TECH`：技术指标参数。默认值与改造前 `indicators.py` 的硬编码逐一对应，
  保证默认版本下行为完全不变。
- 规则（43 项阈值）复用 `config.DEFAULT_RULES`，本模块只补充元数据与校验。
- `validate_params(kind, params)`：类型 / 区间 / 权重和=1 / 阈值单调性 / 分档单调性。
  Web 保存、回滚、验收脚本共用同一套校验，不允许旁路。

设计约定：
- 每个参数带 `label / group / min / max / step / impact`，前端据此生成表单与影响提示，
  不在前端重复维护一份参数表（两份定义必然漂移）。
- `ma_periods` 是列表参数：输出键 `ma{p}` 动态生成，消费方（analysis）按周期取值。
- 纯函数、零 DB 依赖：pipeline / worker / 验收脚本都能离线调用。
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Tuple

import config as C

KINDS = ("technical", "rule")

# ============================================================
# 技术指标参数（默认值 = 改造前 indicators.py 硬编码值）
# ============================================================

DEFAULT_TECH: Dict[str, Any] = {
    "ma_periods": [5, 10, 20, 60, 120, 250],
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_signal": 9,
    "rsi_period": 14,
    "kdj_n": 9,
    "kdj_m1": 3,
    "kdj_m2": 3,
    "vol_short": 5,
    "vol_long": 20,
    "week52_win": 250,
}

# 元数据：key → (label, group, type, min, max, step, impact)
TECH_META: Dict[str, tuple] = {
    "ma_periods": ("均线周期列表", "均线", "int_list", 2, 250, 1,
                   "影响技术面均线趋势判断与 K 线均线叠加；回测 ma 策略的快慢线由任务参数单独指定"),
    "macd_fast": ("MACD 快线 EMA", "MACD", "int", 2, 100, 1,
                  "影响技术面 MACD 动能打分与 K 线 MACD 副图"),
    "macd_slow": ("MACD 慢线 EMA", "MACD", "int", 3, 200, 1,
                  "影响技术面 MACD 动能打分与 K 线 MACD 副图"),
    "macd_signal": ("MACD 信号线 DEA", "MACD", "int", 2, 100, 1,
                    "影响技术面 MACD 动能打分与 K 线 MACD 副图"),
    "rsi_period": ("RSI 周期", "RSI", "int", 2, 100, 1,
                   "影响技术面 RSI 超买超卖打分；回测 rsi 策略周期由任务参数单独指定（口径一致：Cutler 简单平均）"),
    "kdj_n": ("KDJ RSV 窗口", "KDJ", "int", 2, 100, 1, "影响 KDJ 副图与 K/D/J 数值"),
    "kdj_m1": ("KDJ K 平滑", "KDJ", "int", 1, 30, 1, "影响 KDJ 副图与 K/D/J 数值"),
    "kdj_m2": ("KDJ D 平滑", "KDJ", "int", 1, 30, 1, "影响 KDJ 副图与 K/D/J 数值"),
    "vol_short": ("量比短均量", "量能", "int", 1, 60, 1, "影响技术面量价配合打分"),
    "vol_long": ("量比长均量", "量能", "int", 2, 250, 1, "影响技术面量价配合打分"),
    "week52_win": ("52周窗口（交易日）", "位置", "int", 20, 500, 5,
                   "影响 52 周高低点与区间位置打分"),
}

# ============================================================
# 分析规则元数据（43 项，key 集合必须与 config.DEFAULT_RULES 完全一致）
# ============================================================

# key → (label, group, min, max, step)
RULE_META: Dict[str, tuple] = {
    # —— 三层权重与方向阈值 ——
    "w_fund": ("基本面权重 W1", "三层权重与方向", 0.0, 1.0, 0.05),
    "w_val": ("估值权重 W2", "三层权重与方向", 0.0, 1.0, 0.05),
    "w_tech": ("技术面权重 W3", "三层权重与方向", 0.0, 1.0, 0.05),
    "dir_bull": ("看涨阈值", "三层权重与方向", 0.0, 100.0, 1.0),
    "dir_bear": ("看跌阈值", "三层权重与方向", 0.0, 100.0, 1.0),
    # —— 基本面 ——
    "fund_revenue_bands": ("营收增速分档", "基本面", None, None, None),
    "fund_profit_bands": ("净利增速分档", "基本面", None, None, None),
    "fund_roe_bands": ("ROE 分档", "基本面", None, None, None),
    "fund_debt_ok": ("负债率低杠杆线 %", "基本面", 0.0, 100.0, 1.0),
    "fund_debt_mid": ("负债率中等线 %", "基本面", 0.0, 100.0, 1.0),
    "fund_cf_pos": ("现金流健康线", "基本面", -1.0, 1.0, 0.01),
    "fund_verdict_good": ("好公司阈值", "基本面", 0.0, 100.0, 1.0),
    "fund_verdict_mid": ("一般分界", "基本面", 0.0, 100.0, 1.0),
    # —— 估值 ——
    "val_pe_cheap": ("PE 低估线", "估值", 0.0, 1000.0, 1.0),
    "val_pe_fair": ("PE 合理上限", "估值", 0.0, 1000.0, 1.0),
    "val_pe_expensive": ("PE 偏贵上限", "估值", 0.0, 1000.0, 1.0),
    "val_pe_cheap_score": ("PE 低估加分", "估值", -100.0, 100.0, 1.0),
    "val_pe_fair_score": ("PE 合理加分", "估值", -100.0, 100.0, 1.0),
    "val_pe_exp_score": ("PE 偏贵加分", "估值", -100.0, 100.0, 1.0),
    "val_pe_high_score": ("PE 极高加分", "估值", -100.0, 100.0, 1.0),
    "val_pb_cheap": ("PB 破净线", "估值", 0.0, 100.0, 0.1),
    "val_pb_fair": ("PB 合理上限", "估值", 0.0, 100.0, 0.5),
    "val_pb_expensive": ("PB 偏贵上限", "估值", 0.0, 100.0, 0.5),
    "val_pos_low": ("52周低位 %", "估值", 0.0, 100.0, 1.0),
    "val_pos_high": ("52周高位 %", "估值", 0.0, 100.0, 1.0),
    "val_peg_good": ("PEG 合理", "估值", 0.0, 100.0, 0.1),
    "val_peg_fair": ("PEG 偏贵", "估值", 0.0, 100.0, 0.1),
    "val_verdict_cheap": ("低估判定阈值", "估值", 0.0, 100.0, 1.0),
    "val_verdict_mid": ("估值一般分界", "估值", 0.0, 100.0, 1.0),
    # —— 技术面 ——
    "tech_ma20_w": ("MA20 权重", "技术面", 0.0, 100.0, 1.0),
    "tech_ma60_w": ("MA60 权重", "技术面", 0.0, 100.0, 1.0),
    "tech_ma120_w": ("MA120 权重", "技术面", 0.0, 100.0, 1.0),
    "tech_macd_w": ("MACD 权重", "技术面", 0.0, 100.0, 1.0),
    "tech_rsi_overbought": ("RSI 超买", "技术面", 50.0, 100.0, 1.0),
    "tech_rsi_oversold": ("RSI 超卖", "技术面", 0.0, 50.0, 1.0),
    "tech_vol_confirm": ("放量比", "技术面", 0.1, 10.0, 0.1),
    "tech_pos_low": ("52周低位阈值 %", "技术面", 0.0, 100.0, 1.0),
    "tech_verdict_bull": ("偏多阈值", "技术面", 0.0, 100.0, 1.0),
    "tech_verdict_mid": ("震荡分界", "技术面", 0.0, 100.0, 1.0),
    # —— 大盘 ——
    "breadth_healthy": ("广度健康 %", "大盘", 0.0, 100.0, 1.0),
    "breadth_weak": ("广度弱势 %", "大盘", 0.0, 100.0, 1.0),
    "breadth_soft": ("广度偏软 %", "大盘", 0.0, 100.0, 1.0),
    # —— 回测 ——
    "backtest_flat_pct": ("回测震荡阈值 %", "回测", 0.0, 100.0, 0.1),
}

# 分档参数（bands）：[[阈值, 加分], ...]，阈值必须严格降序（analysis._band 从高到低匹配）
BAND_KEYS = ("fund_revenue_bands", "fund_profit_bands", "fund_roe_bands")

# 阈值单调性约束：(大值 key, 小值 key, 说明)
RULE_MONO_PAIRS: Tuple[Tuple[str, str, str], ...] = (
    ("dir_bull", "dir_bear", "看涨阈值必须高于看跌阈值"),
    ("fund_debt_mid", "fund_debt_ok", "负债率中等线必须高于低杠杆线"),
    ("fund_verdict_good", "fund_verdict_mid", "好公司阈值必须高于一般分界"),
    ("val_pe_fair", "val_pe_cheap", "PE 合理上限必须高于低估线"),
    ("val_pe_expensive", "val_pe_fair", "PE 偏贵上限必须高于合理上限"),
    ("val_pb_fair", "val_pb_cheap", "PB 合理上限必须高于破净线"),
    ("val_pb_expensive", "val_pb_fair", "PB 偏贵上限必须高于合理上限"),
    ("val_pos_high", "val_pos_low", "52周高位必须高于低位"),
    ("val_peg_fair", "val_peg_good", "PEG 偏贵必须高于合理"),
    ("val_verdict_cheap", "val_verdict_mid", "低估判定阈值必须高于一般分界"),
    ("tech_rsi_overbought", "tech_rsi_oversold", "RSI 超买必须高于超卖"),
    ("tech_verdict_bull", "tech_verdict_mid", "偏多阈值必须高于震荡分界"),
    ("breadth_healthy", "breadth_weak", "广度健康线必须高于弱势线"),
)

# 模块加载即自检：元数据与默认值必须一一对应，防止后续改配置漏改元数据
assert set(RULE_META) == set(C.DEFAULT_RULES), "RULE_META 与 DEFAULT_RULES 键集合不一致"
assert set(TECH_META) == set(DEFAULT_TECH), "TECH_META 与 DEFAULT_TECH 键集合不一致"


def defaults(kind: str) -> Dict[str, Any]:
    if kind == "technical":
        return copy.deepcopy(DEFAULT_TECH)
    if kind == "rule":
        return copy.deepcopy(C.DEFAULT_RULES)
    raise ValueError(f"未知指标类别：{kind}（可选 {'/'.join(KINDS)}）")


def meta(kind: str) -> List[Dict[str, Any]]:
    """前端表单定义：按 group 聚类的参数元数据列表。"""
    out: List[Dict[str, Any]] = []
    if kind == "technical":
        for key, (label, group, typ, lo, hi, step, impact) in TECH_META.items():
            out.append({"key": key, "label": label, "group": group, "type": typ,
                        "min": lo, "max": hi, "step": step, "impact": impact,
                        "default": DEFAULT_TECH[key]})
    elif kind == "rule":
        for key, (label, group, lo, hi, step) in RULE_META.items():
            typ = "bands" if key in BAND_KEYS else "float"
            impact = "影响三层预测打分与方向判定" if group != "回测" else "影响预测对账的震荡判定"
            out.append({"key": key, "label": label, "group": group, "type": typ,
                        "min": lo, "max": hi, "step": step, "impact": impact,
                        "default": C.DEFAULT_RULES[key]})
    else:
        raise ValueError(f"未知指标类别：{kind}")
    return out


def _num(v: Any) -> float:
    """严格数字转换：bool / 字符串一律拒绝（防止 'true'、'12abc' 混进参数）。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("必须是数字")
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):   # nan / inf
        raise ValueError("不能是 NaN / Infinity")
    return f


def validate_params(kind: str, params: Any) -> Tuple[Dict[str, Any], List[str]]:
    """校验并规整参数，返回 `(normalized, errors)`。errors 非空即拒绝保存。

    - 未知 key 报错（防止拼写错误的参数静默丢失）
    - 缺失 key 用默认值补齐（部分保存语义：前端只传改动项也能过）
    - technical：类型 / 区间 / macd_fast<slow / vol_short<long / ma_periods 严格升序去重
    - rule：权重和=1（±1e-6）、阈值单调性、分档阈值严格降序
    """
    errors: List[str] = []
    if kind not in KINDS:
        return {}, [f"未知指标类别：{kind}（可选 {'/'.join(KINDS)}）"]
    if not isinstance(params, dict):
        return {}, ["params 必须是对象"]

    default = defaults(kind)
    unknown = sorted(set(params) - set(default))
    if unknown:
        errors.append(f"未知参数：{', '.join(unknown)}")
    p = copy.deepcopy(default)
    p.update({k: v for k, v in params.items() if k in default})

    if kind == "technical":
        for key, (label, _g, typ, lo, hi, _s, _i) in TECH_META.items():
            v = p.get(key)
            if typ == "int_list":
                if not isinstance(v, list) or not v or len(v) > 8:
                    errors.append(f"{label}：需为 1-8 个周期的数组")
                    continue
                try:
                    ints = [int(_num(x)) for x in v]
                except ValueError as e:
                    errors.append(f"{label}：{e}")
                    continue
                if any(not (lo <= x <= hi) for x in ints):
                    errors.append(f"{label}：每个周期需在 {lo}-{hi}")
                if len(set(ints)) != len(ints) or ints != sorted(ints):
                    errors.append(f"{label}：周期必须严格升序且不重复")
                p[key] = ints
            else:
                try:
                    f = _num(v)
                except ValueError as e:
                    errors.append(f"{label}：{e}")
                    continue
                if not (lo <= f <= hi):
                    errors.append(f"{label}：需在 {lo}-{hi}")
                if typ == "int" and f != int(f):
                    errors.append(f"{label}：必须是整数")
                p[key] = int(f) if typ == "int" else f
        if not errors:
            if p["macd_fast"] >= p["macd_slow"]:
                errors.append("MACD 快线必须小于慢线")
            if p["vol_short"] >= p["vol_long"]:
                errors.append("量比短均量必须小于长均量")
        return p, errors

    # ---- rule ----
    for key, (label, _g, lo, hi, _s) in RULE_META.items():
        v = p.get(key)
        if key in BAND_KEYS:
            if not isinstance(v, list) or len(v) < 2:
                errors.append(f"{label}：需为至少 2 档的 [[阈值,加分],...] 数组")
                continue
            ok = True
            rows = []
            for row in v:
                if not isinstance(row, (list, tuple)) or len(row) != 2:
                    errors.append(f"{label}：每档必须是 [阈值, 加分] 两元素")
                    ok = False
                    break
                try:
                    th, pt = _num(row[0]), _num(row[1])
                except ValueError as e:
                    errors.append(f"{label}：{e}")
                    ok = False
                    break
                if not (-1000 <= th <= 1000) or not (-100 <= pt <= 100):
                    errors.append(f"{label}：阈值需在 -1000~1000、加分需在 -100~100")
                    ok = False
                    break
                rows.append([th, pt])
            if ok:
                ths = [r[0] for r in rows]
                if any(ths[i] <= ths[i + 1] for i in range(len(ths) - 1)):
                    errors.append(f"{label}：阈值必须严格降序（从高到低匹配）")
                else:
                    p[key] = rows
            continue
        try:
            f = _num(v)
        except ValueError as e:
            errors.append(f"{label}：{e}")
            continue
        if lo is not None and not (lo <= f <= hi):
            errors.append(f"{label}：需在 {lo}-{hi}")
        p[key] = f

    if not errors:
        wsum = p["w_fund"] + p["w_val"] + p["w_tech"]
        if abs(wsum - 1.0) > 1e-6:
            errors.append(f"三层权重和必须为 1（当前 {wsum:.4f}）")
        for big, small, msg in RULE_MONO_PAIRS:
            if p[big] <= p[small]:
                errors.append(f"{msg}（{RULE_META[big][0]}={p[big]:g} ≤ {RULE_META[small][0]}={p[small]:g}）")
    return p, errors


def merge_active(kind: str, active_params: Dict[str, Any] | None) -> Dict[str, Any]:
    """把库内生效版本合并到默认值上（缺 key 补默认，容忍历史版本字段不全）。"""
    out = defaults(kind)
    if isinstance(active_params, dict):
        out.update({k: v for k, v in active_params.items() if k in out})
    return out