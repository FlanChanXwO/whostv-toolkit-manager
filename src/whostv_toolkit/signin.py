"""whos.tv 自动签到

对数据库中每个账号执行每日签到（使用各账号配置的 proxy）。

用法:
  python signin.py                 # 全部账号签到
  python signin.py --id 1 2 3      # 只签到指定账号
  python signin.py --dry-run       # 只打印将执行的动作
  python signin.py --engine browser
"""
import argparse
import json
import sys
import time

from . import config
from .client import WhosError, create_engine, BrowserEngine
from .db import AccountDB


def signin_one(db, account, engine_choice, dry_run=False):
    proxy = account.get("proxy") or None
    engine = create_engine(engine_choice, proxy=proxy,
                           username=account["username"],
                           password=account["password"])
    try:
        if isinstance(engine, BrowserEngine):
            engine._ensure()
        if dry_run:
            return {"id": account["id"], "username": account["username"],
                    "dry_run": True, "proxy": proxy}
        engine.login(account["username"], account["password"])
        result = engine.signin()
        code = result.get("code") if isinstance(result, dict) else None
        data = result.get("data") if isinstance(result, dict) else {}
        db.mark_signin(account["id"], json.dumps(result, ensure_ascii=False))
        if code == 200000:
            earned = data.get("points_earned", 0)
            bonus = data.get("streak_bonus", 0)
            streak = data.get("consecutive_days", 0)
            db.mark_status(account["id"], "ok")
            return {"id": account["id"], "username": account["username"],
                    "ok": True, "points_earned": earned, "streak_bonus": bonus,
                    "streak": streak}
        if code == 406008:
            db.mark_status(account["id"], "ok")
            return {"id": account["id"], "username": account["username"],
                    "ok": False, "already": True,
                    "message": result.get("message")}
        db.mark_status(account["id"], "signin_failed")
        return {"id": account["id"], "username": account["username"],
                "ok": False, "code": code, "message": result.get("message")}
    except WhosError as e:
        db.mark_status(account["id"], "error")
        return {"id": account["id"], "username": account["username"],
                "ok": False, "error": str(e), "code": e.code}
    finally:
        if isinstance(engine, BrowserEngine):
            engine.close()


def main():
    ap = argparse.ArgumentParser(description="whos.tv 批量自动签到")
    ap.add_argument("--id", type=int, nargs="+", default=None, help="指定账号 id 列表")
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--engine", default=config.DEFAULT_ENGINE,
                    choices=["fingerprint", "browser"])
    ap.add_argument("--interval", type=float, default=2.0, help="账号间间隔秒数")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    db = AccountDB(args.db)
    accounts = db.all()
    if args.id:
        ids = set(args.id)
        accounts = [a for a in accounts if a["id"] in ids]

    if not accounts:
        print("数据库为空", file=sys.stderr)
        sys.exit(1)

    results = []
    for i, acc in enumerate(accounts):
        r = signin_one(db, acc, args.engine, dry_run=args.dry_run)
        results.append(r)
        if args.json:
            print(json.dumps(r, ensure_ascii=False))
        else:
            if r.get("dry_run"):
                print(f"[~] {r['username']} (id={r['id']}) proxy={r.get('proxy') or '无'}")
            elif r.get("ok"):
                bonus = r.get("streak_bonus") or 0
                extra = f"+{bonus}" if bonus else ""
                print(f"[+] {r['username']} 签到成功 +{r['points_earned']}{extra} 积分 "
                      f"(连续 {r['streak']} 天)")
            elif r.get("already"):
                print(f"[-] {r['username']} 今日已签到")
            else:
                print(f"[-] {r['username']} 签到失败: "
                      f"{r.get('error') or r.get('message')}")
        if i < len(accounts) - 1:
            time.sleep(args.interval)

    ok = sum(1 for r in results if r.get("ok"))
    already = sum(1 for r in results if r.get("already"))
    print(f"[=] 完成: {ok} 成功 / {already} 已签到 / {len(results) - ok - already} 失败",
          file=sys.stderr)


if __name__ == "__main__":
    main()
