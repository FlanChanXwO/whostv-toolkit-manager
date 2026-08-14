"""统一 CLI 入口：uv run whostv [manager|register|signin] ..."""
import argparse
import sys


def main():
    ap = argparse.ArgumentParser(
        prog="whostv",
        description="Whos Toolkit 统一命令入口",
    )
    sub = ap.add_subparsers(dest="cmd", metavar="command")

    p_manager = sub.add_parser("manager", help="启动 WebUI 面板")
    p_manager.add_argument("--host", default="127.0.0.1")
    p_manager.add_argument("--port", type=int, default=8000)
    p_manager.add_argument("--db", default=None)
    p_manager.add_argument("--engine", default=None,
                           choices=["fingerprint", "browser"])

    p_register = sub.add_parser("register", help="批量注册")
    p_register.add_argument("--count", type=int, default=1)
    p_register.add_argument("--proxy", default=None)
    p_register.add_argument("--proxies", default=None)
    p_register.add_argument("--engine", default=None,
                            choices=["fingerprint", "browser"])
    p_register.add_argument("--db", default=None)
    p_register.add_argument("--interval", type=float, default=3.0)
    p_register.add_argument("--json", action="store_true")

    p_signin = sub.add_parser("signin", help="自动签到")
    p_signin.add_argument("--id", type=int, nargs="+", default=None)
    p_signin.add_argument("--db", default=None)
    p_signin.add_argument("--engine", default=None,
                          choices=["fingerprint", "browser"])
    p_signin.add_argument("--interval", type=float, default=2.0)
    p_signin.add_argument("--dry-run", action="store_true")
    p_signin.add_argument("--json", action="store_true")

    # 无子命令时默认 manager：`uv run whostv --port 8003` → manager --port 8003
    if len(sys.argv) == 1 or (len(sys.argv) > 1 and sys.argv[1] not in
                              ("manager", "register", "signin", "-h", "--help")):
        sys.argv.insert(1, "manager")

    args = ap.parse_args()

    from . import config

    if args.cmd == "manager":
        from .manager import main as manager_main
        sys.argv = ["whostv-manager"]
        if args.host:
            sys.argv += ["--host", args.host]
        if args.port:
            sys.argv += ["--port", str(args.port)]
        if args.db:
            sys.argv += ["--db", args.db]
        if args.engine:
            sys.argv += ["--engine", args.engine]
        manager_main()

    elif args.cmd == "register":
        from .register import main as register_main
        sys.argv = ["whostv-register"]
        for opt, val in (("--count", args.count), ("--proxy", args.proxy),
                         ("--proxies", args.proxies), ("--engine", args.engine),
                         ("--db", args.db), ("--interval", args.interval)):
            if val is not None:
                sys.argv += [str(opt), str(val)]
        if args.json:
            sys.argv.append("--json")
        register_main()

    elif args.cmd == "signin":
        from .signin import main as signin_main
        sys.argv = ["whostv-signin"]
        if args.id:
            sys.argv += ["--id"] + [str(i) for i in args.id]
        for opt, val in (("--db", args.db), ("--engine", args.engine),
                         ("--interval", args.interval)):
            if val is not None:
                sys.argv += [str(opt), str(val)]
        if args.dry_run:
            sys.argv.append("--dry-run")
        if args.json:
            sys.argv.append("--json")
        signin_main()

    else:
        ap.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
