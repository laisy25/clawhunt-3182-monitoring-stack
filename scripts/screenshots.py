#!/usr/bin/env python3
"""用 Playwright 给验收 1/2 拍真实截图。

  01-grafana-login.png        未登录被 302 到登录页后的页面（页面里没有注册入口）
  02-host-overview.png        主机面板（含顶部 env / node 变量）
  03-postgres-overview.png    PostgreSQL 面板
  04-redis-overview.png       Redis 面板

登录走 Grafana 的 /login JSON 接口拿 grafana_session Cookie（比填表单稳，Grafana 改版也不会挂），
拿不到再退回表单登录。截图前会等前端真正渲染出来（看得到「环境 / 节点」变量或登录表单），
并把浏览器控制台错误、失败请求写进 evidence/logs/browser.log —— 只截到 Grafana 的
"failed to load its application files" 兜底页时，这里会直接判失败。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

DASHBOARDS = {
    "host-overview": "02-host-overview.png",
    "postgres-overview": "03-postgres-overview.png",
    "redis-overview": "04-redis-overview.png",
}
SIGNUP_MARKERS = ("sign up", "signup", "register", "注册", "创建账号", "create account")
FALLBACK_TEXT = "failed to load its application files"
USER_INPUTS = (
    'input[name="user"]',
    'input[name="email"]',
    'input[autocomplete="username"]',
    'input[type="text"]',
)


def api_login(base: str, user: str, password: str) -> list[dict] | None:
    """POST /login，返回可以直接塞给 context.add_cookies 的 cookie 列表。"""
    payload = json.dumps({"user": user, "password": password}).encode()
    req = urllib.request.Request(
        f"{base}/login",
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw_cookies = resp.headers.get_all("Set-Cookie") or []
    except urllib.error.HTTPError as exc:
        print(f"登录接口返回 HTTP {exc.code}：{exc.read()[:200]!r}", file=sys.stderr)
        return None
    cookies: list[dict] = []
    host = urllib.parse.urlsplit(base).hostname
    for raw in raw_cookies:
        pair = raw.split(";", 1)[0]
        if "=" not in pair:
            continue
        name, _, value = pair.partition("=")
        cookies.append({"name": name.strip(), "value": value.strip(), "domain": host, "path": "/"})
    if not cookies:
        print("登录接口没有下发 Cookie", file=sys.stderr)
        return None
    return cookies


def wait_until(page, predicate, timeout_ms: int, interval_ms: int = 800) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if predicate(page):
                return True
        except Exception:  # noqa: BLE001 - 页面切换瞬间取不到 body 是正常的
            pass
        page.wait_for_timeout(interval_ms)
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="给监控面板拍验收截图")
    parser.add_argument("--grafana-url", default="http://127.0.0.1:3000")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", required=True)
    parser.add_argument("--out-dir", default="evidence/screenshots")
    parser.add_argument("--wait-ms", type=int, default=15000)
    args = parser.parse_args(argv)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    logs = out.parent / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    report: dict = {"dashboards": [], "login": {}, "no_data_panels": [], "browser_errors": []}
    diag: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])

        # ---- 验收 2：未登录访问 ----
        anon = browser.new_context(viewport={"width": 1600, "height": 1000})
        page = anon.new_page()
        page.on("console", lambda msg: diag.append(f"[console:{msg.type}] {msg.text[:300]}")
                if msg.type in ("error", "warning") else None)
        page.on("requestfailed", lambda req: diag.append(
            f"[requestfailed] {req.url[:160]} {req.failure}"))
        page.on("response", lambda r: diag.append(f"[http {r.status}] {r.url[:160]}")
                if r.status >= 400 else None)
        page.on("pageerror", lambda exc: diag.append(f"[pageerror] {exc}"[:400]))
        page.goto(args.grafana_url + "/", wait_until="domcontentloaded")
        rendered = wait_until(
            page,
            lambda p: p.locator('button[type="submit"]').count() > 0
            or "welcome to grafana" in p.inner_text("body").lower(),
            timeout_ms=30000,
        )
        if not rendered:  # 前端偶发冷启动失败，硬刷新一次再等
            diag.append("[retry] 首次加载未渲染，reload 一次")
            page.reload(wait_until="domcontentloaded")
            rendered = wait_until(
                page,
                lambda p: p.locator('button[type="submit"]').count() > 0
                or "welcome to grafana" in p.inner_text("body").lower(),
                timeout_ms=30000,
            )
        try:
            diag.append(
                "[dom] scripts=%d js=%d reactRoot=%d"
                % (
                    page.evaluate("document.querySelectorAll('script[src]').length"),
                    page.evaluate("performance.getEntriesByType('resource').filter(r => r.name.endsWith('.js')).length"),
                    page.evaluate("document.getElementById('reactRoot')?.childElementCount ?? -1"),
                )
            )
        except Exception as exc:  # noqa: BLE001
            diag.append(f"[dom-error] {exc}")
        page.wait_for_timeout(1500)
        body_text = page.inner_text("body")
        lower = body_text.lower()
        visible_signup = any(marker in lower for marker in SIGNUP_MARKERS)
        signup_links = page.locator('a[href*="signup"], a[href*="register"]').count()
        fallback = FALLBACK_TEXT in lower
        report["login"] = {
            "final_url": page.url,
            "rendered": rendered,
            "fallback_page": fallback,
            "contains_signup_text": visible_signup,
            "signup_link_count": signup_links,
            "has_login_form": page.locator('button[type="submit"]').count() > 0,
            "title": page.title(),
        }
        if not rendered or fallback:
            (logs / "anon-page.html").write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(out / "01-grafana-login.png"), full_page=True)
        anon.close()
        print(f"登录页：url={page.url} 渲染={rendered} 兜底页={fallback} 注册文案={visible_signup}")

        # ---- 验收 1：登录后逐块面板截图 ----
        ctx = browser.new_context(viewport={"width": 1600, "height": 1200})
        cookies = api_login(args.grafana_url, args.user, args.password)
        if cookies:
            ctx.add_cookies(cookies)
            print(f"✓ 已通过 /login 接口拿到 {len(cookies)} 个 Cookie")
        page = ctx.new_page()
        page.on("console", lambda msg: diag.append(f"[console:{msg.type}] {msg.text[:300]}")
                if msg.type in ("error", "warning") else None)
        page.on("requestfailed", lambda req: diag.append(
            f"[requestfailed] {req.url[:160]} {req.failure}"))
        page.goto(args.grafana_url + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        if "/login" in page.url:
            print("Cookie 登录未生效，退回表单登录", file=sys.stderr)
            for selector in USER_INPUTS:
                if page.locator(selector).count():
                    page.fill(selector, args.user)
                    break
            page.fill('input[type="password"]', args.password)
            page.click('button[type="submit"]')
            page.wait_for_timeout(3000)
        if "/login" in page.url:
            (logs / "login-page.html").write_text(page.content(), encoding="utf-8")
            print(f"❌ 登录失败，仍是登录页：{page.url}", file=sys.stderr)
            browser.close()
            report["browser_errors"] = diag[-40:]
            (out.parent / "screenshots.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return 1

        for uid, filename in DASHBOARDS.items():
            url = f"{args.grafana_url}/d/{uid}?orgId=1&from=now-6h&to=now&refresh=30s&kiosk"
            page.goto(url, wait_until="domcontentloaded")
            rendered = wait_until(
                page,
                lambda p: "环境" in p.inner_text("body") and "节点" in p.inner_text("body"),
                timeout_ms=40000,
            )
            if not rendered:
                diag.append(f"[retry] {uid} 未渲染，reload 一次")
                page.reload(wait_until="domcontentloaded")
                rendered = wait_until(
                    page,
                    lambda p: "环境" in p.inner_text("body") and "节点" in p.inner_text("body"),
                    timeout_ms=40000,
                )
            page.wait_for_timeout(args.wait_ms)
            body = page.inner_text("body")
            no_data = body.count("No data")
            has_vars = "环境" in body and "节点" in body
            fallback = FALLBACK_TEXT in body.lower()
            page.screenshot(path=str(out / filename), full_page=True)
            report["dashboards"].append({
                "uid": uid,
                "screenshot": filename,
                "rendered": rendered,
                "fallback_page": fallback,
                "no_data_count": no_data,
                "env_node_variables_visible": has_vars,
                "final_url": page.url,
            })
            if no_data:
                report["no_data_panels"].append({"uid": uid, "count": no_data})
            print(f"✓ {uid} -> {filename}（渲染 {rendered}，兜底页 {fallback}，"
                  f"No data {no_data} 个，变量可见 {has_vars}）")

        browser.close()

    report["browser_errors"] = diag[-40:]
    (logs / "browser.log").write_text("\n".join(diag) + "\n", encoding="utf-8")
    (out.parent / "screenshots.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    ok = (
        report["login"].get("rendered")
        and not report["login"].get("fallback_page")
        and not report["login"].get("contains_signup_text")
        and report["login"].get("signup_link_count") == 0
        and "/login" in report["login"].get("final_url", "")
        and not report["no_data_panels"]
        and len(report["dashboards"]) == len(DASHBOARDS)
        and all(d.get("rendered") and not d.get("fallback_page") for d in report["dashboards"])
    )
    print("截图结果：" + ("✅ 全部通过" if ok else "❌ 有异常，见 evidence/screenshots.json"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
