#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inline Douyin downloader -- Playwright browser + video element capture.

Replaces the external ``run.py`` subprocess dependency (v0.2). The strategy:

  1. Open the video URL in a real Chromium (with cookies/UA injection).
  2. Wait up to ``video_load_timeout`` seconds for the XGPlayer to populate
     ``<video>.currentSrc``. Douyin delivers the mp4 through React hydration
     after the initial HTML, so ``wait_for_domcontentloaded`` alone is not
     enough.
  3. Read ``currentSrc`` from the ``<video>`` element. We get NO metadata
     (author / desc / music / stats). All author/title fields in the returned
     dict come from what the worker can parse from the URL + filename alone.
  4. Download the mp4 with plain ``urllib`` using ``Referer``/``Origin``
     headers. No X-Bogus / no signed API needed.

Profile list (``fetch_profile_videos``) still uses ``page.on("response")``
against the like/postfeed API, same as the old subprocess browser-fallback.

Output layout matches the external downloader::

    <download_dir>/<author_sec_uid|unknown>/<mode>/<date_title_id>/

so the worker's downstream ``find_media_files()`` -> transcribe -> Obsidian
chain works unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Page, TimeoutError as PWTimeout, sync_playwright

try:
    from scripts.utils import is_placeholder_src as _is_placeholder_src
except ImportError:  # 独立运行兜底
    def _is_placeholder_src(src: str) -> bool:
        s = (src or "").lower()
        if not s:
            return True
        if "uuu_265.mp4" in s or "douyinstatic.com" in s:
            return True
        if s.split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp")):
            return True
        return False

logger = logging.getLogger(__name__)

# CDN hosts that serve raw mp4 without signature -- just Referer/Origin.
_DOWNLOAD_HOSTS = ("douyinvod.com", "iesdouyinvod.com", "bytecdn.cn")
_SKIP_HOSTS = ("aweme/v1/play",)  # requires X-Bogus / signed params

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


class DouyinDownloader:
    def __init__(
        self,
        cookies: dict[str, str],
        download_dir: str,
        user_agent: str = DEFAULT_UA,
        headless: bool = True,
        video_load_timeout: int = 25,
        proxy: str = "",
        reuse_edge_user_data: bool = False,
        edge_user_data_src: str | None = None,
        edge_exe_path: str | None = None,
        edge_debug_port: int = 9225,
    ):
        self.cookies = cookies
        self.download_dir = download_dir
        self.user_agent = user_agent
        self.headless = headless
        self.video_load_timeout = video_load_timeout
        self.proxy = proxy  # 形如 "http://127.0.0.1:7890"，空字符串表示不用代理
        # 2026-07-30: Edge 复用方案 — 启动临时 msedge 复用用户 Edge 已登录态,
        # 解决 "cookies.local.json 缺失 / 已过期" 问题. 不打扰用户 Edge 主窗口.
        self.reuse_edge_user_data = reuse_edge_user_data
        # 动态定位 Edge User Data（LOCALAPPDATA 环境变量），避免硬编码本机用户名
        _local_appdata = os.environ.get("LOCALAPPDATA", "")
        self.edge_user_data_src = edge_user_data_src or (
            str(Path(_local_appdata) / "Microsoft" / "Edge" / "User Data")
            if _local_appdata
            else r"C:\Users\<USER>\AppData\Local\Microsoft\Edge\User Data"
        )
        self.edge_exe_path = edge_exe_path or (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        )
        self.edge_debug_port = edge_debug_port
        self._playwright = None
        self._browser = None
        self._context = None
        self._edge_proc: subprocess.Popen | None = None
        self._edge_tmp_dir: Path | None = None

    # -- lifecycle ------------------------------------------------------------
    def launch(self) -> None:
        if self.reuse_edge_user_data:
            self._launch_via_edge_reuse()
            return
        self._playwright = sync_playwright().start()
        launch_kwargs = {
            "headless": self.headless,
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        if self.proxy:
            launch_kwargs["proxy"] = {"server": self.proxy}
            logger.info("抖音下载器：使用代理 %s", self.proxy)
        self._browser = self._playwright.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(
            user_agent=self.user_agent,
            locale="zh-CN",
            viewport={"width": 1280, "height": 800},
            extra_http_headers={
                "Referer": "https://www.douyin.com/",
                "Origin": "https://www.douyin.com",
            },
        )
        self._inject_cookies(self._context, self.cookies)
        self._context.set_default_timeout(60_000)
        logger.info("抖音下载器：浏览器已启动（headless=%s）", self.headless)

    def _pick_free_debug_port(self, preferred: int) -> int:
        """若优先端口被占用，则向上探测一个空闲端口（避免多 worker/GUI 并行冲突）。"""
        import socket

        for port in range(preferred, preferred + 20):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", port))
                    return port
                except OSError:
                    continue
        return preferred

    def _launch_via_edge_reuse(self) -> None:
        """启动临时 msedge 复用 Edge 已登录 User Data, 通过 CDP 连接.

        关键点:
          - 复制 Edge User Data 关键文件到临时目录 (避开 Cache/Storage 等大文件)
          - 启动 msedge headless 实例 (不复用 Edge 主进程, 不打扰用户)
          - Playwright connect_over_cdp 连过去, 用 Edge 的 context (cookies 全在)
          - Network\\Cookies 被 lock 时跳过 (因为 cookies 已在 Edge 内存, 不影响本次)
        """
        edge_src = Path(self.edge_user_data_src)
        if not edge_src.exists():
            raise FileNotFoundError(f"Edge User Data 不存在: {edge_src}")
        edge_exe = Path(self.edge_exe_path)
        if not edge_exe.exists():
            raise FileNotFoundError(f"msedge.exe 不存在: {edge_exe}")

        # 1. 准备临时 user data 目录
        tmp_root = Path(tempfile.gettempdir()) / f"edge_ud_reuse_{os.getpid()}"
        if tmp_root.exists():
            shutil.rmtree(tmp_root, ignore_errors=True)
        tmp_root.mkdir(parents=True, exist_ok=True)
        self._edge_tmp_dir = tmp_root
        logger.info("Edge 复用: 准备临时 user data %s", tmp_root)

        # 2. 复制关键文件 (Network\Cookies 被 lock 时跳过, 仍有 Local State/Preferences)
        needed = [
            "Local State",
            "Default\\Network\\Cookies",
            "Default\\Network\\Cookies-journal",
            "Default\\Network\\TransportSecurity",
            "Default\\Network\\Network Persistent State",
            "Default\\Secure Preferences",
            "Default\\Preferences",
            "Default\\Login Data",
            "Default\\Login Data For Account",
        ]
        copied = 0
        for rel in needed:
            s = edge_src / rel
            d = tmp_root / rel
            if not s.exists():
                continue
            d.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(s, d)
                copied += 1
            except (PermissionError, OSError) as e:
                logger.warning("Edge 复用: 跳过 %s (%s)", rel, e)
        logger.info("Edge 复用: 复制 %d 个文件", copied)

        # 3. 启动 msedge headless + remote debugging（端口冲突时自动换空闲端口）
        self.edge_debug_port = self._pick_free_debug_port(self.edge_debug_port)
        cmd = [
            str(edge_exe),
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--window-position=-32000,-32000",
            "--window-size=1,1",
            f"--remote-debugging-port={self.edge_debug_port}",
            f"--user-data-dir={tmp_root}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        logger.info("Edge 复用: 启动 msedge @ 127.0.0.1:%d", self.edge_debug_port)
        self._edge_proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        # 4. 等 DevTools /json/version 上线 (最多 15s)
        cdp_url = f"http://127.0.0.1:{self.edge_debug_port}"
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(cdp_url + "/json/version", timeout=1) as r:
                    if r.status == 200:
                        logger.info("Edge 复用: DevTools 上线")
                        break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            self._edge_proc.terminate()
            raise RuntimeError(
                f"Edge 复用: DevTools 15s 内未上线 ({cdp_url})"
            )

        # 5. Playwright connect_over_cdp
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.connect_over_cdp(cdp_url)
        if self._browser.contexts:
            # Edge 临时实例启动时会自动恢复 Default context (有 cookies)
            self._context = self._browser.contexts[0]
        else:
            # 防御性: 没 context 时新建
            self._context = self._browser.new_context(
                user_agent=self.user_agent,
                locale="zh-CN",
                viewport={"width": 1280, "height": 800},
                extra_http_headers={
                    "Referer": "https://www.douyin.com/",
                    "Origin": "https://www.douyin.com",
                },
            )
        self._context.set_default_timeout(60_000)
        logger.info("Edge 复用: 连接成功, version=%s", self._browser.version)

    def close(self) -> None:
        # Edge 复用模式: 先关临时 msedge, 再关 Playwright (顺序很重要)
        if self._edge_proc is not None:
            try:
                self._edge_proc.terminate()
                self._edge_proc.wait(timeout=5)
                logger.info("抖音下载器: 临时 msedge 已关闭")
            except Exception:
                try:
                    self._edge_proc.kill()
                except Exception:
                    pass
            self._edge_proc = None

        # connect_over_cdp 模式下, _browser.close() 不会关远端 msedge, 没事
        for obj, name in (
            (self._context, "context"),
            (self._browser, "browser"),
            (self._playwright, "playwright"),
        ):
            if obj is None:
                continue
            try:
                obj.close() if name != "playwright" else obj.stop()
            except Exception:
                pass
            logger.info("抖音下载器：%s 已关闭", name)

        # 清理临时 user data
        if self._edge_tmp_dir is not None:
            try:
                shutil.rmtree(self._edge_tmp_dir, ignore_errors=True)
            except Exception:
                pass
            self._edge_tmp_dir = None

    # -- login & cookie management --------------------------------------------
    @staticmethod
    def check_cookies_valid(cookies: dict[str, str]) -> bool:
        """Quick check whether cookies still work -- open /user/self, see if we get real content."""
        if not cookies or not cookies.get("sessionid"):
            return False
        from playwright.sync_api import sync_playwright as _sp
        try:
            with _sp() as p:
                browser = p.chromium.launch(headless=True)
                ctx = browser.new_context()
                DouyinDownloader._inject_cookies(ctx, cookies)
                page = ctx.new_page()
                try:
                    page.goto("https://www.douyin.com/user/self", wait_until="domcontentloaded", timeout=15_000)
                except PWTimeout:
                    pass
                page.wait_for_timeout(2000)
                url = page.url
                browser.close()
                if "login" in url.lower() or "passport" in url.lower():
                    return False
                return "/user/" in url
        except Exception:
            return False

    @staticmethod
    def login_interactive(cookie_save_path: str) -> dict[str, str]:
        """Open visible browser, let user scan QR to login, extract and save cookies."""
        import json as _json
        from playwright.sync_api import sync_playwright as _sp

        print("\n" + "=" * 50)
        print("  需要登录抖音")
        print("  即将打开浏览器，请用抖音 APP 扫码登录")
        print("  登录成功后浏览器会自动关闭")
        print("=" * 50 + "\n")

        cookies: dict[str, str] = {}
        with _sp() as p:
            browser = p.chromium.launch(headless=False, args=["--disable-blink-features=AutomationControlled"])
            ctx = browser.new_context(
                user_agent=DEFAULT_UA,
                locale="zh-CN",
                viewport={"width": 1280, "height": 800},
            )
            page = ctx.new_page()
            try:
                page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=30_000)
            except PWTimeout:
                pass

            print("[等待] 请在浏览器中扫码登录抖音...")
            print("[提示] 登录成功并检测到登录 Cookie 后，等待 3 秒自动继续；最多等待 5 分钟\n")

            import time as _time
            timeout_seconds = 300
            started = _time.time()
            deadline = started + timeout_seconds
            logged_in = False
            last_report = -1
            while _time.time() < deadline:
                _time.sleep(2)
                try:
                    current_cookies = ctx.cookies()
                except Exception as exc:
                    print(f"[错误] 无法读取浏览器 Cookie（窗口可能已关闭）：{exc}")
                    break
                cookie_names = {str(c.get("name", "")): str(c.get("value", "")) for c in current_cookies if c.get("value")}
                if cookie_names.get("sessionid") or cookie_names.get("sid_guard"):
                    print("[OK] 已检测到登录 Cookie，等待 3 秒让会话写入完整...")
                    _time.sleep(3)
                    try:
                        current_cookies = ctx.cookies()
                    except Exception:
                        current_cookies = []
                    cookie_names = {str(c.get("name", "")): str(c.get("value", "")) for c in current_cookies if c.get("value")}
                    if cookie_names.get("sessionid") or cookie_names.get("sid_guard"):
                        logged_in = True
                        break
                elapsed = int(_time.time() - started)
                if elapsed // 10 != last_report:
                    last_report = elapsed // 10
                    print(f"  已等待 {elapsed} 秒，仍在等待扫码/登录...")

            if not logged_in:
                print(f"[超时] {timeout_seconds // 60} 分钟内未检测到登录 Cookie，请重试")
                browser.close()
                return {}

            all_cookies = ctx.cookies()
            for c in all_cookies:
                name = c.get("name", "")
                value = c.get("value", "")
                if value:
                    cookies[name] = value

            browser.close()

        if cookies:
            save_path = Path(cookie_save_path)
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_path.write_text(_json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[OK] Cookie 已保存到 {save_path}")
            print(f"[OK] 获取到 {len(cookies)} 个 cookie，包含 sessionid: {'sessionid' in cookies}")

        return cookies

    # -- cookies ---------------------------------------------------------------
    @staticmethod
    def _inject_cookies(context, cookies: dict[str, str]) -> None:
        entries = []
        for name, value in cookies.items():
            if not value:
                continue
            entries.append(
                {
                    "name": name,
                    "value": str(value),
                    "domain": ".douyin.com",
                    "path": "/",
                    "httpOnly": False,
                    "secure": True,
                    "sameSite": "Lax",
                }
            )
        context.add_cookies(entries)

    # -- URL classification ---------------------------------------------------
    @staticmethod
    def classify_url(url: str) -> str:
        from scripts.utils import classify_douyin_url
        return classify_douyin_url(url)

    def resolve_short_url(self, url: str) -> str:
        """Open short link, wait for redirect, return final URL."""
        page = self._context.new_page()
        try:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=20_000)
            except PWTimeout:
                pass
            time.sleep(3)
            return page.url
        finally:
            page.close()

    # -- video page extraction ------------------------------------------------
    def fetch_video_page(self, aweme_id: str) -> dict[str, Any] | None:
        """Navigate to /video/{aweme_id}, wait for player, return dict with video URLs + stats."""
        page = self._context.new_page()
        captured_media_urls: list[str] = []
        api_video_data: list[dict] = []
        url = f"https://www.douyin.com/video/{aweme_id}"
        logger.info("抖音下载器：正在抓取视频页 %s", url)

        def _on_response(response) -> None:
            response_url = response.url
            if "aweme/v1/web/aweme/detail" in response_url and "aweme_id=" in response_url:
                try:
                    body = response.json()
                    aweme = body.get("aweme_detail") or {}
                    if aweme.get("aweme_id"):
                        api_video_data.append(aweme)
                        logger.info("拦截到 aweme/detail API，aweme_id=%s", aweme.get("aweme_id"))
                except Exception as exc:
                    # 解析失败时静默降级到 DOM 抓取仍是预期行为，但记录原因，便于定位抖音接口变化
                    logger.debug("解析 aweme/detail 响应失败: %s (url=%s)", exc, response_url[:160])
                return
            if _is_downloadable_media_url(response_url):
                captured_media_urls.append(response_url)
                return
            try:
                content_type = (response.headers.get("content-type") or "").lower()
            except Exception:
                content_type = ""
            if "video/" in content_type and response_url.startswith("http"):
                captured_media_urls.append(response_url)

        page.on("response", _on_response)
        try:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            except PWTimeout:
                logger.warning("视频页跳转超时: %s", url)

            for _ in range(32):
                if api_video_data:
                    break
                page.wait_for_timeout(250)
            if api_video_data:
                logger.info("aweme/detail API 已就绪")

            # 1) aweme/detail API (most reliable)
            if api_video_data:
                aweme = api_video_data[0]
                video = aweme.get("video") or {}
                play_addr = video.get("play_addr") or {}
                urls = play_addr.get("url_list") or []
                for br in video.get("bit_rate") or []:
                    pa = br.get("play_addr") or {}
                    urls.extend(pa.get("url_list") or [])
                real_urls = [u for u in urls if u.startswith("http") and not _is_placeholder_src(u)]
                if real_urls:
                    logger.info("从 aweme/detail API 提取到视频 URL: %s", real_urls[0][:120])
                    stats = aweme.get("statistics") or {}
                    return {
                        "aweme_id": str(aweme.get("aweme_id") or aweme_id),
                        "video": {"play_addr": {"url_list": real_urls}},
                        "desc": aweme.get("desc", ""),
                        "author": (aweme.get("author") or {}).get("nickname", ""),
                        "author_sec_uid": (aweme.get("author") or {}).get("sec_uid", ""),
                        "create_time": aweme.get("create_time", 0),
                        "digg_count": stats.get("digg_count", 0),
                        "comment_count": stats.get("comment_count", 0),
                        "share_count": stats.get("share_count", 0),
                        "collect_count": stats.get("collect_count", 0),
                    }

            # 2) _ROUTER_DATA fallback
            router_data = self._extract_router_data(page)
            if router_data:
                downloaded = router_data
                video_url = router_data.get("video_url")
                logger.info("_ROUTER_DATA 提取成功，URL: %s", (video_url or "")[:120])
            else:
                downloaded = self._read_video_element(page, captured_media_urls)
                video_url = None
                if downloaded:
                    video_url = downloaded.get("video_url")
                    logger.info("_read_video_element 返回 URL: %s", (video_url or "")[:120])
                    if video_url and _is_placeholder_src(video_url):
                        logger.info("URL 被识别为占位符，丢弃: %s", video_url[:120])
                        video_url = None

                if not video_url:
                    video_url = _first_downloadable_media_url(captured_media_urls)
                    if video_url:
                        logger.info("从 captured_media_urls 获取到 URL: %s", video_url[:120])

            if not video_url:
                logger.warning("所有方式均无法获取视频: %s", aweme_id)
                return None

            return {
                "aweme_id": aweme_id,
                "desc": downloaded.get("description", "") if downloaded else "",
                "author": downloaded.get("author_name", "unknown") if downloaded else "unknown",
                "author_sec_uid": downloaded.get("author_sec_uid", "unknown") if downloaded else "unknown",
                "duration_ms": 0,
                "create_time": 0,
                "video": {"play_addr": {"url_list": [video_url]}},
                "is_private": False,
                "is_delete": False,
                "exception": False,
                "exception_type": None,
            }
        finally:
            page.close()

    def _extract_router_data(self, page: Page) -> dict[str, Any] | None:
        try:
            result = page.evaluate("""() => {
                const data = window._ROUTER_DATA;
                if (!data || !data.loaderData) return null;
                for (const key of Object.keys(data.loaderData)) {
                    const vi = data.loaderData[key]?.videoInfoResolved;
                    if (!vi?.item_list?.length) continue;
                    const item = vi.item_list[0];
                    const urls = item?.video?.play_addr?.url_list;
                    if (!urls?.length) continue;
                    return JSON.stringify({
                        video_url: urls[0],
                        desc: item.desc || '',
                        author: item.author?.nickname || 'unknown',
                        author_sec_uid: item.author?.sec_uid || 'unknown',
                    });
                }
                return null;
            }""")
            if not result:
                return None
            data = json.loads(result)
            url = data.get("video_url", "")
            if not url or not url.startswith("http") or _is_placeholder_src(url):
                return None
            logger.info("从 _ROUTER_DATA 提取到视频 URL")
            return data
        except Exception:
            logger.exception("_ROUTER_DATA 提取失败")
            return None

    def _read_video_element(
        self, page: Page, captured_media_urls: list[str] | None = None
    ) -> dict[str, Any] | None:
        cutoff = time.time() + self.video_load_timeout
        last_src = ""
        while time.time() < cutoff:
            captured_url = _first_downloadable_media_url(captured_media_urls or [])
            if captured_url:
                return {"video_url": captured_url}
            try:
                info = page.evaluate(
                    "() => { "
                    "const v = document.querySelector('video'); "
                    "if (!v) return null; "
                    "const src = v.currentSrc || v.src; "
                    "if (!src) return null; "
                    "const titleRaw = document.title || ''; "
                    "const desc = titleRaw.replace(/\\s*[\\-|—]\\s*抖音\\s*$/i, '').trim(); "
                    "let authorName = '', authorSecUid = ''; "
                    "try { "
                    "  const ld = JSON.parse(document.querySelector('script[type=\"application/ld+json\"]').textContent); "
                    "  const crumbs = ld.itemListElement || []; "
                    "  if (crumbs.length >= 2) { "
                    "    authorName = crumbs[1].name || ''; "
                    "    const itemUrl = crumbs[1].item || ''; "
                    "    const m = itemUrl.match(/\\/user\\/([A-Za-z0-9_-]{10,})/); "
                    "    if (m) authorSecUid = m[1]; "
                    "  } "
                    "} catch (e) {} "
                    "return { "
                    "video_url: src, "
                    "description: desc, "
                    "author_name: authorName, "
                    "author_sec_uid: authorSecUid, "
                    "}; "
                    "}"
                )
                if info and info.get("video_url"):
                    src = info["video_url"]
                    if _is_downloadable_media_url(src):
                        return info
                last_src = info.get("video_url", "") if info else ""
            except Exception as exc:
                # 页面求值偶发失败是正常的（DOM 还没就绪），仅记录到 debug，避免刷屏
                logger.debug("读取 <video> 元素失败，将重试: %s", exc)
            time.sleep(0.75)
        captured_url = _first_downloadable_media_url(captured_media_urls or [])
        if captured_url:
            return {"video_url": captured_url}
        if last_src and _is_downloadable_media_url(last_src):
            return {"video_url": last_src}
        logger.warning("未能从页面提取到可下载的视频地址（<video> 轮询 %ss 超时且无拦截到的媒体URL）", self.video_load_timeout)
        return None

    # -- resolve /user/self -> real sec_uid -----------------------------------
    def resolve_self_secuid(self) -> str:
        """Open /user/self and extract the logged-in user's real sec_uid."""
        page = self._context.new_page()
        sec_uid = ""

        captured_sec_uids: list[str] = []
        def _on_response(response):
            url = response.url
            m = re.search(r"sec_user_id=(MS4wLjAB[A-Za-z0-9_-]+)", url)
            if m:
                captured_sec_uids.append(m.group(1))
        page.on("response", _on_response)

        try:
            try:
                page.goto("https://www.douyin.com/user/self?showTab=like",
                          wait_until="domcontentloaded", timeout=20_000)
            except PWTimeout:
                pass
            time.sleep(3)

            if captured_sec_uids:
                sec_uid = captured_sec_uids[0]

            if not sec_uid:
                m = re.search(r"/user/(MS4wLjAB[A-Za-z0-9_-]{10,})", page.url)
                if m:
                    sec_uid = m.group(1)

            if not sec_uid:
                html = page.content()
                matches = re.findall(r"MS4wLjAB[A-Za-z0-9_-]{20,}", html)
                if matches:
                    sec_uid = max(set(matches), key=len)

        finally:
            page.close()
        return sec_uid

    # -- profile fetch (like list) --------------------------------------------
    def fetch_profile_videos(
        self,
        sec_uid: str,
        mode: str = "like",
        max_items: int = 0,
        max_scrolls: int = 12,
        existing_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Open /user/{sec_uid}, intercept like-list API, scroll to paginate."""
        import random as _random
        page = self._context.new_page()
        target_url = f"https://www.douyin.com/user/{sec_uid}"
        known = existing_ids or set()

        api_responses: list[dict] = []

        def _on_response(response):
            url = response.url
            if "/aweme/v1/web/aweme/post/" in url or "/aweme/v1/web/aweme/favorite/" in url:
                try:
                    body = response.body()
                    api_responses.append(json.loads(body.decode("utf-8")))
                except Exception:
                    pass

        page.on("response", _on_response)
        try:
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
            except PWTimeout:
                logger.warning("主页跳转超时: %s", target_url)
            for _ in range(20):
                time.sleep(_random.uniform(0.3, 0.8))
                if api_responses:
                    break
            scroll = 0
            while scroll < max_scrolls:
                prev_response_count = len(api_responses)
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                time.sleep(_random.uniform(1.5, 4.0))
                scroll += 1
                if known and len(api_responses) > prev_response_count:
                    latest = api_responses[-1]
                    page_ids = [
                        p.get("aweme_id", "")
                        for p in (latest.get("aweme_list") or [])
                        if p.get("aweme_id")
                    ]
                    if page_ids and all(aid in known for aid in page_ids):
                        break
        finally:
            page.close()

        return self._items_from_profile_response(
            api_responses, max_items, sec_uid, existing_ids=existing_ids or set()
        )

    @staticmethod
    def _items_from_profile_response(
        responses: list[dict],
        max_items: int,
        sec_uid: str,
        existing_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Parse API responses into downloadable items, with stats."""
        items: list[dict] = []
        seen: set[str] = set()
        known = existing_ids or set()
        hit_known = False
        for resp in responses:
            for post in resp.get("aweme_list", []) or []:
                aid = post.get("aweme_id", "")
                if not aid or aid in seen:
                    continue
                if aid in known:
                    hit_known = True
                    break
                seen.add(aid)
                video_block = post.get("video") or {}
                addr = video_block.get("play_addr") or {}
                url_list = addr.get("url_list") or []
                if not url_list:
                    continue
                stats = post.get("statistics") or {}
                items.append(
                    {
                        "aweme_id": aid,
                        "desc": post.get("desc", ""),
                        "author": (post.get("author") or {}).get("nickname", "unknown"),
                        "author_sec_uid": sec_uid,
                        "create_time": post.get("create_time", 0),
                        "video": {"play_addr": {"url_list": url_list}},
                        "is_private": post.get("private_status") != 0,
                        "digg_count": stats.get("digg_count", 0),
                        "comment_count": stats.get("comment_count", 0),
                        "share_count": stats.get("share_count", 0),
                        "collect_count": stats.get("collect_count", 0),
                    }
                )
                if max_items > 0 and len(items) >= max_items:
                    break
            if hit_known or (max_items > 0 and len(items) >= max_items):
                break
        return items

    # -- download helpers ------------------------------------------------------
    def download_video(self, aweme_data: dict[str, Any], save_dir: Path) -> Path | None:
        url_list, headers = self._pick_download_url(aweme_data)
        if not url_list:
            logger.warning("未找到可下载地址: %s", aweme_data.get("aweme_id"))
            return None

        aweme_id = str(aweme_data.get("aweme_id", "unknown"))
        raw_author = str(aweme_data.get("author_sec_uid") or aweme_data.get("author") or "unknown")
        author_dir = _sanitize_filename(raw_author[:16] if len(raw_author) > 16 else raw_author, 20) or "unknown"
        desc = str(aweme_data.get("desc") or "")
        title = _sanitize_filename(desc, 48) or aweme_id
        date_str = _date_from_ts(aweme_data.get("create_time"))

        stem = f"{date_str}_{title}_{aweme_id}" if date_str else f"{title}_{aweme_id}"
        out_dir = Path(save_dir) / author_dir / stem
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{stem}.mp4"

        if out_path.exists():
            if _is_valid_video(out_path):
                logger.info("文件已存在且有效: %s", out_path)
                return out_path
            logger.warning("现有文件无效（占位或截断），重新下载: %s", out_path)
            try:
                out_path.unlink()
            except OSError:
                pass

        last_error = None
        for try_idx, url in enumerate(url_list):
            if try_idx > 0:
                logger.info("尝试备用 CDN [%d/%d]: %s", try_idx + 1, len(url_list), url[:80])
            else:
                logger.info("正在下载 %s -> %s", aweme_id, out_path.name)

            tmp = out_path.with_suffix(out_path.suffix + ".tmp")
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=60) as resp, tmp.open("wb") as fp:
                    copied = 0
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        fp.write(chunk)
                        copied += len(chunk)
                if copied == 0:
                    tmp.unlink(missing_ok=True)
                    logger.warning("CDN [%d/%d] 下载内容为空", try_idx + 1, len(url_list))
                    continue
                tmp.rename(out_path)
                if _is_valid_video(out_path):
                    meta_path = out_dir / f"{stem}_data.json"
                    meta_path.write_text(
                        json.dumps(aweme_data, ensure_ascii=False, default=str),
                        encoding="utf-8",
                    )
                    return out_path
                logger.warning("CDN [%d/%d] 下载文件无效（占位或截断）", try_idx + 1, len(url_list))
                try:
                    out_path.unlink(missing_ok=True)
                except OSError:
                    pass
            except Exception as exc:
                last_error = exc
                tmp.unlink(missing_ok=True)
                logger.warning("CDN [%d/%d] 下载失败: %s", try_idx + 1, len(url_list), exc)
                continue

        if last_error:
            raise last_error
        return None

    def _pick_download_url(self, aweme_data: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
        """From the aweme dict, collect ALL CDN URLs + required headers.

        Returns (url_list, headers) -- caller should try urls in order until one succeeds.
        """
        video = aweme_data.get("video") or {}
        url_list: list[str] = []
        seen: set[str] = set()

        for br in video.get("bit_rate") or []:
            addr = br.get("play_addr") or {}
            for u in addr.get("url_list") or []:
                if _is_direct_mp4(u) and u not in seen:
                    url_list.append(u)
                    seen.add(u)

        addr = video.get("play_addr") or {}
        for u in addr.get("url_list") or []:
            if _is_direct_mp4(u) and u not in seen:
                url_list.append(u)
                seen.add(u)

        for key in ("play_addr_h264", "play_addr_265"):
            addr = video.get(key) or {}
            for u in (addr.get("url_list") or []):
                if _is_direct_mp4(u) and u not in seen:
                    url_list.append(u)
                    seen.add(u)

        if not url_list:
            addr = video.get("play_addr") or {}
            url_list = [u for u in (addr.get("url_list") or []) if u.startswith("http") and u not in seen]

        cookie_parts = []
        for name, value in self.cookies.items():
            if value and name in ("sessionid", "sid_guard", "ttwid", "odin_tt", "msToken"):
                cookie_parts.append(f"{name}={value}")
        cookie_header = "; ".join(cookie_parts)

        headers = {
            "User-Agent": self.user_agent,
            "Referer": "https://www.douyin.com/",
            "Origin": "https://www.douyin.com",
        }
        if cookie_header:
            headers["Cookie"] = cookie_header

        return url_list, headers


# -- standalone helpers -------------------------------------------------------

def _is_direct_mp4(url: str) -> bool:
    if not url or not url.startswith("http"):
        return False
    if any(sk in url for sk in _SKIP_HOSTS):
        return False
    return any(h in url for h in _DOWNLOAD_HOSTS)


def _is_downloadable_media_url(url: str) -> bool:
    if not url or not url.startswith("http"):
        return False
    if _is_placeholder_src(url):
        return False
    return _is_direct_mp4(url) or ".mp4" in urlparse(url).path.lower()


def _first_downloadable_media_url(urls: list[str]) -> str:
    for url in urls:
        if _is_downloadable_media_url(url):
            return url
    return ""


def _is_valid_video(path: Path) -> bool:
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size < 300_000:
        return False
    try:
        import av
    except Exception:
        return True
    try:
        with av.open(str(path)) as container:
            return bool(container.streams.audio) and bool(container.streams.video)
    except Exception:
        return False


def _sanitize_filename(name: str, max_length: int = 48) -> str:
    if not name:
        return ""
    name = re.sub(r'[\\/:*?"<>|\r\n\t「」『』【】（）]', "_", name)
    name = re.sub(r"_+", "_", name).strip("_- ")
    return name[:max_length]


def _date_from_ts(ts: Any) -> str:
    if not ts:
        return ""
    try:
        return time.strftime("%Y-%m-%d", time.localtime(int(ts)))
    except (OSError, ValueError, TypeError):
        return ""
