"""whos.tv 账号管理器 HTTP API + WebUI

功能:
  GET  /                                WebUI 面板
  GET  /api/accounts                   账号列表
  POST /api/accounts                   手动添加账号
  GET  /api/accounts/<id>              账号详情
  PATCH /api/accounts/<id>             更新账号（proxy 等）
  DELETE /api/accounts/<id>            删除账号
  POST /api/register                   批量注册
  GET  /api/accounts/<id>/signin       单账号签到
  POST /api/signin/all                 全部签到
  GET  /api/accounts/<id>/profile      拉取账号资料（积分/邀请码）
  POST /api/search/image               搜图（multipart file）
  GET  /api/search/text?q=...          文字搜索
  GET  /api/health                     健康检查

用法:
  python manager.py [--host 127.0.0.1] [--port 8000] [--engine fingerprint]
"""
import argparse
import io
import json
import os
import random
import sys
import threading
import time
import traceback
from uuid import uuid4

from flask import Flask, Response, jsonify, request

from . import config
from .client import WhosError, compress_image, create_engine, BrowserEngine
from .db import AccountDB
from .register import do_register

WEBUI_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "webui.html")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # 20MB

db = None
ENGINE = config.DEFAULT_ENGINE

# 注册后台任务：id -> RegisterTask
register_tasks = {}
register_tasks_lock = threading.Lock()


class RegisterTask:
    """后台批量注册任务（支持暂停/继续/中止）。"""

    def __init__(self, task_id, config):
        self.id = task_id
        self.cfg = config
        self.state = "running"  # running | paused | aborting | finished | aborted | error
        self.total = config["count"]
        self.done = 0
        self.results = []
        self.logs = []  # [(index, level, text)]
        self.created_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.updated_at = self.created_at
        self._cond = threading.Condition()
        self._thread = None

    # ---- 控制 ----
    def pause(self):
        with self._cond:
            if self.state == "running":
                self.state = "paused"
                self._log("info", "已暂停，当前账号完成后停止")
                return True
            return False

    def resume(self):
        with self._cond:
            if self.state == "paused":
                self.state = "running"
                self._cond.notify_all()
                self._log("info", "继续注册")
                return True
            return False

    def abort(self):
        with self._cond:
            if self.state in ("running", "paused"):
                self.state = "aborting"
                self._cond.notify_all()
                self._log("info", "中止请求已发送，等待当前账号收尾...")
                return True
            return False

    def _should_stop(self):
        return self.state in ("aborting", "aborted")

    # ---- 内部 ----
    def _log(self, level, text):
        self.logs.append((len(self.logs), level, text))

    def _tick(self):
        self.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")

    def _wait_if_paused(self):
        """暂停时阻塞；返回 True 表示应停止。"""
        while self.state == "paused":
            with self._cond:
                self._cond.wait(timeout=0.5)
            if self.state == "aborting":
                return True
        return self._should_stop()

    def run(self):
        cfg = self.cfg
        proxies = cfg["proxies"]
        count = cfg["count"]
        interval = cfg["interval"]
        engine_choice = cfg["engine"]
        try:
            for i in range(count):
                if self._wait_if_paused():
                    break
                if self._should_stop():
                    break

                px = random.choice(proxies) if proxies else None
                inviter = db.random_inviter()
                invite_code = inviter["invite_code"] if inviter else None
                if invite_code:
                    self._log("info", f"使用邀请码 {invite_code}（来自账号 {inviter['username']}）")
                else:
                    self._log("info", "库中无可用邀请码，直接注册")

                engine = create_engine(engine_choice, proxy=px)
                try:
                    if isinstance(engine, BrowserEngine):
                        engine._ensure()
                    r = do_register(db, engine, px, invite_code,
                                    retries=int(cfg.get("retries", 2)))
                    self.results.append(r)
                    if r.get("id"):
                        self._log("ok", f"[+] {r['username']} / {r['password']}  "
                                        f"whos_id={r.get('whos_id')} 积分={r.get('points')} "
                                        f"邀请码={r.get('invite_code')} proxy={px or '无'}")
                    else:
                        self._log("err", f"[-] {r.get('error')}")
                except WhosError as e:
                    self.results.append({"ok": False, "error": str(e), "code": e.code})
                    self._log("err", f"[-] {str(e)} (code={e.code})")
                except Exception as e:
                    self.results.append({"ok": False, "error": str(e)})
                    self._log("err", f"[-] 异常: {e}")
                finally:
                    if isinstance(engine, BrowserEngine):
                        engine.close()
                self.done = i + 1
                self._tick()
                if i < count - 1:
                    if self._wait_if_paused():
                        break
                    time.sleep(interval)
            with self._cond:
                if self.state == "aborting":
                    self.state = "aborted"
                    self._log("info", f"已中止，完成 {self.done}/{self.total}")
                elif self._should_stop():
                    pass
                else:
                    self.state = "finished"
                    self._log("ok", f"全部完成 {self.done}/{self.total}")
                self._tick()
        except Exception as e:
            with self._cond:
                self.state = "error"
                self._log("err", f"任务异常: {e}")
                self._tick()
            traceback.print_exc()

    def start(self):
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()

    def to_dict(self):
        return {
            "id": self.id,
            "state": self.state,
            "done": self.done,
            "total": self.total,
            "results": self.results,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "engine": self.cfg.get("engine"),
        }


def ok(data=None, message="ok"):
    return jsonify({"code": 200000, "message": message, "data": data})


def fail(message, code=400000, http=400, **extra):
    payload = {"code": code, "message": message}
    payload.update(extra)
    return jsonify(payload), http


def make_engine(account, engine=None):
    proxy = account.get("proxy") if account else None
    return create_engine(engine or ENGINE, proxy=proxy)


def _clean_account(a):
    out = dict(a)
    return out


@app.get("/favicon.ico")
def favicon():
    return Response("", status=204)


@app.get("/")
def webui():
    with open(WEBUI_PATH, encoding="utf-8") as f:
        return Response(f.read(), mimetype="text/html")


@app.get("/api/health")
def health():
    return ok({"accounts": db.count(), "engine": ENGINE,
               "db_path": config.DB_PATH,
               "migrated_from": config.LEGACY_DB_MIGRATED_FROM})


@app.get("/api/accounts")
def list_accounts():
    accounts = [_clean_account(a) for a in db.all()]
    return ok(accounts)


@app.post("/api/accounts")
def add_account():
    body = request.get_json(silent=True) or {}
    username = body.get("username")
    password = body.get("password")
    if not username or not password:
        return fail("username 和 password 必填")
    account_id = db.add(username, password, proxy=body.get("proxy"))
    return ok(db.get(account_id), "添加成功")


@app.get("/api/accounts/<int:account_id>")
def get_account(account_id):
    a = db.get(account_id)
    if not a:
        return fail("账号不存在", http=404)
    return ok(_clean_account(a))


@app.patch("/api/accounts/<int:account_id>")
def patch_account(account_id):
    a = db.get(account_id)
    if not a:
        return fail("账号不存在", http=404)
    body = request.get_json(silent=True) or {}
    if "proxy" in body:
        db.set_proxy(account_id, body["proxy"] or None)
    if "password" in body and body["password"]:
        from db import sqlite3
        conn = sqlite3.connect(db.path)
        try:
            conn.execute("UPDATE accounts SET password=? WHERE id=?",
                         (body["password"], account_id))
            conn.commit()
        finally:
            conn.close()
    if "status" in body:
        db.mark_status(account_id, body["status"])
    return ok(db.get(account_id), "更新成功")


@app.delete("/api/accounts/<int:account_id>")
def delete_account(account_id):
    a = db.get(account_id)
    if not a:
        return fail("账号不存在", http=404)
    import sqlite3
    conn = sqlite3.connect(db.path)
    try:
        conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        conn.commit()
    finally:
        conn.close()
    return ok(None, "已删除")


@app.get("/api/accounts/<int:account_id>/signin")
def signin_account(account_id):
    a = db.get(account_id)
    if not a:
        return fail("账号不存在", http=404)
    engine = make_engine(a)
    try:
        if isinstance(engine, BrowserEngine):
            engine._ensure()
        engine.login(a["username"], a["password"])
        result = engine.signin()
        db.mark_signin(account_id, json.dumps(result, ensure_ascii=False))
        if isinstance(result, dict) and result.get("code") == 200000:
            db.mark_status(account_id, "ok")
            return ok(result.get("data"), "签到成功")
        if isinstance(result, dict) and result.get("code") == 406008:
            db.mark_status(account_id, "ok")
            return ok(None, result.get("message") or "今日已签到")
        db.mark_status(account_id, "signin_failed")
        return fail(result.get("message") if isinstance(result, dict) else str(result),
                    code=result.get("code") if isinstance(result, dict) else 400000,
                    http=502)
    except WhosError as e:
        db.mark_status(account_id, "error")
        return fail(str(e), code=e.code or 400000, http=502)
    finally:
        if isinstance(engine, BrowserEngine):
            engine.close()


@app.post("/api/signin/all")
def signin_all():
    if not db.all():
        return fail("数据库为空", http=404)
    return ok(run_signin_all())


def run_signin_all():
    """对所有账号执行签到，返回结果列表（供 API 与定时调度共用）。"""
    accounts = db.all()
    results = []
    for a in accounts:
        engine = make_engine(a)
        try:
            if isinstance(engine, BrowserEngine):
                engine._ensure()
            engine.login(a["username"], a["password"])
            result = engine.signin()
            db.mark_signin(a["id"], json.dumps(result, ensure_ascii=False))
            if isinstance(result, dict) and result.get("code") == 200000:
                db.mark_status(a["id"], "ok")
                results.append({"id": a["id"], "username": a["username"],
                                "ok": True, **result.get("data", {})})
            elif isinstance(result, dict) and result.get("code") == 406008:
                db.mark_status(a["id"], "ok")
                results.append({"id": a["id"], "username": a["username"],
                                "ok": False, "already": True,
                                "message": result.get("message")})
            else:
                db.mark_status(a["id"], "signin_failed")
                results.append({"id": a["id"], "username": a["username"],
                                "ok": False,
                                "message": result.get("message") if isinstance(result, dict) else str(result)})
        except WhosError as e:
            db.mark_status(a["id"], "error")
            results.append({"id": a["id"], "username": a["username"],
                            "ok": False, "error": str(e)})
        finally:
            if isinstance(engine, BrowserEngine):
                engine.close()
        time.sleep(1)
    return results


# ---- 定时签到调度 ----
# 状态：{enabled, time: "HH:MM", last_run_at, last_run_date, next_run_at,
#        running, last_summary, last_results}
signin_schedule = {
    "enabled": False,
    "time": "09:00",
    "running": False,
    "last_run_at": None,
    "last_run_date": None,
    "next_run_at": None,
    "last_summary": None,
    "last_results": None,
}
signin_schedule_lock = threading.Lock()


def _next_run_at(now, time_str):
    """计算下一次触发时间（今天的 HH:MM 若已过则明天）。"""
    from datetime import datetime, timedelta
    hh, mm = (int(x) for x in time_str.split(":"))
    today = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if today <= now:
        today += timedelta(days=1)
    return today


def scheduler_loop():
    """后台调度线程：每秒检查是否需要触发定时签到。"""
    while True:
        try:
            from datetime import datetime
            now = datetime.now()
            with signin_schedule_lock:
                cfg = dict(signin_schedule)
            if cfg["enabled"] and not cfg["running"]:
                next_run = _next_run_at(now, cfg["time"])
                with signin_schedule_lock:
                    signin_schedule["next_run_at"] = next_run.strftime("%Y-%m-%d %H:%M:%S")
                    if signin_schedule["enabled"]:
                        trigger = now >= next_run
                    else:
                        trigger = False
                if trigger:
                    with signin_schedule_lock:
                        signin_schedule["running"] = True
                        signin_schedule["last_run_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
                        signin_schedule["last_run_date"] = now.strftime("%Y-%m-%d")
                        signin_schedule["last_results"] = None
                    threading.Thread(target=scheduled_signin_worker, daemon=True).start()
            else:
                # 未启用时也维护 next_run_at，供面板展示
                next_run = _next_run_at(now, cfg["time"])
                with signin_schedule_lock:
                    signin_schedule["next_run_at"] = next_run.strftime("%Y-%m-%d %H:%M:%S")
            time.sleep(10)
        except Exception:
            traceback.print_exc()
            time.sleep(30)


def scheduled_signin_worker():
    """定时触发的签到执行体（独立线程）。"""
    try:
        results = run_signin_all()
        ok_n = sum(1 for r in results if r.get("ok"))
        already = sum(1 for r in results if r.get("already"))
        with signin_schedule_lock:
            signin_schedule["running"] = False
            signin_schedule["last_summary"] = f"{ok_n} 成功 / {already} 已签到 / {len(results)} 总账号"
            signin_schedule["last_results"] = results
    except Exception as e:
        with signin_schedule_lock:
            signin_schedule["running"] = False
            signin_schedule["last_summary"] = f"失败: {e}"
        traceback.print_exc()


def start_scheduler():
    threading.Thread(target=scheduler_loop, daemon=True).start()


@app.get("/api/signin/schedule")
def get_schedule():
    with signin_schedule_lock:
        return ok(dict(signin_schedule))


@app.post("/api/signin/schedule")
def set_schedule():
    body = request.get_json(silent=True) or {}
    with signin_schedule_lock:
        if "enabled" in body:
            signin_schedule["enabled"] = bool(body["enabled"])
        if "time" in body:
            t = str(body["time"]).strip()
            try:
                hh, mm = (int(x) for x in t.split(":"))
                if not (0 <= hh < 24 and 0 <= mm < 60):
                    raise ValueError
                signin_schedule["time"] = f"{hh:02d}:{mm:02d}"
            except Exception:
                return fail("时间格式应为 HH:MM", http=400)
        signin_schedule["next_run_at"] = _next_run_at(
            __import__("datetime").datetime.now(), signin_schedule["time"]
        ).strftime("%Y-%m-%d %H:%M:%S")
        return ok(dict(signin_schedule), "已更新")


@app.post("/api/register")
def register_api():
    """批量注册（后台任务）。body: {count, engine, proxy, proxies:[...], interval, retries}
    返回 task_id，通过 GET /api/register/tasks/<id> 查询进度。"""
    body = request.get_json(silent=True) or {}
    count = max(1, min(int(body.get("count", 1)), 50))
    engine_choice = body.get("engine") or ENGINE
    proxy = body.get("proxy")
    proxies = body.get("proxies") or []
    if isinstance(proxies, str):
        proxies = [p for p in proxies.splitlines() if p.strip()]
    interval = max(0, float(body.get("interval", 3)))
    if not proxies and proxy:
        proxies = [proxy]

    task_id = uuid4().hex[:12]
    task = RegisterTask(task_id, {
        "count": count, "engine": engine_choice, "proxies": proxies,
        "interval": interval, "retries": int(body.get("retries", 2)),
    })
    with register_tasks_lock:
        register_tasks[task_id] = task
    task._log("info", f"任务启动：{count} 个账号，engine={engine_choice}，"
                      f"{'代理池 ' + str(len(proxies)) + ' 个' if proxies else '无代理'}")
    task.start()
    return ok({"task_id": task_id, "state": task.state}, "任务已创建")


@app.get("/api/register/tasks")
def register_tasks_list():
    with register_tasks_lock:
        tasks = [t.to_dict() for t in register_tasks.values()]
    tasks.sort(key=lambda t: t["created_at"], reverse=True)
    return ok(tasks)


@app.get("/api/register/tasks/<task_id>")
def register_task_get(task_id):
    task = register_tasks.get(task_id)
    if not task:
        return fail("任务不存在", http=404)
    return ok(task.to_dict())


@app.get("/api/register/tasks/<task_id>/log")
def register_task_log(task_id):
    task = register_tasks.get(task_id)
    if not task:
        return fail("任务不存在", http=404)
    since = request.args.get("since", 0, type=int)
    logs = [{"index": i, "level": lv, "text": tx}
            for i, lv, tx in task.logs if i >= since]
    return ok({"logs": logs, "state": task.state, "done": task.done,
               "total": task.total, "next": (task.logs[-1][0] + 1) if task.logs else 0})


@app.post("/api/register/tasks/<task_id>/pause")
def register_task_pause(task_id):
    task = register_tasks.get(task_id)
    if not task:
        return fail("任务不存在", http=404)
    ok_ = task.pause()
    return ok({"state": task.state}, "已暂停" if ok_ else "当前状态不可暂停")


@app.post("/api/register/tasks/<task_id>/resume")
def register_task_resume(task_id):
    task = register_tasks.get(task_id)
    if not task:
        return fail("任务不存在", http=404)
    ok_ = task.resume()
    return ok({"state": task.state}, "已继续" if ok_ else "当前状态不可继续")


@app.post("/api/register/tasks/<task_id>/abort")
def register_task_abort(task_id):
    task = register_tasks.get(task_id)
    if not task:
        return fail("任务不存在", http=404)
    ok_ = task.abort()
    return ok({"state": task.state}, "中止请求已发送" if ok_ else "当前状态不可中止")


@app.delete("/api/register/tasks/<task_id>")
def register_task_delete(task_id):
    task = register_tasks.get(task_id)
    if not task:
        return fail("任务不存在", http=404)
    if task.state in ("running", "paused", "aborting"):
        return fail("任务仍在运行，请先中止", http=409)
    with register_tasks_lock:
        register_tasks.pop(task_id, None)
    return ok(None, "任务已删除")


@app.get("/api/accounts/<int:account_id>/profile")
def account_profile(account_id):
    a = db.get(account_id)
    if not a:
        return fail("账号不存在", http=404)
    engine = make_engine(a)
    try:
        if isinstance(engine, BrowserEngine):
            engine._ensure()
        engine.login(a["username"], a["password"])
        profile = engine.profile()
        pdata = profile.get("data") if isinstance(profile, dict) else {}
        db.update_after_login(account_id, pdata)
        return ok(pdata)
    except WhosError as e:
        db.mark_status(account_id, "error")
        return fail(str(e), code=e.code or 400000, http=502)
    finally:
        if isinstance(engine, BrowserEngine):
            engine.close()


def _pick_account_for_search():
    """随机挑一个 status=ok 的账号用于搜索，返回 (account, engine)。"""
    accounts = [a for a in db.all() if a.get("status") in ("ok", None)]
    if not accounts:
        accounts = db.all()
    if not accounts:
        return None, None
    import random
    a = random.choice(accounts)
    return a, make_engine(a)


@app.post("/api/search/image")
def search_image():
    f = request.files.get("file")
    if not f:
        return fail("缺少 file 字段 (multipart)")
    raw = f.read()
    if not raw:
        return fail("空文件")
    image_bytes = compress_image(raw)
    account, engine = _pick_account_for_search()
    if not account:
        return fail("数据库无账号，请先注册账号", http=404)
    try:
        if isinstance(engine, BrowserEngine):
            engine._ensure()
        engine.login(account["username"], account["password"])
        poll = request.form.get("poll", "1") not in ("0", "false", "no")
        timeout = request.form.get("timeout", 120, type=int)
        url = engine.upload_search(image_bytes, filename=f.filename or "frame.jpg",
                                   poll=poll, poll_timeout=timeout)
        result = {"result_url": url, "account_id": account["id"],
                  "account": account["username"], "engine": engine.engine_name}
        if poll and "/search-img/" in (url or ""):
            codes = engine.search_img_result(url)
            result["matches"] = codes[:20]
        return ok(result)
    except WhosError as e:
        return fail(str(e), code=e.code or 400000, http=502)
    finally:
        if isinstance(engine, BrowserEngine):
            engine.close()


@app.get("/api/search/text")
def search_text():
    q = request.args.get("q", "").strip()
    if not q:
        return fail("缺少 q 参数")
    page = request.args.get("page", 1, type=int)
    account, engine = _pick_account_for_search()
    if not account:
        return fail("数据库无账号，请先注册账号", http=404)
    try:
        if isinstance(engine, BrowserEngine):
            engine._ensure()
        html = engine.text_search(q, page=page)
        # 从 SSR HTML 中提取视频条目
        import re
        entries = []
        seen = set()
        for m in re.finditer(
                r'href="/videos/([a-z0-9\-]+)"[^>]*>.*?'
                r'(?:<img[^>]*alt="([^"]*)"|<h[23][^>]*>([^<]+))',
                html, re.S):
            code = m.group(1)
            title = (m.group(2) or m.group(3) or "").strip()
            if code not in seen:
                seen.add(code)
                entries.append({"code": code, "title": title,
                                "url": f"{config.BASE_URL}/videos/{code}"})
            if len(entries) >= 50:
                break
        if not entries:
            # 兜底：只提取 code 列表
            for code in re.findall(r'href="/videos/([a-z0-9\-]+)"', html):
                if code not in seen:
                    seen.add(code)
                    entries.append({"code": code,
                                    "url": f"{config.BASE_URL}/videos/{code}"})
        return ok({"query": q, "page": page, "results": entries,
                   "account_id": account["id"], "account": account["username"],
                   "engine": engine.engine_name})
    except WhosError as e:
        return fail(str(e), code=e.code or 400000, http=502)
    finally:
        if isinstance(engine, BrowserEngine):
            engine.close()


@app.errorhandler(Exception)
def on_error(e):
    if isinstance(e, WhosError):
        return fail(str(e), code=e.code or 400000)
    if hasattr(e, "code") and e.code == 413:
        return fail("文件过大", code=413001)
    traceback.print_exc()
    return fail(f"内部错误: {type(e).__name__}: {e}", http=500)


def main():
    ap = argparse.ArgumentParser(description="whos.tv 账号管理器")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--engine", default=config.DEFAULT_ENGINE,
                    choices=["fingerprint", "browser"])
    args = ap.parse_args()
    global db, ENGINE
    db = AccountDB(args.db)
    ENGINE = args.engine
    print(f"[*] 账号库: {args.db} (共 {db.count()} 个账号)")
    if config.LEGACY_DB_MIGRATED_FROM:
        print(f"[!] 已从旧位置迁移账号数据: {config.LEGACY_DB_MIGRATED_FROM}")
    print(f"[*] 引擎: {args.engine}")
    start_scheduler()
    print(f"[*] 定时签到调度已启动 (每天 {signin_schedule['time']}, 当前{'开启' if signin_schedule['enabled'] else '关闭'})")
    app.run(host=args.host, port=args.port, threaded=True)


if __name__ == "__main__":
    main()
