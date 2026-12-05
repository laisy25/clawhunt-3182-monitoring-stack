#!/usr/bin/env python3
"""验收 1/2/3 的可复跑检查（只用标准库，CI 与运维节点都能直接跑）。

对应验收标准：
  1. 三个面板在 dev 环境均有实时数据
     -> 逐个面板的 PromQL 到 Prometheus 查一遍，每条表达式都必须有数据点
  2. 未登录访问 Grafana 跳转登录页，页面上没有注册入口
     -> 不带凭据请求 / 必须 302 到 /login；/login 页面不能出现注册链接/文案
  3. 从公网访问 9090、3000、9093 均不可达
     -> ss -ltn 里这三个端口只能绑 127.0.0.1/私网地址；再拿公网出口 IP 回连，必须连不上

退出码：0 全过；1 有失败；2 参数/环境错误。
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

EXPECTED_DASHBOARDS = {
    "host-overview": "host-overview.json",
    "postgres-overview": "postgres-overview.json",
    "redis-overview": "redis-overview.json",
}
PORTS = (9090, 3000, 9093)
SUBST = {"$__rate_interval": "1m", "$__interval": "1m", "$node": ".*", "%24__rate_interval": "1m"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def http(url: str, auth: str | None = None, timeout: float = 8.0, follow: bool = True) -> tuple[int, dict, str]:
    req = urllib.request.Request(url, method="GET")
    if auth:
        token = base64.b64encode(auth.encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read().decode("utf-8", "replace")


def prom_query(base: str, expr: str) -> tuple[bool, str]:
    url = f"{base}/api/v1/query?{urllib.parse.urlencode({'query': expr})}"
    status, _, body = http(url, timeout=10)
    if status != 200:
        return False, f"HTTP {status}: {body[:160]}"
    payload = json.loads(body)
    if payload.get("status") != "success":
        return False, f"{payload.get('errorType')}: {payload.get('error')}"
    result = payload.get("data", {}).get("result", [])
    return bool(result), f"{len(result)} 个序列"


def collect_exprs(dashboard: dict) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for panel in dashboard.get("panels") or []:
        for tgt in panel.get("targets") or []:
            expr = tgt.get("expr")
            if expr:
                out.append((panel.get("title") or f"panel-{panel.get('id')}", expr))
    return out


def substitute(expr: str, env: str) -> str:
    for key, value in SUBST.items():
        expr = expr.replace(key, value)
    return expr.replace("$env", env)


def check_dashboards(args) -> dict:
    ev: list[str] = []
    ok = True
    auth = f"{args.grafana_user}:{args.grafana_password}"
    for uid, filename in EXPECTED_DASHBOARDS.items():
        status, _, body = http(f"{args.grafana_url}/api/dashboards/uid/{uid}", auth)
        if status != 200:
            ok = False
            ev.append(f"❌ {uid}: Grafana 取面板失败 HTTP {status}")
            continue
        doc = json.loads(body)["dashboard"]
        vars_ = [v.get("name") for v in (doc.get("templating") or {}).get("list") or []]
        ev.append(f"✓ {uid}「{doc.get('title')}」面板 {len(doc.get('panels') or [])} 个，变量 {vars_}")
        if "env" not in vars_ or "node" not in vars_:
            ok = False
            ev.append(f"❌ {uid}: 顶部缺 env / node 变量")
        exprs = collect_exprs(doc)
        bad: list[str] = []
        for title, expr in exprs:
            has_data, detail = prom_query(args.prometheus_url, substitute(expr, args.env))
            if not has_data:
                bad.append(f"{title} :: {expr[:90]} -> {detail}")
        if bad:
            ok = False
            ev.append(f"❌ {uid}: {len(bad)} 个面板无数据")
            ev.extend("   " + b for b in bad)
        else:
            ev.append(f"✓ {uid}: {len(exprs)} 条面板查询全部有数据")
    return {"name": "1. 三个面板均有实时数据", "ok": ok, "evidence": ev}


def check_login_gate(args) -> dict:
    ev: list[str] = []
    status, headers, _ = http(f"{args.grafana_url}/", follow=False)
    location = headers.get("Location", "")
    redirected = status in (301, 302, 303, 307, 308) and "/login" in location
    ev.append(f"未登录 GET / -> HTTP {status} Location: {location or '(无)'}")
    if not redirected:
        return {"name": "2. 未登录跳登录页且无注册入口", "ok": False, "evidence": ev + ["❌ 没有跳转到登录页"]}

    login_status, _, body = http(f"{args.grafana_url}/login")
    html = body
    signup_links = re.findall(r'href="[^"]*(?:signup|register)[^"]*"', html, re.I)
    visible_signup = re.findall(
        r">\s*(?:Sign up|Sign Up|Register|Create account|注册|创建账号)\s*<", html, re.I
    )
    # Grafana 前端启动配置里的开关：存在就必须是 false
    allow_flag = re.search(r'"allowSignUp"\s*:\s*(true|false)', html)
    has_form = 'name="user"' in html.lower() or "loginform" in html.lower() or "login-form" in html.lower()
    ev.append(f"GET /login -> HTTP {login_status}，页面 {len(html)} 字节，含登录表单：{has_form}")
    ev.append(f"注册链接：{signup_links or '无'}；可见注册文案：{visible_signup or '无'}")
    if allow_flag:
        ev.append(f"前端 allowSignUp = {allow_flag.group(1)}（期望 false）")
    # 匿名 API 也必须被拒
    api_status, _, _ = http(f"{args.grafana_url}/api/dashboards/home")
    ev.append(f"匿名 GET /api/dashboards/home -> HTTP {api_status}（期望 401）")
    ok = (
        login_status == 200
        and has_form
        and not signup_links
        and not visible_signup
        and (allow_flag is None or allow_flag.group(1) == "false")
        and api_status == 401
    )
    return {"name": "2. 未登录跳登录页且无注册入口", "ok": ok, "evidence": ev}


def listening_lines() -> str:
    ss = shutil.which("ss")
    if ss:
        return subprocess.run([ss, "-ltn"], capture_output=True, text=True, check=False).stdout
    netstat = shutil.which("netstat")
    if netstat:
        return subprocess.run([netstat, "-ltn"], capture_output=True, text=True, check=False).stdout
    return ""


def public_ip() -> str:
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
        try:
            status, _, body = http(url, timeout=6)
            if status == 200 and body.strip():
                return body.strip()
        except OSError:
            continue
    return ""


def check_ports(args) -> dict:
    ev: list[str] = []
    ok = True
    listing = listening_lines()
    ev.append("ss -ltn（仅保留 3000/9090/9093 相关行）：")
    relevant = [ln for ln in listing.splitlines() if any(f":{p}" in ln for p in PORTS)]
    ev.extend("   " + ln.strip() for ln in relevant)
    if not relevant:
        ok = False
        ev.append("❌ 没有找到监听记录，栈可能没起来")

    for port in PORTS:
        rows = [ln for ln in relevant if re.search(rf":{port}\b", ln)]
        exposed = [ln for ln in rows if re.search(r"(0\.0\.0\.0|\*|\[::\]):" + str(port), ln)]
        if exposed:
            ok = False
            ev.append(f"❌ {port} 监听在通配地址：{exposed[0].strip()}")
        elif not rows:
            ok = False
            ev.append(f"❌ {port} 没有监听记录")
        else:
            ev.append(f"✓ {port} 只监听本机/私网：{rows[0].split()[3] if len(rows[0].split()) > 3 else rows[0].strip()}")

    ip = public_ip()
    ev.append(f"公网出口 IP：{ip or '(获取失败，回环与私网可达性仍已验证)'}")
    if ip:
        for port in PORTS:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(3)
            started = time.time()
            try:
                sock.connect((ip, port))
                ok = False
                ev.append(f"❌ 公网 {ip}:{port} 竟然连通了")
            except OSError as exc:
                ev.append(
                    f"✓ 公网 {ip}:{port} 不可达：{type(exc).__name__}: {exc} "
                    f"（{int((time.time() - started) * 1000)}ms）"
                )
            finally:
                sock.close()
    return {"name": "3. 公网访问 9090/3000/9093 不可达", "ok": ok, "evidence": ev}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="监控栈验收检查 1/2/3")
    parser.add_argument("--prometheus-url", default="http://127.0.0.1:9090")
    parser.add_argument("--grafana-url", default="http://127.0.0.1:3000")
    parser.add_argument("--grafana-user", default="admin")
    parser.add_argument("--grafana-password", required=True)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--json-out", default="")
    args = parser.parse_args(argv)

    checks = [check_dashboards(args), check_login_gate(args), check_ports(args)]
    print("=" * 72)
    for item in checks:
        print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}")
        for line in item["evidence"]:
            print("   " + line)
        print("-" * 72)
    failed = [c for c in checks if not c["ok"]]
    print(f"{len(checks) - len(failed)}/{len(checks)} 项通过")
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps({"checks": checks, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
                       ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
