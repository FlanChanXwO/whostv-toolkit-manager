"""whos.tv 注册脚本

无参数运行：自动生成用户名密码注册 1 个账号。
支持 --count 批量、--proxy 指定代理（每个账号轮换使用）、--engine 选择引擎。
库中已有账号时，随机取一个账号的邀请码参与邀请注册。

用法:
  python register.py                          # 注册 1 个
  python register.py --count 5                # 注册 5 个
  python register.py --proxies proxies.txt    # 每个账号轮换代理
  python register.py --proxy http://u:p@host:port
  python register.py --engine browser         # 指纹库被拦时用浏览器引擎
"""
import argparse
import json
import random
import sys
import time

from . import config
from .client import (WhosError, BrowserEngine, FingerprintEngine, create_engine,
                    gen_password, gen_username)
from .db import AccountDB


def load_proxies(path):
    proxies = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                proxies.append(line)
    return proxies


def do_register(db, engine, proxy, invite_code, retries=2):
    last_err = None
    for attempt in range(retries + 1):
        username = gen_username()
        password = gen_password()
        registered = False
        try:
            engine.register(username, password, invite_code=invite_code)
            registered = True
            try:
                profile = engine.profile()
            except Exception as e:
                # 注册已成功，profile 失败也要入库，仅保留基础信息
                last_err = e
                account_id = db.add(
                    username=username, password=password,
                    whos_id=None, nickname=username, invite_code=None,
                    points_balance=None, proxy=proxy,
                )
                db.mark_status(account_id, "ok")
                return {
                    "id": account_id,
                    "username": username, "password": password,
                    "whos_id": None, "invite_code": None, "points": None,
                    "proxy": proxy, "inviter_code": invite_code,
                    "engine": engine.engine_name, "profile_warn": str(e),
                }
            pdata = profile.get("data") if isinstance(profile, dict) else {}
            account_id = db.add(
                username=username,
                password=password,
                whos_id=pdata.get("id"),
                nickname=pdata.get("nickname") or username,
                invite_code=pdata.get("invite_code"),
                points_balance=pdata.get("points_balance", 0),
                proxy=proxy,
            )
            db.mark_status(account_id, "ok")
            return {
                "id": account_id,
                "username": username,
                "password": password,
                "whos_id": pdata.get("id"),
                "invite_code": pdata.get("invite_code"),
                "points": pdata.get("points_balance"),
                "proxy": proxy,
                "inviter_code": invite_code,
                "engine": engine.engine_name,
            }
        except WhosError as e:
            last_err = e
            if registered:
                # 注册成功但响应异常，不重试（账号已存在）
                raise
            if e.code in (401000, 403000):
                time.sleep(2 + attempt * 2)
                continue
            if e.code in (400001, 400014) or (e.code and 400000 <= e.code < 410000):
                # 参数类错误重试换用户名
                time.sleep(1 + attempt)
                continue
            raise
        except Exception as e:
            last_err = e
            if registered:
                raise
            time.sleep(1 + attempt)
    raise WhosError(f"注册失败: {last_err}") from last_err


def main():
    ap = argparse.ArgumentParser(description="whos.tv 批量注册")
    ap.add_argument("--count", type=int, default=1, help="注册数量，默认 1")
    ap.add_argument("--proxy", default=None, help="代理 http://user:pass@host:port 或 socks5://...")
    ap.add_argument("--proxies", default=None, help="代理列表文件，每行一个，轮换使用")
    ap.add_argument("--engine", default=config.DEFAULT_ENGINE,
                    choices=["fingerprint", "browser"], help="请求引擎")
    ap.add_argument("--db", default=config.DB_PATH, help="sqlite 数据库路径")
    ap.add_argument("--interval", type=float, default=3.0, help="每个账号间隔秒数")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    db = AccountDB(args.db)
    proxies = load_proxies(args.proxies) if args.proxies else ([args.proxy] if args.proxy else [])

    results = []
    for i in range(args.count):
        proxy = random.choice(proxies) if proxies else None
        inviter = db.random_inviter()
        invite_code = inviter["invite_code"] if inviter else None
        if invite_code:
            print(f"[*] 使用邀请码 {invite_code}（来自账号 {inviter['username']}）", flush=True)
        else:
            print("[*] 库中无可用邀请码，直接注册", flush=True)

        engine = create_engine(args.engine, proxy=proxy)
        if isinstance(engine, BrowserEngine):
            try:
                engine._ensure()
            except WhosError as e:
                print(f"[-] 浏览器引擎不可用: {e}", file=sys.stderr)
                if args.json:
                    print(json.dumps({"ok": False, "error": str(e)}))
                sys.exit(1)

        try:
            r = do_register(db, engine, proxy, invite_code)
            results.append(r)
            if args.json:
                print(json.dumps(r))
            else:
                print(f"[+] 注册成功 #{r['id']} {r['username']} "
                      f"(whos_id={r['whos_id']}, 积分={r['points']}, "
                      f"邀请码={r['invite_code']}, proxy={proxy or '无'})")
        except WhosError as e:
            results.append({"ok": False, "username": None, "error": str(e), "code": e.code})
            if args.json:
                print(json.dumps(results[-1]))
            else:
                print(f"[-] 注册失败: {e}", file=sys.stderr)
        except Exception as e:
            results.append({"ok": False, "username": None, "error": str(e)})
            if args.json:
                print(json.dumps(results[-1]))
            else:
                print(f"[-] 注册异常: {e}", file=sys.stderr)
        finally:
            if isinstance(engine, BrowserEngine):
                engine.close()
            if i < args.count - 1:
                time.sleep(args.interval)

    ok = sum(1 for r in results if r.get("ok", "id" in r and r["id"]))
    print(f"[=] 完成: {ok}/{len(results)} 成功，库中账号总数 {db.count()}", file=sys.stderr)


if __name__ == "__main__":
    main()
