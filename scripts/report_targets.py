#!/usr/bin/env python3
"""打印 Prometheus 当前抓取目标的健康状态（CI 留档用）。"""

from __future__ import annotations

import json
import sys
import time
import urllib.request

URL = "http://127.0.0.1:9090/api/v1/targets"


def main() -> int:
    data = None
    for _ in range(20):
        try:
            with urllib.request.urlopen(URL, timeout=5) as resp:
                data = json.load(resp)
            break
        except Exception as exc:  # noqa: BLE001
            print(f"等待 Prometheus 就绪：{exc}", file=sys.stderr)
            time.sleep(2)
    if data is None:
        print("❌ 取不到 /api/v1/targets", file=sys.stderr)
        return 1

    targets = data["data"]["activeTargets"]
    print(f"{'JOB':10} {'TARGET':48} {'HEALTH':10} LAST_ERROR")
    unhealthy = 0
    for t in targets:
        err = (t.get("lastError") or "")[:80]
        if t["health"] != "up":
            unhealthy += 1
        print(f"{t['labels'].get('job', ''):10} {t['scrapeUrl']:48} {t['health']:10} {err}")
    print(f"\n共 {len(targets)} 个目标，其中 {unhealthy} 个不是 up")
    # 这里只是留档快照：刚起栈时目标可能还是 unknown，真正的门槛是验收脚本。
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
