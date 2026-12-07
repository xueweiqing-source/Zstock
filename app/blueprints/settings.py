"""配置管理 API：规则阈值 + LLM 配置

2.0 改造点（PRD §8.1 / §9）：
- 43 项规则阈值将移入「回测管理 → 指标管理」，与 indicator_versions 版本快照打通
- 本文件届时改为读写 indicator_versions 表
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

import config as C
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
        rules = C.reset_rules()
        return jsonify({"ok": True, "reset": True, "rules": rules})

    if action == "test_llm":
        cur = C.load_llm_config()
        cfg = {
            "enabled": True,
            "api_base": (data.get("llm_api_base") or "").strip(),
            "api_key": data.get("llm_api_key") or cur.get("api_key") or "",
            "model": (data.get("llm_model") or "").strip() or "deepseek-chat",
        }
        ok, msg = _test_llm_connection(cfg)
        return jsonify({"ok": ok, "message": msg})

    rules = C.load_rules()
    for k, v in (data.get("rules") or {}).items():
        if k in C.DEFAULT_RULES:
            rules[k] = v
    C.save_rules(rules)

    llm_in = data.get("llm") or {}
    cur = C.load_llm_config()
    new_key = llm_in.get("api_key") or cur.get("api_key") or ""
    C.save_llm_config({
        "enabled": bool(llm_in.get("enabled")),
        "api_base": (llm_in.get("api_base") or "").strip(),
        "api_key": new_key,
        "model": (llm_in.get("model") or "").strip() or "deepseek-chat",
    })
    return jsonify({"ok": True, "rules": C.load_rules()})


def _test_llm_connection(cfg: dict):
    if not cfg.get("api_base") or not cfg.get("api_key"):
        return False, "未填写 API Base 或 API Key，无法测试"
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
        if resp.status_code == 200:
            model = (resp.json().get("model") or cfg.get("model"))
            return True, f"LLM 连接成功（{model}）"
        return False, f"LLM 返回错误：HTTP {resp.status_code} — {resp.text[:160]}"
    except Exception as e:  # noqa: BLE001
        return False, f"LLM 连接失败：{e}"
