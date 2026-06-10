"""
Browser 模块 — 基于 Playwright，让 Agent 自主上网找机会
测试期在 16GB Mac 上跑，GB10 到货后同样适用
"""

import os
import asyncio
from typing import Optional
from dataclasses import dataclass, field

# Playwright 懒加载（只在首次调用时安装）
_playwright_available = False


@dataclass
class PageContent:
    """提取后的页面结构化内容"""
    url: str
    title: str
    text: str
    links: list[str] = field(default_factory=list)
    error: Optional[str] = None


class BrowserManager:
    """
    浏览器管理器。
    测试期用 headed=False（无头模式省内存），调试时可开启 headed=True。
    """

    def __init__(self, headless: bool = True):
        self.headless = headless
        self._playwright = None
        self._browser = None

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *args):
        await self.stop()

    async def start(self):
        """启动浏览器"""
        try:
            from playwright.async_api import async_playwright
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=self.headless,
                channel="chrome",   # 用系统 Chrome，不用下载 Chromium
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                ],
            )
            print(f"[Browser] 已启动 (headless={self.headless})")
        except ImportError:
            print("[Browser] ⚠️  Playwright 未安装，回退到 HTTP 模式")
            print("[Browser] ⚠️  安装: pip install playwright && playwright install chromium")
            self._playwright = None
            self._browser = None
        except Exception as e:
            print(f"[Browser] ⚠️  启动失败: {e}，回退到 HTTP 模式")
            self._playwright = None
            self._browser = None

    async def stop(self):
        """关闭浏览器"""
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()
        print("[Browser] 已关闭")

    async def goto(self, url: str, timeout: int = 60000) -> PageContent:
        """
        访问页面并提取内容。
        浏览器不可用时回退到简单 HTTP GET。
        """
        if self._browser is None:
            return await self._http_fetch(url, timeout)

        try:
            page = await self._browser.new_page()
            await page.goto(url, timeout=timeout, wait_until="domcontentloaded")
            # 等一会儿让动态内容加载
            await asyncio.sleep(2)

            title = await page.title()
            text = await page.evaluate("document.body?.innerText || ''")
            links = await page.evaluate("""
                Array.from(document.querySelectorAll('a[href]'))
                    .map(a => a.href)
                    .filter(h => h.startsWith('http'))
                    .slice(0, 100)
            """)

            await page.close()
            return PageContent(url=url, title=title, text=text[:50000], links=links)
        except Exception as e:
            return PageContent(url=url, title="", text="", error=str(e))

    async def interact(self, url: str, steps: list[dict], timeout: int = 60000) -> dict:
        """
        打开页面并执行一系列交互动作（填表单、点击、等待）。
        用于平台注册、搜索、提交等需要多步操作的场景。

        steps 格式:
        [
          {"type": "fill", "selector": "#email", "value": "user@example.com"},
          {"type": "fill", "selector": "#username", "value": "myname"},
          {"type": "fill", "selector": "#password", "value": "mypassword"},
          {"type": "click", "selector": "#register-btn"},
          {"type": "wait", "ms": 3000},
          {"type": "read"},
          {"type": "screenshot"},   # 截图用于 debug
        ]
        返回: {"url": "...", "title": "...", "text": "...", "screenshot": "base64...", "error": "..."}
        """
        if self._browser is None:
            return {"error": "browser not available for interaction"}

        page = None
        try:
            page = await self._browser.new_page()
            await page.goto(url, timeout=timeout, wait_until="domcontentloaded")
            await asyncio.sleep(1)

            result = {"url": url, "title": "", "text": "", "steps_done": 0}

            for i, step in enumerate(steps):
                step_type = step.get("type", "")
                try:
                    if step_type == "fill":
                        selector = step.get("selector", "")
                        value = step.get("value", "")
                        if selector and value:
                            await page.fill(selector, value)
                            await asyncio.sleep(0.3)
                        result["steps_done"] += 1

                    elif step_type == "click":
                        selector = step.get("selector", "")
                        if selector:
                            await page.click(selector)
                            await asyncio.sleep(1)
                        result["steps_done"] += 1

                    elif step_type == "wait":
                        ms = int(step.get("ms", 2000))
                        await asyncio.sleep(ms / 1000)
                        result["steps_done"] += 1

                    elif step_type == "read":
                        result["url"] = page.url
                        result["title"] = await page.title()
                        result["text"] = await page.evaluate("document.body?.innerText || ''")
                        result["text"] = result["text"][:30000]

                    elif step_type == "screenshot":
                        screenshot_bytes = await page.screenshot(type="png", full_page=False)
                        import base64
                        result["screenshot"] = base64.b64encode(screenshot_bytes).decode()
                        result["steps_done"] += 1

                except Exception as step_err:
                    result[f"step_{i}_error"] = str(step_err)
                    continue

            # 确保最后有 read
            if "text" not in result or not result["text"]:
                result["url"] = page.url
                result["title"] = await page.title()
                result["text"] = await page.evaluate("document.body?.innerText || ''")
                result["text"] = result["text"][:30000]

            await page.close()
            return result

        except Exception as e:
            if page:
                try:
                    await page.close()
                except Exception:
                    pass
            return {"url": url, "title": "", "text": "", "error": str(e)}

    async def search_google(self, query: str, num_results: int = 5) -> list[PageContent]:
        """
        用 Google 搜索，返回结果页面列表。
        浏览器不可用时用 HTTP 回退。
        """
        if self._browser is None:
            print(f"[Browser] ⚠️  浏览器不可用，用 HTTP 搜索: {query}")
            return await self._http_search(query, num_results)

        results = []
        search_url = f"https://www.google.com/search?q={query.replace(' ', '+')}&num={num_results}"
        try:
            page = await self._browser.new_page()
            await page.goto(search_url, timeout=30000, wait_until="domcontentloaded")
            await asyncio.sleep(2)

            # 提取搜索结果链接
            links = await page.evaluate(
                """(n) => Array.from(document.querySelectorAll('a[jsname]'))
                    .map(a => a.href)
                    .filter(h => h && h.startsWith('http') && !h.includes('google.com'))
                    .slice(0, n)""",
                num_results,
            )

            # 顺便读取简介
            snippets = await page.evaluate(
                """(n) => Array.from(document.querySelectorAll('div[data-sncf]'))
                    .map(d => d.innerText)
                    .slice(0, n)""",
                num_results,
            )

            await page.close()

            for i, link in enumerate(links[:num_results]):
                # 读取搜索结果摘要
                snippet = snippets[i] if i < len(snippets) else ""
                results.append(PageContent(
                    url=link,
                    title=snippet[:100] if snippet else link,
                    text=snippet[:2000],
                    links=[link],
                ))

        except Exception as e:
            print(f"[Browser] 搜索出错: {e}")

        return results

    async def _http_search(self, query: str, num_results: int) -> list[PageContent]:
        """HTTP 回退搜索——用 urllib 请求 Google 并解析结果。"""
        import urllib.request

        search_url = f"https://www.google.com/search?q={query.replace(' ', '+')}&num={num_results}"
        req = urllib.request.Request(search_url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        })

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            print(f"[Browser] HTTP 搜索失败: {e}")
            return []

        results = []
        import re
        # 简单提取 <a> 链接 + 附近文本
        for match in re.finditer(r'<a[^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>', html):
            url = match.group(1)
            if "google.com" in url:
                continue
            title = re.sub(r'<[^>]+>', '', match.group(2)).strip()
            if title and len(title) > 5:
                results.append(PageContent(
                    url=url,
                    title=title[:200],
                    text=title[:2000],
                    links=[url],
                ))
                if len(results) >= num_results:
                    break

        if not results:
            print("[Browser] HTTP 搜索未找到结果")
        else:
            print(f"[Browser] HTTP 搜索找到 {len(results)} 个结果")
        return results

    async def _http_fetch(self, url: str, timeout: int) -> PageContent:
        """浏览器不可用时的 HTTP 回退"""
        try:
            import urllib.request
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            })
            with urllib.request.urlopen(req, timeout=timeout // 1000) as resp:
                html = resp.read().decode("utf-8", errors="replace")
            # 简单提取文本（去掉 HTML 标签）
            import re
            text = re.sub(r"<[^>]+>", " ", html)
            text = re.sub(r"\s+", " ", text)[:20000]
            return PageContent(url=url, title=url, text=text)
        except Exception as e:
            return PageContent(url=url, title="", text="", error=str(e))
