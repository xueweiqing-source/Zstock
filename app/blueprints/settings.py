"""配置管理 API：规则阈值 + LLM 配置 + 系统配置

2.0 已落地（PRD §8.1 / §9）：
- 43 项规则阈值的权威源是 indicator_versions（rule 组），完整编辑/版本/回滚
  入口在「回测管理 → 指标管理」（/api/indicators）。
- 本文件的 rules 读写经 config.load_rules/save_rules 间接走库：
  保存 = 生成新版本并激活（带校验），不再是无校验的文件覆盖。
- 系统配置（§9.2）：GET/POST /api/settings/system。可写项全部真实生效
  （刷新间隔下发前端 / 新闻调度现读 / 保留策略清理 / 数据源开关短路 provider）；
  cron 类时间由宿主机 crontab 管理，只作只读信息展示，不做假可写。
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

import config as C
import db as D
import llm as L
from app.security import csrf_required, login_required

bp = Blueprint("settings", __name__)


@bp.route("/api/settings", methods=["GET"])
@login_required
def api_settings_get():
    rules = C.load_rules()
    llm = C.load_llm_config()
    masked = dict(llm)
    key = masked.get("api_key") or ""
    masked["api_key_set"] = bool(key)
    masked["api_key"] = (key[:8] + "…" + "*" * min(8, max(0, len(key) - 12))) if len(key) > 12 else ("已配置" if key else "")
    return jsonify({"rules": rules, "llm": masked, "defaults": C.DEFAULT_RULES})


@bp.route("/api/settings", methods=["POST"])
@login_required
@csrf_required
def api_settings_save():
    data = request.get_json(silent=True) or {}
    action = data.get("action", "save")

    if action == "reset_rules":
        try:
            rules = C.reset_rules()
        except Exception as e:  # noqa: BLE001
            return jsonify({"error": "reset_failed", "message": str(e)}), 500
        return jsonify({"ok": True, "reset": True, "rules": rules})

    if action == "test_llm":
        cur = C.load_llm_config()
        cfg = {
            "enabled": True,
            "api_base": (data.get("llm_api_base") or "").strip(),
            "api_key": data.get("llm_api_key") or cur.get("api_key") or "",
            "model": (data.get("llm_model") or "").strip() or "deepseek-chat",
        }
        ok, msg, dur = _test_llm_connection(cfg)
        # 连通性测试也留痕，但 kind 独立，不混进研判成功率（§9.1）
        if cfg.get("api_base") and cfg.get("api_key"):
            try:
                D.log_llm_call(kind="connectivity_test", model=cfg.get("model") or "",
                               ok=ok, used=ok, duration_sec=dur,
                               error="" if ok else msg)
            except Exception:  # noqa: BLE001
                pass      # 统计写不进去不该让连通性测试结果失真
        return jsonify({"ok": ok, "message": msg})

    rules_in = data.get("rules") or {}
    if rules_in:
        rules = C.load_rules()
        for k, v in rules_in.items():
            if k in C.DEFAULT_RULES:
                rules[k] = v
        try:
            C.save_rules(rules)     # 校验失败抛 ValueError → 422，具体原因透给前端
        except ValueError as e:
            return jsonify({"error": "validation_failed", "message": str(e)}), 422
        except Exception as e:  # noqa: BLE001
            return jsonify({"error": "save_failed", "message": str(e)}), 500

    llm_in = data.get("llm")
    if isinstance(llm_in, dict):
        cur = C.load_llm_config()
        new_key = llm_in.get("api_key") or cur.get("api_key") or ""
        C.save_llm_config({
            "enabled": bool(llm_in.get("enabled")),
            "api_base": (llm_in.get("api_base") or "").strip(),
            "api_key": new_key,
            "model": (llm_in.get("model") or "").strip() or "deepseek-chat",
        })
    return jsonify({"ok": True, "rules": C.load_rules()})


# ============================================================
# LLM 调用统计（PRD §9.1）
# ============================================================

@bp.route("/api/settings/llm/stats", methods=["GET"])
@login_required
def api_llm_stats():
    """最近调用时间 / 成功率 / 平均耗时 —— 判断 LLM 是否值得开。

    统计全部来自 llm_calls 落库记录，**没有任何估算或补数**：
    没调用过就是 total=0、success_rate=None，前端显示「暂无调用记录」。
    """
    try:
        days = int(request.args.get("days", "30"))
    except (TypeError, ValueError):
        days = 30
    days = max(0, min(days, 365))
    stats = D.llm_call_stats(days)
    cfg = C.load_llm_config()
    enabled = L.llm_enabled()
    if enabled:
        state, note = "enabled", "已启用：流水线大盘研判会尝试调用 LLM，失败自动降级为规则叙事"
    elif not cfg.get("enabled"):
        state, note = "disabled", "开关未打开：全部走确定性规则叙事"
    else:
        state, note = "incomplete", "开关已开但 API Base / API Key 不全：实际仍走规则叙事"
    return jsonify({
        **stats,
        "state": state,
        "state_note": note,
        "model": cfg.get("model") or "",
        "fallback_note": "未配置或调用失败时自动降级为确定性规则叙事，"
                         "报告与首页均标注本期真实引擎来源。",
    })


# ============================================================
# 系统配置（PRD §9.2）
# ============================================================

@bp.route("/api/settings/system", methods=["GET"])
@login_required
def api_system_get():
    cfg = C.load_system_config()
    return jsonify({
        "system": cfg,
        "defaults": C.DEFAULT_SYSTEM,
        "limits": {k: list(v) for k, v in C.SYSTEM_LIMITS.items()},
        # 2.0 整改 P0-2：调度已迁入 worker 进程内 → 这里的时刻就是真实生效值，可改
        "schedules": C.schedule_info(cfg),
        "schedule_note": "定时任务由 worker 内置调度执行（容器内，不再依赖宿主机 crontab）。"
                         "修改时刻保存后下一轮检查即生效，无需重启；"
                         "总开关关闭后只有「任务状态」页的手动触发会执行。",
    })


@bp.route("/api/settings/system", methods=["POST"])
@login_required
@csrf_required
def api_system_save():
    data = request.get_json(silent=True) or {}
    try:
        cfg = C.save_system_config(data)
    except ValueError as e:
        return jsonify({"error": "validation_failed", "message": str(e),
                        "errors": C.validate_system_config(data)}), 422
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": "save_failed", "message": str(e)}), 500
    return jsonify({"ok": True, "system": cfg,
                    "message": "系统配置已保存（刷新间隔/新闻调度/源开关即时生效，无需重启）"})


def _test_llm_connection(cfg: dict):
    """返回 (ok, message, duration_sec)。未填参数时耗时为 None（没真发请求）。"""
    if not cfg.get("api_base") or not cfg.get("api_key"):
        return False, "未填写 API Base 或 API Key，无法测试", None
    import time
    t0 = time.perf_counter()
    try:
        import requests
        resp = requests.post(
            f"{cfg['api_base'].rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {cfg['api_key']}",
                     "Content-Type": "application/json"},
            json={"model": cfg.get("model") or "deepseek-chat",
                  "messages": [{"role": "user", "content": "ping"}],
                  "max_tokens": 5},
            timeout=30,
        )
        dur = time.perf_counter() - t0
        if resp.status_code == 200:
            model = (resp.json().get("model") or cfg.get("model"))
            return True, f"LLM 连接成功（{model}，耗时 {dur:.2f}s）", dur
        return False, f"LLM 返回错误：HTTP {resp.status_code} — {resp.text[:160]}", dur
    except Exception as e:  # noqa: BLE001
        return False, f"LLM 连接失败：{e}", time.perf_counter() - t0
