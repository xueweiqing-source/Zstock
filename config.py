"""stock-forecast 配置中心

含：路径 / 鉴权 / 抓取参数 / 分析规则（可由 Web 配置页调整，落盘 JSON）
"""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = DATA_DIR / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# 全站统一按北京时间记时（交易日守卫、消息窗口、落库时间戳都以它为准）
BJ_TZ = "Asia/Shanghai"


def now_bj() -> datetime:
    """当前北京时间（naive）。

    **不要用 `datetime.now()` 取业务时间**：容器默认时区是 UTC，两者差 8 小时，
    会让「目标日是否已收盘」这类判断集体错位（例如 BJ 22:00 跑批被判成 BJ 14:00，
    港股 13:00-16:00 仍在盘中 → 港股的预测永远不会结算）。
    naive 是为了与既有落库字符串格式（`%Y-%m-%d %H:%M:%S`）保持一致。
    """
    return datetime.now(ZoneInfo(BJ_TZ)).replace(tzinfo=None)

# ---------- Web 鉴权 ----------
# 口令/密钥一律走环境变量，代码不落任何真实凭据。
# 生产用 /etc/stock-forecast.env（见 deploy/install.sh，权限 600）注入。
ADMIN_USER = os.environ.get("SF_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("SF_ADMIN_PASSWORD", "")
SECRET_KEY = os.environ.get("SF_SECRET_KEY", "")


def ensure_secret_key() -> str:
    """SECRET_KEY 未设置时生成随机值并持久化到 data/secret_key.txt（已 gitignore）"""
    global SECRET_KEY
    if SECRET_KEY:
        return SECRET_KEY
    key_file = DATA_DIR / "secret_key.txt"
    if key_file.exists():
        SECRET_KEY = key_file.read_text(encoding="utf-8").strip()
    if not SECRET_KEY:
        import secrets as _secrets
        SECRET_KEY = _secrets.token_hex(32)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        key_file.write_text(SECRET_KEY, encoding="utf-8")
        try:
            key_file.chmod(0o600)
        except OSError:
            pass
    return SECRET_KEY


def validate_security() -> None:
    """启动时的安全体检。

    2.0 起口令以**库内 `users` 表为权威**，`SF_ADMIN_PASSWORD` 只在首次建库时
    用于播种（`db.ensure_admin_user`）。所以这里**不再因为环境变量缺失就退出**——
    老部署升级上来、口令已在库里的场景下退出就等于把人锁在门外。

    真正的兜底在 `db.init_db()`：库空且环境变量也空时它记录 error 日志，
    此时登录一律失败并在响应里说明原因（见 app/blueprints/auth.py）。
    """
    import logging
    _log = logging.getLogger("config")
    if not ADMIN_PASSWORD:
        _log.info("未设置 SF_ADMIN_PASSWORD（库内已有账号时可忽略；"
                  "首次部署需设置一次以完成播种）")
    elif ADMIN_PASSWORD in ("CHANGE_ME", "changeme", "password"):
        _log.warning("SF_ADMIN_PASSWORD 仍是占位值，仅会在首次建库时用于播种，"
                     "请登录后通过「改密」接口换成真实口令")

SESSION_LIFETIME_HOURS = 8
LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCK_SECONDS = 900

# ---------- 抓取 ----------
HTTP_TIMEOUT = 15
HTTP_RETRIES = 3
HTTP_BACKOFF = 1.2
REQUEST_INTERVAL = 0.12
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
TOP_N_A = 100
TOP_N_HK = 100

# ---------- 熔断（PRD §11.2.3 坑 10）----------
# 东财 push2 是 IP 级限流：连续高频请求后整个域名被掐断（RemoteDisconnected），
# 且 1.x 的 HTTP_RETRIES=3 线性重试只会把封禁时间拉长。
# 熔断按 host 维度：连续失败达阈值即打开，冷却期内直接短路不再请求。
CB_FAIL_THRESHOLD = 5          # 连续失败多少次后打开熔断
CB_COOLDOWN_SECONDS = 120      # 熔断打开后冷却多久再放行探测
CB_HALF_OPEN_MAX = 1           # 冷却结束后允许几次试探请求

# ---------- 缓存（PRD §5.1 / §6.1.3）----------
# 5s 前端轮询不得叠加外网调用：后端 TTL 3s + singleflight 单飞。
QUOTE_CACHE_TTL = 3            # 行情/指数缓存秒数（交易时段）
QUOTE_CACHE_TTL_IDLE = 30      # 非交易时段降频缓存秒数

# ---------- 数据源标识 ----------
SRC_EASTMONEY = "东方财富"
SRC_THS = "同花顺"
SRC_TENCENT = "腾讯财经"
SRC_EM_NEWS = "东方财富7x24快讯"
SRC_GOOGLE_NEWS = "Google News"
SRC_CNBC = "CNBC"
SRC_INVESTING = "Investing.com"
SRC_BBC = "BBC Business"
SRC_FT = "Financial Times"

# ---------- 分析参数 ----------
KLINE_DAYS = 250
MA_SHORT, MA_MID, MA_LONG = 20, 60, 120
MA_YEAR = 250

# ---------- 免责声明（固定文案，禁止改写） ----------
DISCLAIMER = (
    "免责声明：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。"
    "市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，"
    "必要时咨询持牌专业机构。过往表现不预示未来收益。"
)

# ============================================================
# 分析规则（Web「规则与研判」页可改，落盘 data/rules_config.json）
# 默认值与首版代码一致，保证行为不变
# ============================================================

DEFAULT_RULES: dict = {
    # —— 三层权重与方向阈值 ——
    "w_fund": 0.35,
    "w_val": 0.30,
    "w_tech": 0.35,
    "dir_bull": 62.0,
    "dir_bear": 45.0,
    # —— 基本面 ——
    "fund_revenue_bands": [[20, 22], [5, 14], [0, 6], [-10, -6]],
    "fund_profit_bands": [[30, 22], [10, 14], [0, 6], [-1000, -10]],
    "fund_roe_bands": [[15, 22], [8, 14], [0, 6], [-1000, -10]],
    "fund_debt_ok": 50.0,
    "fund_debt_mid": 70.0,
    "fund_cf_pos": 0.05,
    "fund_verdict_good": 68.0,
    "fund_verdict_mid": 42.0,
    # —— 估值 ——
    "val_pe_cheap": 15.0,
    "val_pe_fair": 30.0,
    "val_pe_expensive": 60.0,
    "val_pe_cheap_score": 26.0,
    "val_pe_fair_score": 16.0,
    "val_pe_exp_score": 2.0,
    "val_pe_high_score": -12.0,
    "val_pb_cheap": 1.2,
    "val_pb_fair": 3.0,
    "val_pb_expensive": 6.0,
    "val_pos_low": 30.0,
    "val_pos_high": 70.0,
    "val_peg_good": 1.0,
    "val_peg_fair": 2.0,
    "val_verdict_cheap": 62.0,
    "val_verdict_mid": 38.0,
    # —— 技术面 ——
    "tech_ma20_w": 14.0,
    "tech_ma60_w": 13.0,
    "tech_ma120_w": 9.0,
    "tech_macd_w": 10.0,
    "tech_rsi_overbought": 70.0,
    "tech_rsi_oversold": 30.0,
    "tech_vol_confirm": 1.2,
    "tech_pos_low": 40.0,
    "tech_verdict_bull": 62.0,
    "tech_verdict_mid": 38.0,
    # —— 大盘 ——
    "breadth_healthy": 55.0,
    "breadth_weak": 42.0,
    "breadth_soft": 48.0,
    # —— 回测 ——
    "backtest_flat_pct": 1.0,
}

RULES_PATH = DATA_DIR / "rules_config.json"
APP_CONFIG_PATH = DATA_DIR / "app_config.json"


def load_rules() -> dict:
    """当前生效的分析规则。权威源 = `indicator_versions` 的 rule active 版本（PRD §8.1）。

    读序：库 active 版本 → data/rules_config.json（1.x 遗留/无库兜底）→ DEFAULT_RULES。
    库不可达（未配 DB_HOST / 连接失败）时静默回落文件——离线脚本与测试不该被库拦死；
    但**只要库里有 active 版本，文件就不再参与**，避免两处配置漂移。
    """
    merged = copy.deepcopy(DEFAULT_RULES)
    if RULES_PATH.exists():
        try:
            data = json.loads(RULES_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                merged.update(data)
        except (ValueError, OSError):
            pass
    try:
        import db as _db
        active = _db.get_active_indicator("rule")
        if active and isinstance(active.get("params"), dict):
            merged.update({k: v for k, v in active["params"].items()
                           if k in DEFAULT_RULES})
    except Exception:  # noqa: BLE001  无库/连接失败 → 文件兜底，不抛
        pass
    return merged


def save_rules(rules: dict) -> None:
    """保存规则 = 在 indicator_versions 生成新版本并激活（PRD §8.1.2 版本管理）。

    同时把内容镜像到 data/rules_config.json：仅作无库时的兜底快照，不再是权威源。
    校验失败抛 ValueError（调用方必须把具体原因透给用户，不许静默吞）。
    """
    import indicator_params as IP
    params, errs = IP.validate_params("rule", rules)
    if errs:
        raise ValueError("；".join(errs))
    import db as _db
    _db.create_indicator_version("rule", params, note="配置页保存",
                                 created_by="system", activate=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RULES_PATH.write_text(
        json.dumps(params, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def reset_rules() -> dict:
    """恢复默认 = 用 DEFAULT_RULES 生成新版本并激活（保留历史链，可再回滚）。"""
    import indicator_params as IP
    import db as _db
    params = IP.defaults("rule")
    _db.create_indicator_version("rule", params, note="恢复默认规则",
                                 created_by="system", activate=True)
    if RULES_PATH.exists():
        RULES_PATH.unlink()
    return copy.deepcopy(DEFAULT_RULES)


# ---------- LLM 应用配置（Web 可改，落盘 JSON） ----------

DEFAULT_LLM = {
    "enabled": False,
    "api_base": "",
    "api_key": "",
    "model": "deepseek-chat",
}


def load_llm_config() -> dict:
    cfg = copy.deepcopy(DEFAULT_LLM)
    if APP_CONFIG_PATH.exists():
        try:
            data = json.loads(APP_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data.get("llm") or {})
        except (ValueError, OSError):
            pass
    if not cfg.get("api_base"):
        cfg["api_base"] = os.environ.get("LLM_API_BASE", "")
    if not cfg.get("api_key"):
        cfg["api_key"] = os.environ.get("LLM_API_KEY", "")
    if not cfg.get("model"):
        cfg["model"] = os.environ.get("LLM_MODEL", "deepseek-chat")
    cfg["api_base"] = (cfg.get("api_base") or "").rstrip("/")
    return cfg


def save_llm_config(llm: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cfg = {}
    if APP_CONFIG_PATH.exists():
        try:
            cfg = json.loads(APP_CONFIG_PATH.read_text(encoding="utf-8"))
            if not isinstance(cfg, dict):
                cfg = {}
        except (ValueError, OSError):
            cfg = {}
    cfg["llm"] = {
        "enabled": bool(llm.get("enabled")),
        "api_base": (llm.get("api_base") or "").rstrip("/"),
        "api_key": llm.get("api_key") or "",
        "model": llm.get("model") or "deepseek-chat",
    }
    APP_CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
