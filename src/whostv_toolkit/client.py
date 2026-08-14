import io
import json
import time
import random
from urllib.parse import urljoin

from . import config

try:
    from curl_cffi import requests as cf_requests
    HAS_CURL_CFFI = True
except ImportError:
    HAS_CURL_CFFI = False

try:
    from playwright.sync_api import sync_playwright
    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False


class WhosError(Exception):
    def __init__(self, message, code=None, raw=None):
        super().__init__(message)
        self.code = code
        self.raw = raw


def _parse_resp(resp):
    ct = resp.headers.get("content-type", "")
    body = resp.text
    if "application/json" in ct:
        try:
            return json.loads(body)
        except Exception:
            pass
    if resp.status_code == 405 and body.strip() == "Allow: POST":
        return {"code": 405000, "message": body}
    return body


class BaseEngine:
    engine_name = "base"

    def __init__(self, proxy=None, username=None, password=None):
        self.proxy = proxy
        self.username = username
        self.password = password
        self.cookies = {}

    # ---- low level: must be implemented by engine ----
    def request(self, method, path, **kwargs):
        raise NotImplementedError

    # ---- helpers ----
    def _check_ok(self, data, action="操作"):
        if isinstance(data, dict):
            code = data.get("code")
            if code is None:
                return data
            if code == 200000:
                return data
            raise WhosError(data.get("message") or f"{action}失败", code=code, raw=data)
        return data

    def profile(self):
        return self._check_ok(self.request("GET", config.API_PROFILE), "获取资料")

    def signin(self):
        result = self.request("POST", config.API_SIGNIN)
        if isinstance(result, dict) and result.get("code") == 406008:
            return result  # 今日已签到，返回给上层判断
        return self._check_ok(result, "签到")

    def can_search(self, action="search_screenshot"):
        return self._check_ok(
            self.request("GET", config.API_CAN_SEARCH, params={"action": action}),
            "查询积分")

    def register(self, username, password, invite_code=None, share_key=None):
        payload = {"username": username, "password": password}
        if invite_code:
            payload["invite_code"] = invite_code
        if share_key:
            payload["share_key"] = share_key
        data = self._check_ok(
            self.request("POST", config.API_REGISTER, json=payload), "注册")
        self.username, self.password = username, password
        return data

    def login(self, username, password):
        data = self._check_ok(
            self.request("POST", config.API_LOGIN,
                         json={"username": username, "password": password}),
            "登录")
        self.username, self.password = username, password
        return data

    def upload_search(self, image_bytes, filename="frame.jpg", poll=True,
                      poll_timeout=120, poll_interval=2.0):
        files = {"file": (filename, image_bytes, "image/jpeg")}
        url = self.request("POST", config.UPLOAD_SEARCH, files=files)
        if isinstance(url, dict):
            url = url.get("data") or url.get("url") or url.get("message")
        if not isinstance(url, str):
            raise WhosError("上传搜索返回异常", raw=url)
        if url.endswith("/error"):
            raise WhosError("图片无匹配结果", code=404001, raw=url)
        if not poll:
            return url
        # 异步搜索：进入等待页并轮询状态端点，直到拿到结果页
        from urllib.parse import urlparse
        wait_path = urlparse(url).path  # /search-wait/<id>
        if "/search-wait/" not in wait_path:
            return url
        search_id = wait_path.rsplit("/", 1)[-1]
        status_path = f"/search-status/{search_id}"
        deadline = time.time() + poll_timeout
        while time.time() < deadline:
            status = self.request("GET", status_path, headers={
                "X-Requested-With": "XMLHttpRequest"})
            if isinstance(status, str) and status.strip().startswith("http"):
                result_url = status.strip()
                if result_url.endswith("/error"):
                    raise WhosError("图片无匹配结果", code=404001, raw=result_url)
                return result_url
            if isinstance(status, dict) and status.get("code") == 404000:
                raise WhosError("搜索任务不存在或已过期", code=404000)
            time.sleep(poll_interval)
        raise WhosError("搜索超时", code=408000)

    def text_search(self, query, page=1):
        path = config.SEARCH_RESULT if page <= 1 else f"/result/page-{page}"
        return self.request("GET", path, params={"search": query})

    def search_img_result(self, result_url):
        """解析图片搜索结果页，提取候选番号列表。"""
        import re
        html = self.request("GET", result_url)
        if not isinstance(html, str):
            return []
        codes = []
        seen = set()
        for m in re.finditer(r'href="/videos/([a-z0-9\-]+)"', html):
            code = m.group(1)
            if code not in seen:
                seen.add(code)
                codes.append({"code": code, "url": f"{config.BASE_URL}/videos/{code}"})
        return codes


class FingerprintEngine(BaseEngine):
    """基于 curl_cffi 的 TLS 指纹模拟引擎，支持代理。"""

    engine_name = "fingerprint"

    def __init__(self, proxy=None, username=None, password=None,
                 impersonate=None, fingerprints=None):
        super().__init__(proxy, username, password)
        self.impersonate = impersonate or config.DEFAULT_ENGINE_FALLBACK_FINGERPRINT
        self.fingerprints = fingerprints or config.FINGERPRINTS
        self._session = None

    @staticmethod
    def test_connectivity(proxy=None, impersonate=None, timeout=8):
        if not HAS_CURL_CFFI:
            return None
        for fp in [impersonate] + config.FINGERPRINTS if impersonate else config.FINGERPRINTS:
            if not fp:
                continue
            try:
                r = cf_requests.get(config.BASE_URL, impersonate=fp, timeout=timeout,
                                    proxies=_proxy_map(proxy))
                if r.status_code == 200:
                    return fp
            except Exception:
                continue
        return None

    def _get_session(self):
        if self._session is None:
            if not HAS_CURL_CFFI:
                raise WhosError("未安装 curl_cffi，无法使用指纹引擎")
            self._session = cf_requests.Session(impersonate=self.impersonate)
            if self.proxy:
                self._session.proxies.update(_proxy_map(self.proxy))
        return self._session

    def request(self, method, path, **kwargs):
        s = self._get_session()
        url = urljoin(config.BASE_URL, path)
        try:
            resp = s.request(method, url, timeout=(10, 30), **kwargs)
        except Exception as e:
            raise WhosError(f"请求失败({type(e).__name__}: {str(e)[:80]})")
        return _parse_resp(resp)


class BrowserEngine(BaseEngine):
    """基于 playwright 真实浏览器页面内 fetch 的引擎（100% 浏览器指纹，
    cookie 由浏览器自动管理），作为指纹库被拦截时的兜底。"""

    engine_name = "browser"

    def __init__(self, proxy=None, username=None, password=None):
        super().__init__(proxy, username, password)
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None

    def _ensure(self):
        if self._page is not None:
            return
        if not HAS_PLAYWRIGHT:
            raise WhosError("未安装 playwright，无法使用浏览器引擎")
        self._pw = sync_playwright().start()
        proxy_cfg = None
        if self.proxy:
            from urllib.parse import urlsplit
            u = urlsplit(self.proxy)
            server = f"{u.scheme}://{u.hostname}"
            if u.port:
                server += f":{u.port}"
            proxy_cfg = {"server": server}
            if u.username:
                proxy_cfg["username"] = u.username
            if u.password:
                proxy_cfg["password"] = u.password
        self._browser = self._pw.chromium.launch(headless=True)
        self._context = self._browser.new_context(proxy=proxy_cfg)
        self._page = self._context.new_page()
        self._page.goto(config.BASE_URL, wait_until="domcontentloaded", timeout=45000)

    def request(self, method, path, **kwargs):
        self._ensure()
        url = urljoin(config.BASE_URL, path)
        headers = kwargs.pop("headers", {})
        params = kwargs.pop("params", None)
        if params:
            from urllib.parse import urlencode
            sep = "&" if "?" in url else "?"
            url += sep + urlencode(params)
        files = kwargs.pop("files", None)
        json_body = kwargs.pop("json", None)
        data = kwargs.pop("data", None)
        js = """
        async (args) => {
            const {url, method, headers, jsonBody, data, file} = args;
            const opts = {method, headers, credentials: 'include'};
            if (file) {
                const buf = new Uint8Array(file.base64.length / 4 * 3);
                // base64 -> bytes (较简单方式)
                const bin = atob(file.base64);
                const bytes = new Uint8Array(bin.length);
                for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
                const fd = new FormData();
                fd.append(file.field, new Blob([bytes], {type: file.mime}), file.name);
                opts.body = fd;
            } else if (jsonBody !== null && jsonBody !== undefined) {
                opts.body = JSON.stringify(jsonBody);
                opts.headers['Content-Type'] = 'application/json';
            } else if (data !== null && data !== undefined) {
                opts.body = data;
            }
            const resp = await fetch(url, opts);
            const ct = resp.headers.get('content-type') || '';
            const text = await resp.text();
            let parsed = text;
            if (ct.includes('application/json')) {
                try { parsed = JSON.parse(text); } catch (e) {}
            }
            return {status: resp.status, ct, body: parsed};
        }
        """
        try:
            file_arg = None
            if files:
                fname0, fmeta = list(files.items())[0]
                ffile_name, fbytes, fmime = fmeta
                file_arg = {
                    "base64": _b64(fbytes),
                    "mime": fmime,
                    "name": ffile_name,
                    "field": fname0,
                }
            result = self._page.evaluate(js, {
                "url": url,
                "method": method,
                "headers": headers,
                "jsonBody": json_body,
                "data": data,
                "file": file_arg,
            })
        except Exception as e:
            raise WhosError(f"浏览器请求失败: {str(e)[:120]}")
        if result.get("status") == 401:
            raise WhosError("未登录或会话过期", code=401000)
        if method in ("POST", "PUT", "PATCH") and path in (
                config.API_LOGIN, config.API_REGISTER):
            # 等待会话 cookie 落地
            time.sleep(1.2)
        return result["body"]

    def close(self):
        try:
            if self._page:
                self._page.close()
            if self._context:
                self._context.close()
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._page = self._context = self._browser = self._pw = None


def _b64(data):
    import base64
    return base64.b64encode(data).decode()


def _proxy_map(proxy):
    if not proxy:
        return {}
    if proxy.startswith(("socks5", "socks4")):
        return {"http": proxy, "https": proxy}
    return {"http": proxy, "https": proxy}


def create_engine(engine=None, proxy=None, username=None, password=None,
                  impersonate=None):
    engine = engine or config.DEFAULT_ENGINE
    if engine == "fingerprint":
        return FingerprintEngine(proxy, username, password, impersonate=impersonate)
    if engine == "browser":
        return BrowserEngine(proxy, username, password)
    raise WhosError(f"未知引擎: {engine}")


def gen_username():
    syllables = ["k", "s", "t", "n", "h", "m", "y", "r", "w", "g", "z", "d", "b",
                 "p", "ka", "ki", "sa", "shi", "ta", "na", "ha", "ma", "ya", "ra",
                 "wa", "ga", "za", "da", "ba", "pa", "mo", "no", "ro", "ku", "me"]
    name = "".join(random.choice(syllables) for _ in range(random.randint(3, 5)))
    name += str(random.randint(100, 9999))
    return name


def gen_password(length=12):
    chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@#$%"
    return "".join(random.SystemRandom().choice(chars) for _ in range(length))


def compress_image(image_bytes, max_bytes=4_000_000, max_edge=2560, quality=82):
    """简易压缩：超限时用 PIL 缩放+降质。返回压缩后 bytes。"""
    if len(image_bytes) <= max_bytes:
        return image_bytes
    try:
        from PIL import Image
    except ImportError:
        return image_bytes
    img = Image.open(io.BytesIO(image_bytes))
    img = img.convert("RGB")
    w, h = img.size
    if max(w, h) > max_edge:
        scale = max_edge / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    for q in range(quality, 40, -8):
        buf.seek(0)
        buf.truncate()
        img.save(buf, "JPEG", quality=q)
        if buf.tell() <= max_bytes:
            break
    return buf.getvalue()
