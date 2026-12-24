"""
browser.py - Playwright & Edge Persistent Context Browser Backend
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Coroutine, Dict, List, Optional, Tuple, Union

from computer_runtime.contracts import ActionEffect, ActionStatus, ToolDefinition
from computer_runtime.store import ActionStore

logger = logging.getLogger(__name__)


class BrowserBackend:
    def __init__(self, data_dir: Union[str, Path], store: ActionStore, workspace: Union[str, Path], headless: bool = True):
        self.data_dir = Path(data_dir).resolve()
        self.store = store
        self.workspace = Path(workspace).resolve()
        self.user_data_dir = self.data_dir / "edge-profile"
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.headless = headless

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()
        self._playwright = None
        self._context = None
        self._pages: Dict[str, Any] = {}
        self._page_locks: Dict[str, asyncio.Lock] = {}
        self._tab_counter = 0
        self._snapshots: Dict[str, Dict[str, Any]] = {}  # snapshot_id -> {element_ref -> selector_info}
        self._tab_current_snapshot: Dict[str, str] = {}
        self._pending_dialog_action: Dict[str, Dict[str, Any]] = {}
        self._init_error: Optional[str] = None
        self._is_running = False

    def start(self) -> None:
        """Start the async event loop and initialize Playwright context."""
        if self._is_running:
            return

        def _run_loop():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(self._async_init())
            self._loop.run_forever()

        self._thread = threading.Thread(target=_run_loop, daemon=True, name="BrowserLoop")
        self._thread.start()
        self._ready_event.wait(timeout=15.0)

    async def _async_init(self) -> None:
        try:
            from playwright.async_api import async_playwright
            self._playwright = await async_playwright().start()
            
            # Launch persistent context with Edge
            self._context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.user_data_dir),
                channel="msedge",
                headless=self.headless,
                accept_downloads=True,
                viewport={"width": 1280, "height": 800},
                args=[
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking"
                ]
            )

            # Map existing initial page if any
            if self._context.pages:
                page = self._context.pages[0]
                self._tab_counter += 1
                tab_id = f"tab_{self._tab_counter}"
                self._pages[tab_id] = page
                self._page_locks[tab_id] = asyncio.Lock()
                self._setup_page_dialog_handler(tab_id, page)

            self._is_running = True
            logger.info("Browser persistent context started successfully.")
        except Exception as e:
            self._init_error = str(e)
            logger.error("Failed to start Playwright browser context: %s", e)
        finally:
            self._ready_event.set()

    def _setup_page_dialog_handler(self, tab_id: str, page: Any) -> None:
        def _on_dialog(dialog):
            cfg = self._pending_dialog_action.pop(tab_id, None)
            decision = (cfg or {}).get("decision", "dismiss")
            prompt_text = (cfg or {}).get("prompt_text")
            asyncio.create_task(
                dialog.accept(prompt_text) if decision == "accept" else dialog.dismiss()
            )

        page.on("dialog", _on_dialog)

    def _run_async(self, coro: Coroutine) -> Any:
        """Run an async coroutine on the browser event loop thread."""
        if not self._is_running or not self._loop:
            raise RuntimeError(f"Browser backend not initialized: {self._init_error or 'not started'}")
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=60.0)

    def stop(self) -> None:
        """Gracefully close browser and event loop."""
        if not self._is_running or not self._loop:
            return

        async def _async_stop():
            try:
                if self._context:
                    await self._context.close()
                if self._playwright:
                    await self._playwright.stop()
            except Exception:
                pass

        try:
            future = asyncio.run_coroutine_threadsafe(_async_stop(), self._loop)
            future.result(timeout=5.0)
        except Exception:
            pass
        self._is_running = False

    def is_ready(self) -> Tuple[bool, Optional[str]]:
        if self._init_error:
            return False, self._init_error
        return self._is_running, None

    def get_tool_definitions(self) -> List[ToolDefinition]:
        ready, err = self.is_ready()
        return [
            ToolDefinition(
                name="browser.open",
                description="新建浏览器标签页并访问指定 URL",
                parameters={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "default": "about:blank", "description": "起始访问 URL"}
                    }
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.tabs",
                description="枚举当前所有打开的标签页及其状态",
                parameters={"type": "object"},
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.close",
                description="关闭指定标签页",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"}
                    },
                    "required": ["tab_id"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.navigate",
                description="在指定标签页导航至新 URL",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "url": {"type": "string", "description": "目标 URL"}
                    },
                    "required": ["tab_id", "url"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.back",
                description="标签页历史后退",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"}
                    },
                    "required": ["tab_id"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.reload",
                description="重新加载标签页",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"}
                    },
                    "required": ["tab_id"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.snapshot",
                description="提取标签页的真实 DOM 可交互控件树与可读文本，生成 element_ref 绑定",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"}
                    },
                    "required": ["tab_id"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.screenshot",
                description="对指定标签页截屏并保存为图片工件",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "full_page": {"type": "boolean", "default": False, "description": "是否截取整页滚动全屏"}
                    },
                    "required": ["tab_id"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.click",
                description="通过 element_ref 或选择器点击网页元素",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "element_ref": {"type": "string", "description": "快照中的元素引用 ID，如 e1, e2"},
                        "snapshot_id": {"type": "string", "description": "快照 ID"}
                    },
                    "required": ["tab_id", "element_ref"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.fill",
                description="向输入框或表单控件填充文本",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "element_ref": {"type": "string", "description": "元素引用 ID"},
                        "value": {"type": "string", "description": "填充内容"},
                        "snapshot_id": {"type": "string", "description": "快照 ID"}
                    },
                    "required": ["tab_id", "element_ref", "value"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.select",
                description="下拉列表选择",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "element_ref": {"type": "string", "description": "元素引用 ID"},
                        "value": {"type": "string", "description": "选项值或显示标签"}
                    },
                    "required": ["tab_id", "element_ref", "value"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.press",
                description="在指定标签页触发键盘按键，如 Enter, Tab, Escape",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "key": {"type": "string", "description": "按键名称"}
                    },
                    "required": ["tab_id", "key"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.scroll",
                description="滚动网页视口",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "direction": {"type": "string", "enum": ["down", "up", "top", "bottom"], "default": "down"},
                        "amount": {"type": "integer", "default": 500, "description": "滚动像素高度"}
                    },
                    "required": ["tab_id"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.wait",
                description="等待网页满足特定条件（URL、文字或元素）",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "condition": {"type": "string", "enum": ["url", "text", "selector"], "default": "text"},
                        "value": {"type": "string", "description": "期望出现的 URL 片段、文本或选择器"},
                        "timeout_s": {"type": "number", "default": 10.0}
                    },
                    "required": ["tab_id", "value"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.upload",
                description="向文件上传控件提供工作区文件",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "element_ref": {"type": "string", "description": "文件输入控件 element_ref"},
                        "file_path": {"type": "string", "description": "工作区相对文件路径"}
                    },
                    "required": ["tab_id", "element_ref", "file_path"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.download",
                description="点击下载元素并自动保存到工作区，返回文件大小和 SHA-256 哈希",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "element_ref": {"type": "string", "description": "触发下载的元素引用"},
                        "save_name": {"type": "string", "description": "保存到工作区的文件名（可选）"}
                    },
                    "required": ["tab_id", "element_ref"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            ),
            ToolDefinition(
                name="browser.dialog",
                description="预设下一次网页弹窗对话框（alert/confirm/prompt）的处理策略",
                parameters={
                    "type": "object",
                    "properties": {
                        "tab_id": {"type": "string", "description": "标签页 ID"},
                        "decision": {"type": "string", "enum": ["accept", "dismiss"], "default": "accept"},
                        "prompt_text": {"type": "string", "description": "当 prompt 弹窗时填入的文本（可选）"}
                    },
                    "required": ["tab_id"]
                },
                returns={"type": "object"},
                category="browser",
                available=ready,
                reason=err
            )
        ]

    # -------------------------------------------------------------------------
    # Actions
    # -------------------------------------------------------------------------
    def open_tab(self, url: str = "about:blank") -> Dict[str, Any]:
        async def _open():
            page = await self._context.new_page()
            self._tab_counter += 1
            tab_id = f"tab_{self._tab_counter}"
            self._pages[tab_id] = page
            self._page_locks[tab_id] = asyncio.Lock()
            self._setup_page_dialog_handler(tab_id, page)

            if url and url != "about:blank":
                await page.goto(url, wait_until="load", timeout=30000)

            title = await page.title()
            current_url = page.url
            return {
                "tab_id": tab_id,
                "url": current_url,
                "title": title
            }

        return self._run_async(_open())

    def list_tabs(self) -> Dict[str, Any]:
        async def _tabs():
            res = []
            # Clean up closed pages
            closed_tabs = []
            for tid, page in self._pages.items():
                if page.is_closed():
                    closed_tabs.append(tid)
                else:
                    res.append({
                        "tab_id": tid,
                        "url": page.url,
                        "title": await page.title()
                    })
            for tid in closed_tabs:
                self._pages.pop(tid, None)
                self._page_locks.pop(tid, None)
            return {"tabs": res, "count": len(res)}

        return self._run_async(_tabs())

    def close_tab(self, tab_id: str) -> Dict[str, Any]:
        async def _close():
            page = self._pages.get(tab_id)
            if not page or page.is_closed():
                return {"tab_id": tab_id, "closed": True}
            await page.close()
            self._pages.pop(tab_id, None)
            self._page_locks.pop(tab_id, None)
            return {"tab_id": tab_id, "closed": True}

        return self._run_async(_close())

    def navigate(self, tab_id: str, url: str) -> Dict[str, Any]:
        async def _nav():
            page = self._get_page(tab_id)
            async with self._page_locks[tab_id]:
                await page.goto(url, wait_until="load", timeout=30000)
                # Invalidate old snapshot on navigation
                self._tab_current_snapshot.pop(tab_id, None)
                return {
                    "tab_id": tab_id,
                    "url": page.url,
                    "title": await page.title()
                }

        return self._run_async(_nav())

    def back(self, tab_id: str) -> Dict[str, Any]:
        async def _b():
            page = self._get_page(tab_id)
            async with self._page_locks[tab_id]:
                await page.go_back(wait_until="load")
                self._tab_current_snapshot.pop(tab_id, None)
                return {
                    "tab_id": tab_id,
                    "url": page.url,
                    "title": await page.title()
                }

        return self._run_async(_b())

    def reload(self, tab_id: str) -> Dict[str, Any]:
        async def _r():
            page = self._get_page(tab_id)
            async with self._page_locks[tab_id]:
                await page.reload(wait_until="load")
                self._tab_current_snapshot.pop(tab_id, None)
                return {
                    "tab_id": tab_id,
                    "url": page.url,
                    "title": await page.title()
                }

        return self._run_async(_r())

    def snapshot(self, tab_id: str) -> Dict[str, Any]:
        async def _snap():
            page = self._get_page(tab_id)
            async with self._page_locks[tab_id]:
                # DOM interactive element extraction script with startCount
                js_code = """
                (startCount) => {
                    const elements = [];
                    const selectors = 'a, button, input, select, textarea, [role="button"], [role="link"], [role="checkbox"], [tabindex]:not([tabindex="-1"])';
                    const nodes = Array.from(document.querySelectorAll(selectors));
                    let count = startCount;
                    for (const node of nodes) {
                        const rect = node.getBoundingClientRect();
                        const isVisible = rect.width > 0 && rect.height > 0 && window.getComputedStyle(node).visibility !== 'hidden';
                        if (!isVisible) continue;
                        count++;
                        const ref = 'e' + count;
                        node.setAttribute('data-psyche-ref', ref);
                        elements.push({
                            ref: ref,
                            tag: node.tagName.toLowerCase(),
                            type: node.type || null,
                            role: node.getAttribute('role') || null,
                            name: node.name || null,
                            id: node.id || null,
                            text: (node.innerText || node.value || node.placeholder || node.getAttribute('aria-label') || '').slice(0, 100).trim(),
                            disabled: node.disabled || false,
                            bounds: {x: Math.round(rect.x), y: Math.round(rect.y), width: Math.round(rect.width), height: Math.round(rect.height)}
                        });
                        if (count - startCount >= 150) break;
                    }
                    const bodyText = (document.body ? document.body.innerText : '').slice(0, 4000);
                    return { elements, bodyText, title: document.title, url: window.location.href, endCount: count };
                }
                """

                total_elements = []
                body_texts = []
                current_count = 0

                # Iterate through all frames (main frame + child iframes)
                for f_idx, frame in enumerate(page.frames):
                    try:
                        raw = await frame.evaluate(js_code, current_count)
                        f_elems = raw.get("elements", [])
                        for el in f_elems:
                            el["frame_index"] = f_idx
                            el["frame_url"] = raw.get("url", frame.url)
                            el["frame_name"] = frame.name or f"frame_{f_idx}"
                            total_elements.append(el)
                        current_count = raw.get("endCount", current_count + len(f_elems))
                        if raw.get("bodyText"):
                            body_texts.append(raw["bodyText"])
                    except Exception as e:
                        logger.debug("Frame %d evaluation error: %s", f_idx, e)

                snapshot_id = f"snap_{tab_id}_{int(time.time()*1000)}"
                ref_map = {item["ref"]: item for item in total_elements}
                self._snapshots[snapshot_id] = ref_map
                self._tab_current_snapshot[tab_id] = snapshot_id

                return {
                    "tab_id": tab_id,
                    "snapshot_id": snapshot_id,
                    "url": page.url,
                    "title": await page.title(),
                    "element_count": len(total_elements),
                    "elements": total_elements,
                    "text_summary": "\n---\n".join(body_texts)[:1500]
                }

        return self._run_async(_snap())

    def screenshot(self, tab_id: str, full_page: bool = False, action_id: Optional[str] = None) -> Dict[str, Any]:
        async def _shot():
            page = self._get_page(tab_id)
            async with self._page_locks[tab_id]:
                img_bytes = await page.screenshot(full_page=full_page, type="png")
                art_id = f"art_shot_{tab_id}_{int(time.time()*1000)}"
                art_info = self.store.save_artifact(
                    art_id,
                    img_bytes,
                    f"screenshot_{tab_id}.png",
                    mime_type="image/png",
                    action_id=action_id
                )
                return {
                    "tab_id": tab_id,
                    "artifact_id": art_id,
                    "byte_size": len(img_bytes),
                    "url": page.url,
                    "title": await page.title()
                }

        return self._run_async(_shot())

    def _get_target_locator(self, page: Any, ref_info: Dict[str, Any], element_ref: str) -> Any:
        sel = f"[data-psyche-ref='{element_ref}']"
        f_idx = ref_info.get("frame_index")
        if f_idx is not None and f_idx < len(page.frames):
            return page.frames[f_idx].locator(sel).first
        frame_url = ref_info.get("frame_url")
        if frame_url:
            for f in page.frames:
                if f.url == frame_url:
                    return f.locator(sel).first
        return page.locator(sel).first

    def click(self, tab_id: str, element_ref: str, snapshot_id: Optional[str] = None) -> Dict[str, Any]:
        async def _clk():
            page = self._get_page(tab_id)
            ref_info = self._verify_ref(tab_id, element_ref, snapshot_id)
            async with self._page_locks[tab_id]:
                elem = self._get_target_locator(page, ref_info, element_ref)
                await elem.scroll_into_view_if_needed(timeout=5000)
                await elem.click(timeout=5000)
                await page.wait_for_load_state("domcontentloaded", timeout=5000)
                return {
                    "tab_id": tab_id,
                    "element_ref": element_ref,
                    "action": "clicked",
                    "current_url": page.url
                }

        return self._run_async(_clk())

    def fill(self, tab_id: str, element_ref: str, value: str, snapshot_id: Optional[str] = None) -> Dict[str, Any]:
        async def _fl():
            page = self._get_page(tab_id)
            ref_info = self._verify_ref(tab_id, element_ref, snapshot_id)
            async with self._page_locks[tab_id]:
                elem = self._get_target_locator(page, ref_info, element_ref)
                await elem.scroll_into_view_if_needed(timeout=5000)
                await elem.fill(value, timeout=5000)
                return {
                    "tab_id": tab_id,
                    "element_ref": element_ref,
                    "action": "filled",
                    "value": value
                }

        return self._run_async(_fl())

    def select(self, tab_id: str, element_ref: str, value: str) -> Dict[str, Any]:
        async def _sel():
            page = self._get_page(tab_id)
            ref_info = self._verify_ref(tab_id, element_ref)
            async with self._page_locks[tab_id]:
                elem = self._get_target_locator(page, ref_info, element_ref)
                await elem.select_option(value=value, timeout=5000)
                return {"tab_id": tab_id, "element_ref": element_ref, "selected": value}

        return self._run_async(_sel())

    def press(self, tab_id: str, key: str) -> Dict[str, Any]:
        async def _pr():
            page = self._get_page(tab_id)
            async with self._page_locks[tab_id]:
                await page.keyboard.press(key)
                return {"tab_id": tab_id, "key": key}

        return self._run_async(_pr())

    def scroll(self, tab_id: str, direction: str = "down", amount: int = 500) -> Dict[str, Any]:
        async def _sc():
            page = self._get_page(tab_id)
            async with self._page_locks[tab_id]:
                if direction == "down":
                    await page.evaluate(f"window.scrollBy(0, {amount});")
                elif direction == "up":
                    await page.evaluate(f"window.scrollBy(0, -{amount});")
                elif direction == "top":
                    await page.evaluate("window.scrollTo(0, 0);")
                elif direction == "bottom":
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
                return {"tab_id": tab_id, "scrolled": direction, "amount": amount}

        return self._run_async(_sc())

    def wait(self, tab_id: str, condition: str, value: str, timeout_s: float = 10.0) -> Dict[str, Any]:
        async def _w():
            page = self._get_page(tab_id)
            timeout_ms = int(timeout_s * 1000)
            async with self._page_locks[tab_id]:
                if condition == "url":
                    await page.wait_for_url(f"**{value}**", timeout=timeout_ms)
                elif condition == "text":
                    await page.wait_for_selector(f"text={value}", timeout=timeout_ms)
                elif condition == "selector":
                    await page.wait_for_selector(value, timeout=timeout_ms)
                return {"tab_id": tab_id, "matched": True, "condition": condition, "value": value}

        return self._run_async(_w())

    def upload(self, tab_id: str, element_ref: str, file_path: str) -> Dict[str, Any]:
        async def _up():
            page = self._get_page(tab_id)
            ref_info = self._verify_ref(tab_id, element_ref)
            resolved = (self.workspace / file_path).resolve()
            if not resolved.is_file():
                raise FileNotFoundError(f"Upload source file not found: {file_path}")
            async with self._page_locks[tab_id]:
                elem = self._get_target_locator(page, ref_info, element_ref)
                await elem.set_input_files(str(resolved), timeout=5000)
                return {
                    "tab_id": tab_id,
                    "element_ref": element_ref,
                    "uploaded_file": str(resolved.relative_to(self.workspace)).replace("\\", "/")
                }

        return self._run_async(_up())

    def download(self, tab_id: str, element_ref: str, save_name: Optional[str] = None) -> Dict[str, Any]:
        async def _dl():
            page = self._get_page(tab_id)
            ref_info = self._verify_ref(tab_id, element_ref)
            async with self._page_locks[tab_id]:
                elem = self._get_target_locator(page, ref_info, element_ref)
                async with page.expect_download(timeout=20000) as download_info:
                    await elem.click()
                download = await download_info.value
                suggested = save_name or download.suggested_filename
                target_path = self.workspace / suggested
                await download.save_as(str(target_path))

                # Compute size and hash
                data = target_path.read_bytes()
                sha256 = hashlib.sha256(data).hexdigest()
                return {
                    "tab_id": tab_id,
                    "saved_path": str(target_path.relative_to(self.workspace)).replace("\\", "/"),
                    "byte_size": len(data),
                    "sha256": sha256
                }

        return self._run_async(_dl())

    def set_dialog_policy(self, tab_id: str, decision: str = "accept", prompt_text: Optional[str] = None) -> Dict[str, Any]:
        self._pending_dialog_action[tab_id] = {
            "decision": decision,
            "prompt_text": prompt_text
        }
        return {"tab_id": tab_id, "policy": decision, "prompt_text": prompt_text}

    def _get_page(self, tab_id: str) -> Any:
        page = self._pages.get(tab_id)
        if not page or page.is_closed():
            raise KeyError(f"Tab '{tab_id}' does not exist or has been closed")
        return page

    def _verify_ref(self, tab_id: str, element_ref: str, snapshot_id: Optional[str] = None) -> Dict[str, Any]:
        curr_snap = self._tab_current_snapshot.get(tab_id)
        if snapshot_id and curr_snap and snapshot_id != curr_snap:
            raise ValueError(f"Snapshot '{snapshot_id}' is stale. Page has changed or re-navigated; please refresh snapshot.")
        active_snap = snapshot_id or curr_snap
        if not active_snap or active_snap not in self._snapshots:
            return {}
        snap_refs = self._snapshots[active_snap]
        if element_ref not in snap_refs:
            raise ValueError(f"Element reference '{element_ref}' not found in active snapshot '{active_snap}'")
        return snap_refs[element_ref]
