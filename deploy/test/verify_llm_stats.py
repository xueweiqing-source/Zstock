#!/usr/bin/env python3
"""§9.1 LLM 调用统计 + 引擎来源标注 验收脚本

覆盖：
A. schema：llm_calls 表存在且字段齐；runs 新增 engine / llm_used / engine_note 三列
B. 埋点 DAO：log_llm_call 落库字段准确、error 截断、mark_llm_call_used 只标最近一条成功
C. 统计口径：成功率/采用率/平均耗时按真实记录算；连通性测试不混进研判口径；
   days 窗口生效；无记录时给 None 而不是 0%（不能假报"成功率 0"）
D. llm._chat 真实路径（用假 requests 层，不打真实外网）：
   - HTTP 200 → ok=1 且耗时 > 0
   - HTTP 500 → ok=0 且 error 含状态码
   - 连接异常 → ok=0 且 http_status 为 NULL
   - 未启用 → **不写 llm_calls**（否则成功率被空跑稀释）
E. market_narrative 三态：合规输出 used=1；非法枚举 / 非 JSON → ok=1 但 used=0，
   且 last_error() 能区分「调用失败」与「输出不合规」
F. save_run 引擎落库：rule / llm:model / 未记录（None）三态如实落，
   非交易日 engine 为 NULL 而不是假标 rule
G. API：/api/settings/llm/stats 契约与鉴权；/api/predictions 下发 engine 三字段；
   连通性测试写入 kind=connectivity_test 且不污染研判成功率

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_llm_stats.py
"""
from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(ROOT / "deploy" / "test"))

from _guard import require_test_db  # noqa: E402

require_test_db("verify_llm_stats.py")

os.environ["SF_NEWS_SCHEDULER"] = "0"      # 强制关，setdefault 覆盖不掉容器里的 =1
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


import db as D            # noqa: E402
import config as C        # noqa: E402
import llm as L           # noqa: E402


# ------------------------------------------------------- 本套件自造数据的边界（clean 用）
# F 段造的 4 期假 run。取 1900-01-01：不可能存在真实期，也不会与真实期号撞车；
# 同时保持「数字 + 下划线」形态，以通过 /api/report/<run_id> 的 isdigit 校验。
RUN_LLM_A = "19000101_000001"   # llm:fake-model 期
RUN_LLM_B = "19000101_000002"   # rule 期（LLM 降级）
RUN_LLM_C = "19000101_000003"   # 历史期（engine 为 NULL）
RUN_LLM_N = "19000101_000004"   # 非交易日
_OWN_RUNS = (RUN_LLM_A, RUN_LLM_B, RUN_LLM_C, RUN_LLM_N)
# 本套件写 llm_calls 时用到的**全部** model 取值（m1 / fake-model / old）。
# 真实研判取配置里的模型名，不会与之重合，因此这三个值足以圈定本套件的行。
_OWN_MODELS = ("m1", "fake-model", "old")
# 专用临时账号（对齐 verify_system_config 的 zz_syscfg_probe 做法），绝不动真实 admin
_PROBE, _PW = "zz_llm_probe", "LlmProbe_2026"


def clean():
    """只清本套件自己造的数据，**绝不整表清空**。

    原实现是 6 条无 WHERE 的 DELETE（llm_calls / reports / predictions /
    pool_items / runs / users 全表清掉）。`_guard.require_test_db()` 本意是拦住
    业务库，但 `SF_TEST_ALLOW_PROD=1` 一放行，这 6 条就会在业务库照常执行 ——
    2026-12-11 评估期间误跑一次，1,645 条历史预测 + 全部 reports/runs 被清空
    （见 CHANGELOG 2.0.0-M5「已知限制」）。

    改为按数据特征收窄：run_id 只认本套件的 4 个假期号；llm_calls 按本套件写过的
    model 取值；账号只删专用探针。守卫再被绕过时，破坏面仅限本套件自己的行，
    而且 C 段的统计断言会因库里仍有真实数据而**失败**——把「静默清库」变成「响亮报错」。
    """
    marks = ",".join(["%s"] * len(_OWN_RUNS))
    with D.get_conn() as conn:
        D._exec(conn, "DELETE FROM llm_calls WHERE model IN (%s,%s,%s)", _OWN_MODELS)
        # reports 对 runs 有 FK 级联，必须先删子表再删 runs，顺序不能反
        for tb in ("reports", "predictions", "pool_items", "runs"):
            D._exec(conn, f"DELETE FROM {tb} WHERE run_id IN ({marks})", _OWN_RUNS)
        D._exec(conn, "DELETE FROM users WHERE username=%s", (_PROBE,))


# ---------------------------------------------------------------- 假 HTTP 层
class FakeResp:
    def __init__(self, status, payload=None, text=""):
        self.status_code = status
        self._payload = payload or {}
        self.text = text or json.dumps(self._payload, ensure_ascii=False)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"{self.status_code} Server Error for url")


def install_fake_requests(mode, content=None, sleep=0.0):
    """把 requests.post 换成可控假实现。mode: ok / http500 / conn_error"""
    calls = {"n": 0}

    def post(url, **kw):
        calls["n"] += 1
        if sleep:
            import time as _t
            _t.sleep(sleep)
        if mode == "conn_error":
            raise ConnectionError("模拟连接超时")
        if mode == "http500":
            return FakeResp(500, text='{"error":"quota exceeded"}')
        return FakeResp(200, {"model": "fake-model",
                              "choices": [{"message": {"content": content or "{}"}}]})

    fake = types.ModuleType("requests")
    fake.post = post
    fake.get = lambda *a, **k: FakeResp(200)
    sys.modules["requests"] = fake
    return calls


def uninstall_fake_requests():
    sys.modules.pop("requests", None)


def set_llm(enabled=True, base="https://fake.local/v1", key="sk-fake-0123456789abcdef",
            model="fake-model"):
    C.save_llm_config({"enabled": enabled, "api_base": base, "api_key": key, "model": model})


def main():
    D.init_db()
    clean()
    backup = C.APP_CONFIG_PATH.read_bytes() if C.APP_CONFIG_PATH.exists() else None

    try:
        # ============================================ A. schema
        print("\n[A] schema：llm_calls 表与 runs 引擎列")
        with D.get_conn() as conn:
            cur = D._exec(conn, "SHOW COLUMNS FROM llm_calls")
            lc_cols = {r["Field"] for r in D._rows(cur)}
            cur = D._exec(conn, "SHOW COLUMNS FROM runs")
            run_cols = {r["Field"]: r for r in D._rows(cur)}
        need = {"id", "kind", "model", "ok", "used", "duration_sec",
                "http_status", "error", "created_at"}
        check("llm_calls 字段齐全", need <= lc_cols, str(sorted(need - lc_cols)))
        for c in ("engine", "llm_used", "engine_note"):
            check(f"runs 有 {c} 列", c in run_cols)
        check("engine 允许 NULL（历史期未记录）",
              run_cols.get("engine", {}).get("Null") == "YES")
        check("llm_used 允许 NULL（不等于 0）",
              run_cols.get("llm_used", {}).get("Null") == "YES")
        with D.get_conn() as conn:
            idx = {r["Key_name"] for r in D._rows(D._exec(conn, "SHOW INDEX FROM llm_calls"))}
        check("llm_calls 有 kind+时间索引", "idx_lc_kind_time" in idx)

        # ============================================ B. 埋点 DAO
        print("\n[B] 埋点 DAO")
        cid = D.log_llm_call("market_narrative", "m1", True, False, 1.2345, 200, "")
        check("log_llm_call 返回自增 id", isinstance(cid, int) and cid > 0)
        with D.get_conn() as conn:
            r = D._rows(D._exec(conn, "SELECT * FROM llm_calls WHERE id=%s", (cid,)))[0]
        check("ok 落 1", r["ok"] == 1)
        check("used 落 0（尚未采用）", r["used"] == 0)
        check("耗时保留三位小数", abs(float(r["duration_sec"]) - 1.235) < 0.002, str(r["duration_sec"]))
        check("http_status 落 200", r["http_status"] == 200)
        check("空 error 落 NULL", r["error"] is None)
        check("created_at 非空", r["created_at"] is not None)

        long_err = "x" * 900
        cid2 = D.log_llm_call("market_narrative", "m1", False, False, 0.5, 500, long_err)
        with D.get_conn() as conn:
            r2 = D._rows(D._exec(conn, "SELECT error FROM llm_calls WHERE id=%s", (cid2,)))[0]
        check("error 截断到 500", len(r2["error"]) == 500, str(len(r2["error"])))

        cid3 = D.log_llm_call("market_narrative", "m1", True, False, 2.0, 200, "")
        D.mark_llm_call_used("market_narrative")
        with D.get_conn() as conn:
            rows = {r["id"]: r["used"] for r in D._rows(D._exec(
                conn, "SELECT id, used FROM llm_calls WHERE kind='market_narrative'"))}
        check("mark_used 只标最近一条成功", rows[cid3] == 1 and rows[cid] == 0, str(rows))
        check("mark_used 不动失败行", rows[cid2] == 0)

        # ============================================ C. 统计口径
        print("\n[C] 统计口径")
        clean()
        # 研判：3 成功（2 采用）+ 1 失败；测试：1 成功
        D.log_llm_call("market_narrative", "m1", True, True, 1.0, 200)
        D.log_llm_call("market_narrative", "m1", True, True, 3.0, 200)
        D.log_llm_call("market_narrative", "m1", True, False, 5.0, 200)   # 通了但不合规
        D.log_llm_call("market_narrative", "m1", False, False, 2.0, 500, "HTTP 500")
        D.log_llm_call("connectivity_test", "m1", True, True, 0.2, 200)
        st = D.llm_call_stats(30)
        biz = st["business"]
        check("研判口径排除连通性测试", biz["total"] == 4, str(biz["total"]))
        check("成功率 = 3/4 = 75%", biz["success_rate"] == 75.0, str(biz["success_rate"]))
        check("采用率 = 2/4 = 50%", biz["used_rate"] == 50.0, str(biz["used_rate"]))
        check("平均耗时 = (1+3+5+2)/4 = 2.75", biz["avg_sec"] == 2.75, str(biz["avg_sec"]))
        check("最近调用时间非空", biz["last_at"] is not None)
        g = {x["kind"]: x for x in st["groups"]}
        check("分组含连通性测试", "connectivity_test" in g)
        check("测试组标签为中文", g["connectivity_test"]["label"] == "连通性测试")
        check("测试组不计入 business 平均",
              biz["avg_sec"] == 2.75 and g["connectivity_test"]["avg_sec"] == 0.2)
        check("失败数正确", g["market_narrative"]["fail_count"] == 1)
        check("失败原因分布含 HTTP 500",
              any("HTTP 500" in e["error"] for e in st["errors"]), str(st["errors"]))
        check("recent 最多 10 条", len(st["recent"]) <= 10)
        check("kind_labels 下发", st["kind_labels"]["market_narrative"] == "大盘研判")

        empty = D.llm_call_stats(0)
        clean()
        st0 = D.llm_call_stats(30)
        check("无记录时 total=0", st0["business"]["total"] == 0)
        check("无记录时成功率为 None（不假报 0%）", st0["business"]["success_rate"] is None)
        check("无记录时平均耗时为 None", st0["business"]["avg_sec"] is None)
        check("无记录时 groups 为空", st0["groups"] == [])

        # days 窗口
        D.log_llm_call("market_narrative", "m1", True, True, 1.0, 200)
        with D.get_conn() as conn:
            D._exec(conn, """INSERT INTO llm_calls
                (kind, model, ok, used, duration_sec, http_status, created_at)
                VALUES ('market_narrative','old',1,1,99.0,200, NOW() - INTERVAL 60 DAY)""")
        s30 = D.llm_call_stats(30)
        s0 = D.llm_call_stats(0)
        check("30 天窗口只算近期", s30["business"]["total"] == 1, str(s30["business"]["total"]))
        check("days=0 算全量", s0["business"]["total"] == 2, str(s0["business"]["total"]))
        check("窗口外脏耗时不进 30 天均值", s30["business"]["avg_sec"] == 1.0)

        # ============================================ D. _chat 真实路径
        print("\n[D] llm._chat 埋点（假 HTTP 层）")
        clean()
        set_llm(True)
        try:
            install_fake_requests("ok", content='{"trend":"震荡"}', sleep=0.02)
            out = L._chat([{"role": "user", "content": "hi"}], kind="market_narrative")
            check("成功返回内容", out == '{"trend":"震荡"}')
            with D.get_conn() as conn:
                r = D._rows(D._exec(conn, "SELECT * FROM llm_calls ORDER BY id DESC LIMIT 1"))[0]
            check("成功写 ok=1", r["ok"] == 1)
            check("耗时为实测正数", float(r["duration_sec"]) >= 0.02, str(r["duration_sec"]))
            check("model 记的是配置值", r["model"] == "fake-model")
            check("kind 正确", r["kind"] == "market_narrative")
            check("成功后 last_error 清空", L.last_error() is None)

            install_fake_requests("http500")
            out = L._chat([{"role": "user", "content": "hi"}])
            check("HTTP 500 返回 None（降级）", out is None)
            with D.get_conn() as conn:
                r = D._rows(D._exec(conn, "SELECT * FROM llm_calls ORDER BY id DESC LIMIT 1"))[0]
            check("HTTP 500 写 ok=0", r["ok"] == 0)
            check("HTTP 500 记状态码", r["http_status"] == 500)
            check("HTTP 500 error 含 500", "500" in (r["error"] or ""), str(r["error"]))
            check("失败后 last_error 有值", bool(L.last_error()))

            install_fake_requests("conn_error")
            out = L._chat([{"role": "user", "content": "hi"}])
            check("连接异常返回 None", out is None)
            with D.get_conn() as conn:
                r = D._rows(D._exec(conn, "SELECT * FROM llm_calls ORDER BY id DESC LIMIT 1"))[0]
            check("连接异常 ok=0", r["ok"] == 0)
            check("连接异常 http_status 为 NULL", r["http_status"] is None)
            check("连接异常 error 含 ConnectionError",
                  "ConnectionError" in (r["error"] or ""), str(r["error"]))
            check("error 不含密钥", "sk-fake" not in (r["error"] or ""))
        finally:
            uninstall_fake_requests()

        with D.get_conn() as conn:
            n_before = D._rows(D._exec(conn, "SELECT COUNT(*) n FROM llm_calls"))[0]["n"]
        set_llm(False)
        check("未启用时 _chat 返回 None", L._chat([{"role": "user", "content": "hi"}]) is None)
        with D.get_conn() as conn:
            n_after = D._rows(D._exec(conn, "SELECT COUNT(*) n FROM llm_calls"))[0]["n"]
        check("未启用不写调用记录（不稀释成功率）", n_before == n_after,
              f"{n_before} -> {n_after}")
        check("未启用时 last_error 说明原因", "未配置" in (L.last_error() or ""))

        # ============================================ E. market_narrative 三态
        print("\n[E] market_narrative 采用标记与降级原因")
        clean()
        set_llm(True)
        try:
            good = json.dumps({"trend": "偏多", "confidence": "高", "summary": "测试",
                               "factors": ["a"], "risks": ["b"], "key_watch": ["c"]},
                              ensure_ascii=False)
            install_fake_requests("ok", content=good)
            r = L.market_narrative("m", "s", "q")
            check("合规输出返回 dict", isinstance(r, dict) and r["trend"] == "偏多")
            check("engine 带模型名", r["engine"] == "llm:fake-model", str(r.get("engine")))
            with D.get_conn() as conn:
                row = D._rows(D._exec(conn, "SELECT ok, used FROM llm_calls ORDER BY id DESC LIMIT 1"))[0]
            check("合规输出 used=1", row["used"] == 1 and row["ok"] == 1)

            install_fake_requests("ok", content='{"trend":"暴涨","confidence":"高"}')
            r = L.market_narrative("m", "s", "q")
            check("非法枚举返回 None", r is None)
            with D.get_conn() as conn:
                row = D._rows(D._exec(conn, "SELECT ok, used FROM llm_calls ORDER BY id DESC LIMIT 1"))[0]
            check("非法枚举 ok=1 但 used=0", row["ok"] == 1 and row["used"] == 0)
            check("非法枚举原因可辨识", "枚举" in (L.last_error() or ""), str(L.last_error()))

            install_fake_requests("ok", content="我觉得下周会涨，但我不输出 JSON")
            r = L.market_narrative("m", "s", "q")
            check("非 JSON 返回 None", r is None)
            with D.get_conn() as conn:
                row = D._rows(D._exec(conn, "SELECT ok, used FROM llm_calls ORDER BY id DESC LIMIT 1"))[0]
            check("非 JSON ok=1 但 used=0", row["ok"] == 1 and row["used"] == 0)
            check("非 JSON 原因可辨识", "JSON" in (L.last_error() or ""), str(L.last_error()))
        finally:
            uninstall_fake_requests()

        st = D.llm_call_stats(30)
        check("三态统计：3 次调用 1 次采用",
              st["business"]["total"] == 3 and st["business"]["used_count"] == 1,
              str(st["business"]))
        check("技术成功率 100% 但采用率 33.3%",
              st["business"]["success_rate"] == 100.0 and st["business"]["used_rate"] == 33.3,
              str(st["business"]))

        # ============================================ F. save_run 引擎落库
        print("\n[F] save_run 引擎来源落库")
        clean()

        def mk_result(run_id, market):
            return {
                "meta": {"run_id": run_id, "generated_at": "2026-12-10 09:00:00",
                         "run_weekday": "周四", "news_window": "w",
                         "is_trading_day": 1, "run_type": "scheduled"},
                "market_forecast": market, "pool": {}, "stocks": [], "news": {},
            }

        D.save_run(mk_result(RUN_LLM_A, {
            "trend": "偏多", "composite_score": 60, "engine": "llm:fake-model",
            "llm_used": True, "engine_note": ""}))
        D.save_run(mk_result(RUN_LLM_B, {
            "trend": "震荡", "composite_score": 50, "engine": "rule",
            "llm_used": False, "engine_note": "LLM 已启用但降级：HTTP 500"}))
        D.save_run(mk_result(RUN_LLM_C, {"trend": "震荡"}))   # 历史期：无 engine
        D.save_run({
            "meta": {"run_id": RUN_LLM_N, "generated_at": "2026-12-10 09:00:00",
                     "run_weekday": "周六", "news_window": "—", "is_trading_day": 0,
                     "skipped_reason": "周末", "run_type": "scheduled"},
            "market_forecast": {"engine_note": "非交易日未研判"},
            "pool": {}, "stocks": [], "news": {},
        })
        # 按 run_id 精确取（不再依赖 list_runs 的排序/条数，库里允许有真实期）
        a = D.get_run(RUN_LLM_A)
        check("LLM 期 engine 落 llm:model", a["engine"] == "llm:fake-model", str(a["engine"]))
        check("LLM 期 llm_used=1", a["llm_used"] == 1)
        b = D.get_run(RUN_LLM_B)
        check("规则期 engine=rule", b["engine"] == "rule")
        check("规则期 llm_used=0", b["llm_used"] == 0)
        check("降级原因如实落库", "HTTP 500" in (b["engine_note"] or ""), str(b["engine_note"]))
        c = D.get_run(RUN_LLM_C)
        check("历史期 engine 为 NULL（不回填猜测）", c["engine"] is None, str(c["engine"]))
        check("历史期 llm_used 为 NULL（不等于 0）", c["llm_used"] is None, str(c["llm_used"]))
        d = D.get_run(RUN_LLM_N)
        check("非交易日 engine 为 NULL（不假标 rule）", d["engine"] is None, str(d["engine"]))
        check("非交易日说明未研判", "未研判" in (d["engine_note"] or ""), str(d["engine_note"]))

        # upsert 覆盖
        D.save_run(mk_result(RUN_LLM_C, {
            "trend": "偏空", "engine": "rule", "llm_used": False, "engine_note": "未启用"}))
        c2 = D.get_run(RUN_LLM_C)
        check("重跑同期引擎字段被更新", c2["engine"] == "rule" and c2["llm_used"] == 0)

        # ============================================ G. API
        print("\n[G] API 契约")
        from app import create_app
        app = create_app()
        app.config.update(TESTING=True)
        # 专用探针账号：不再 ensure_admin_user("admin") + UPDATE 真实口令。
        # 原写法会把真实 admin 的口令改成测试值（2026-12-11 事故的一部分）。
        D.upsert_user(_PROBE, D._hash_password(_PW),
                      note="LLM 统计验收临时账号", must_change=0)
        cli = app.test_client()
        r = cli.get("/api/settings/llm/stats")
        check("统计接口未登录 401", r.status_code == 401, str(r.status_code))
        r = cli.post("/api/login", json={"username": _PROBE, "password": _PW})
        check("登录成功", r.status_code == 200, r.get_data(as_text=True)[:120])
        token = (r.get_json() or {}).get("csrf_token") or ""
        hdr = {"X-CSRF-Token": token} if token else {}

        r = cli.get("/api/settings/llm/stats")
        check("统计接口登录 200", r.status_code == 200)
        j = r.get_json() or {}
        for k in ("days", "groups", "recent", "errors", "business",
                  "state", "state_note", "model", "fallback_note", "kind_labels"):
            check(f"统计返回含 {k}", k in j)
        check("默认窗口 30 天", j.get("days") == 30)
        check("降级说明提到规则叙事", "规则" in (j.get("fallback_note") or ""))
        r = cli.get("/api/settings/llm/stats?days=7")
        check("days 参数生效", (r.get_json() or {}).get("days") == 7)
        r = cli.get("/api/settings/llm/stats?days=abc")
        check("days 非法回落 30", (r.get_json() or {}).get("days") == 30)
        r = cli.get("/api/settings/llm/stats?days=9999")
        check("days 上限 365", (r.get_json() or {}).get("days") == 365)
        r = cli.get("/api/settings/llm/stats?days=-5")
        check("days 负数落 0（全量）", (r.get_json() or {}).get("days") == 0)

        set_llm(False)
        j = cli.get("/api/settings/llm/stats").get_json()
        check("未启用 state=disabled", j["state"] == "disabled", str(j["state"]))
        set_llm(True, base="", key="")
        j = cli.get("/api/settings/llm/stats").get_json()
        check("开关开但配置不全 state=incomplete", j["state"] == "incomplete", str(j["state"]))
        set_llm(True)
        j = cli.get("/api/settings/llm/stats").get_json()
        check("配置齐全 state=enabled", j["state"] == "enabled", str(j["state"]))

        r = cli.get(f"/api/predictions?run_id={RUN_LLM_A}")
        check("预测接口 200", r.status_code == 200, str(r.status_code))
        run = (r.get_json() or {}).get("run") or {}
        check("预测接口下发 engine", run.get("engine") == "llm:fake-model", str(run.get("engine")))
        check("预测接口下发 llm_used", run.get("llm_used") == 1)
        check("预测接口下发 engine_note", "engine_note" in run)
        r = cli.get(f"/api/predictions?run_id={RUN_LLM_C}")
        run = (r.get_json() or {}).get("run") or {}
        check("规则期下发 engine=rule", run.get("engine") == "rule", str(run.get("engine")))

        # 连通性测试留痕（假 HTTP）
        clean()
        try:
            install_fake_requests("ok", content="pong")
            r = cli.post("/api/settings", headers=hdr, json={
                "action": "test_llm", "llm_api_base": "https://fake.local/v1",
                "llm_api_key": "sk-fake-0123456789abcdef", "llm_model": "fake-model"})
            check("连通性测试 200", r.status_code == 200, str(r.status_code))
            j = r.get_json() or {}
            check("连通性测试 ok=True", j.get("ok") is True, str(j))
            check("成功消息含耗时", "耗时" in (j.get("message") or ""), str(j.get("message")))
            with D.get_conn() as conn:
                row = D._rows(D._exec(conn, "SELECT * FROM llm_calls ORDER BY id DESC LIMIT 1"))[0]
            check("测试写 kind=connectivity_test", row["kind"] == "connectivity_test")
            check("测试 ok=1 且 used=1", row["ok"] == 1 and row["used"] == 1)
        finally:
            uninstall_fake_requests()

        D.log_llm_call("market_narrative", "m1", False, False, 1.0, 500, "HTTP 500")
        st = D.llm_call_stats(30)
        check("测试记录不污染研判成功率（1 次研判全失败 → 0%）",
              st["business"]["total"] == 1 and st["business"]["success_rate"] == 0.0,
              str(st["business"]))
        check("分组里测试仍单独可见",
              any(g["kind"] == "connectivity_test" for g in st["groups"]))

        try:
            install_fake_requests("http500")
            r = cli.post("/api/settings", headers=hdr, json={
                "action": "test_llm", "llm_api_base": "https://fake.local/v1",
                "llm_api_key": "sk-fake-0123456789abcdef", "llm_model": "fake-model"})
            j = r.get_json() or {}
            check("测试失败如实 ok=False", j.get("ok") is False, str(j))
            with D.get_conn() as conn:
                row = D._rows(D._exec(conn,
                    "SELECT * FROM llm_calls WHERE kind='connectivity_test' ORDER BY id DESC LIMIT 1"))[0]
            check("失败测试也留痕 ok=0", row["ok"] == 0)
        finally:
            uninstall_fake_requests()

        r = cli.post("/api/settings", headers=hdr, json={"action": "test_llm"})
        j = r.get_json() or {}
        check("缺参数测试 ok=False 且提示明确",
              j.get("ok") is False and "未填写" in (j.get("message") or ""), str(j))

    finally:
        uninstall_fake_requests()
        if backup is not None:
            C.APP_CONFIG_PATH.write_bytes(backup)
        elif C.APP_CONFIG_PATH.exists():
            C.APP_CONFIG_PATH.unlink()
        try:
            clean()
        except Exception:
            pass

    print(f"\n通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败项：")
        for n in FAIL:
            print("  - " + n)
        return 1
    print("LLM 调用统计与引擎来源标注（PRD §9.1）验收全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())