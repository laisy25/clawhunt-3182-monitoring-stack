#!/usr/bin/env python3
"""用 Playwright 给验收 1/2 拍真实截图：

  01-grafana-login.png        未登录被 302 到登录页后的页面（页面里没有注册入口）
  02-host-overview.png        主机面板（含顶部 env / node 变量）
  03-postgres-overview.png    PostgreSQL 面板
  04-redis-overview.png       Redis 面板

同时把「有没有 No data 面板」「登录页有没有注册链接」写成 JSON，和工作流日志一起作为证据。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

DASHBOARDS = {
    "host-overview": "02-host-overview.png",
    "postgres-overview": "03-postgres-overview.png",
    "redis-overview": "04-redis-overview.png",
}
SIGNUP_MARKERS = ("sign up", "signup", "register", "注册", "create account")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="给监控面板拍验收截图")
    parser.add_argument("--grafana-url", default="http://127.0.0.1:3000")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", required=True)
    parser.add_argument("--out-dir", default="evidence/screenshots")
    parser.add_argument("--wait-ms", type=int, default=12000)
    args = parser.parse_args(argv)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"dashboards": [], "login": {}, "no_data_panels": []}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        anon = browser.new_context(viewport={"width": 1600, "height": 1000})
        page = anon.new_page()
        page.goto(args.grafana_url + "/", wait_until="networkidle")
        page.wait_for_timeout(1500)
        report["login"] = {
            "final_url": page.url,
            "contains_signup": any(m in page.content().lower() for m in SIGNUP_MARKERS),
            "title": page.title(),
        }
        page.screenshot(path=str(out / "01-grafana-login.png"), full_page=True)
        anon.close()

        ctx = browser.new_context(viewport={"width": 1600, "height": 1200})
        page = ctx.new_page()
        page.goto(args.grafana_url + "/login", wait_until="networkidle")
        page.fill('input[name="user"]', args.user)
        page.fill('input[name="password"]', args.password)
        page.click('button[type="submit"]')
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(2000)
        if "/login" in page.url:
            print("❌ 用管理员账号登录失败，仍是登录页", file=sys.stderr)
            browser.close()
            return 1

        for uid, filename in DASHBOARDS.items():
            url = f"{args.grafana_url}/d/{uid}?orgId=1&from=now-6h&to=now&refresh=30s&kiosk"
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(args.wait_ms)
            body = page.inner_text("body")
            no_data = body.count("No data")
            has_vars = "环境" in body and "节点" in body
            page.screenshot(path=str(out / filename), full_page=True)
            report["dashboards"].append({
                "uid": uid,
                "screenshot": filename,
                "no_data_count": no_data,
                "triple_variables_visible": has_vars,
                "final_url": page.url,
            })
            if no_data:
                report["no_data_panels"].append({"uid": uid, "count": no_data})
            print(f"✓ {uid} -> {filename}（No data 面板 {no_data} 个，变量可见 {has_vars}）")

        browser.close()

    (out.parent / "screenshots.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    ok = (
        not report["login"].get("contains_signup")
        and "/login" in report["login"].get("final_url", "")
        and not report["no_data_panels"]
        and len(report["dashboards"]) == len(DASHBOARDS)
    )
    print("截图结果：" + ("✅ 全部通过" if ok else "❌ 有异常，见 evidence/screenshots.json"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
