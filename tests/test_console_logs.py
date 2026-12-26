"""Offline browser regression for the log tab. Requires Playwright and Chrome."""
import unittest
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def open_console(page):
    html = (Path(__file__).resolve().parents[1] / "psyche_console.html").read_text(encoding="utf-8")
    page.route("**/*", lambda route: route.abort())
    # Run the real tab with a manual poll clock and no other application startup.
    startup = "window.addEventListener('DOMContentLoaded',"
    assert html.count(startup) == 1
    html = html.replace(startup, "void (")
    page.set_content(html)
    page.evaluate("""() => {
        window.confirm = () => true;
        window.setInterval = callback => window.poll = callback;
        window.fetch = async url => ({
            ok: true, json: async () => url === '/api/logs/clear' ? {status: clearStatus} : {logs: batch}
        });
        window.receive = async (start, count) => {
            window.batch = Array.from({length: count}, (_, i) => ({
                id: 'id' + (start + i), timestamp: start + i, title: '事件 ' + (start + i), summary: '本地测试',
                category: (start + i) % 2 ? 'task' : 'action', details: {index: start + i}
            }));
            await poll();
        };
        startLiveLogsPolling();
        switchTab('tab-logs');
    }""")


@unittest.skipUnless(sync_playwright, "Playwright is optional")
class TestConsoleLogs(unittest.TestCase):
    def test_snapshot_export_only_includes_visible_rows(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 360, "height": 760})
            open_console(page)
            page.evaluate("""() => {
                window.confirm = message => { window.warning = message; return false; };
                URL.createObjectURL = blob => { window.payload = blob; return 'blob:mock'; };
                HTMLAnchorElement.prototype.click = function () { window.exportName = this.download; };
            }""")
            export = page.locator("#logsExportView")
            self.assertTrue(export.is_hidden())
            page.evaluate("receive(1, 3)")
            page.click("#logsPause")
            page.evaluate("receive(4, 3)")
            page.fill("#logSearchInput", "事件 2")
            export.click()
            ids = "() => payload.text().then(s => JSON.parse(s).map(x => x.id))"
            self.assertEqual(page.evaluate(ids), ["id2"])
            self.assertIn("snapshot", page.evaluate("exportName"))
            page.get_by_role("button", name="导出实时日志").click()
            self.assertEqual(page.evaluate(ids), [f"id{i}" for i in range(1, 7)])
            self.assertNotIn("snapshot", page.evaluate("exportName"))
            page.fill("#logSearchInput", "未匹配")
            self.assertTrue(export.is_disabled())
            page.click("#logsClear")
            self.assertIn("暂停后新增", page.evaluate("warning"))
            self.assertEqual(page.inner_text("#logsCounter"), "6")
            page.click("#logsPause")
            self.assertTrue(export.is_hidden())
            browser.close()

    def test_overlapping_polls_and_eviction(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page()
            open_console(page)
            page.click("#logsPause")
            page.evaluate("""async () => {
                const mock = fetch;
                window.fetch = () => new Promise(resolve => window.release = resolve);
                const pending = poll();
                window.fetch = mock;
                await receive(2, 100);
                const older = [{...batch[0], id: 'id1', timestamp: 1}, ...batch.slice(0, 99)];
                release({ok: true, json: async () => ({logs: older})});
                await pending;
            }""")
            self.assertEqual(page.evaluate("liveLogs.map(l => l.id)"), [f"id{i}" for i in range(1, 102)])
            self.assertEqual(page.evaluate("[unreadLogs, lastLogTimestamp]"), [101, 101])
            page.evaluate("""async () => {
                const tied = {...batch.at(-1), id: 'another'};
                batch = [batch.at(-1), tied, tied];
                await poll();
                await poll();
            }""")
            self.assertEqual(page.evaluate("liveLogs.slice(-2).map(l => l.id)"), ["id101", "another"])
            self.assertEqual(page.evaluate("unreadLogs"), 102)
            page.evaluate("""async () => {
                for (let i = 102; i < 1002; i += 100) await receive(i, 100);
                await receive(1, 100);
            }""")
            self.assertEqual(page.evaluate("liveLogs.map(l => l.id)"), [f"id{i}" for i in range(202, 1002)])
            self.assertEqual(page.evaluate("[unreadLogs, lastLogTimestamp]"), [1002, 1001])
            page.evaluate("""async () => {
                batch = [{...liveLogs[0], id: 'at-cutoff'}];
                await poll();
                await receive(202, 1);
            }""")
            self.assertEqual(page.evaluate("liveLogs[0].id"), "at-cutoff")
            self.assertEqual(page.evaluate("unreadLogs"), 1003)
            browser.close()

    def test_pause_filter_resume_and_clear(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 375, "height": 760})
            open_console(page)
            page.uncheck("#autoScrollLogsCheck")
            page.evaluate("receive(1, 40)")
            page.locator(".log-card summary").nth(5).press("Enter")
            page.eval_on_selector("#logsStream", "e => e.scrollTop = 230")
            page.press("#logsPause", "Space")
            page.evaluate("async () => { await receive(41, 2); await poll(); await receive(43, 1); }")
            self.assertEqual(page.inner_text("#logsStatus"), "已暂停 · 新增 3 条")
            self.assertEqual(page.eval_on_selector("#logsStream", "e => e.scrollTop"), 230)
            self.assertEqual(page.locator(".log-card[open] .log-title").inner_text(), "事件 6")

            page.click("#logsPause")
            self.assertEqual(page.locator(".log-card").count(), 43)
            self.assertEqual(page.eval_on_selector("#logsStream", "e => e.scrollTop"), 230)
            self.assertEqual(page.locator(".log-card[open]").count(), 1)
            page.click("#logsPause")
            page.evaluate("async () => { for (let i = 44; i < 944; i += 100) await receive(i, 100); }")
            page.locator("#logsCategoryFilters button", has_text="动作").click()
            page.fill("#logSearchInput", "事件 6")
            self.assertEqual(page.locator(".log-card[open]").count(), 1)
            self.assertEqual(page.inner_text("#logsStatus"), "已暂停 · 新增 900 条")
            self.assertEqual(page.inner_text("#logsCounter"), "800")
            page.click("#logsPause")
            self.assertEqual(page.locator(".log-card").count(), 50)
            self.assertEqual(page.locator(".log-title").first.inner_text(), "事件 600")

            page.click("#logsPause")
            page.evaluate("receive(944, 1)")
            page.evaluate("window.clearStatus = 'failed'")
            page.click("#logsClear")
            self.assertEqual(page.inner_text("#logsStatus"), "已暂停 · 新增 1 条")
            self.assertEqual(page.locator(".log-card").count(), 50)
            page.evaluate("""async () => {
                clearStatus = 'success';
                const mock = fetch;
                window.fetch = () => new Promise(resolve => window.release = resolve);
                const pending = poll();
                window.fetch = mock;
                await clearLiveLogs();
                release(await mock('/api/logs'));
                await pending;
            }""")
            self.assertEqual(page.inner_text("#logsStatus"), "已暂停 · 新增 0 条")
            self.assertEqual(page.inner_text("#logsCounter"), "0")
            page.click("#logsPause")
            self.assertEqual(page.locator(".log-card").count(), 0)
            page.evaluate("receive(6, 1)")
            self.assertEqual(page.locator(".log-title").inner_text(), "事件 6")
            browser.close()


if __name__ == "__main__":
    unittest.main()
