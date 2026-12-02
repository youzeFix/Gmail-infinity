#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
clash_switch.py — 通过 Clash 外部控制器测速并切换节点
用法:
    python clash_switch.py list                 # 列出所有节点及延迟
    python clash_switch.py switch [关键词]       # 测速后切到最快的节点（可按关键词过滤）
    python clash_switch.py ip                   # 查看当前出口 IP
"""
import json
import sys
import urllib.request
import urllib.error

CTRL = "http://127.0.0.1:9097"
SECRET = "mysecret"


def api(path, method="GET", body=None, timeout=10):
    req = urllib.request.Request(CTRL + path, method=method)
    req.add_header("Authorization", f"Bearer {SECRET}")
    req.add_header("Content-Type", "application/json")
    data = json.dumps(body).encode() if body else None
    with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
        raw = r.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"

    if cmd == "ip":
        cfg = api("/configs")
        port = cfg.get("mixed-port") or cfg.get("port") or 7890
        proxy = urllib.request.ProxyHandler(
            {"http": f"http://127.0.0.1:{port}", "https": f"http://127.0.0.1:{port}"})
        opener = urllib.request.build_opener(proxy)
        for src in ("https://api.ipify.org?format=json", "http://ip-api.com/json"):
            try:
                print(src, "->", opener.open(src, timeout=10).read().decode())
                break
            except Exception as e:
                print(f"{src} failed: {e}")
        return 0

    data = api("/proxies")
    proxies = data["proxies"]

    # 找出真实节点（非分组）
    groups = {n: p for n, p in proxies.items() if p["type"] in ("Selector", "URLTest", "Fallback")}
    nodes = {n: p for n, p in proxies.items()
             if p["type"] not in ("Selector", "URLTest", "Fallback", "Direct",
                                  "Reject", "Compatible", "Pass", "RejectDrop",
                                  "PassRule", "RejectDrop")}

    if cmd == "list":
        print("== 分组 ==")
        for n, p in groups.items():
            print(f"  {n} | type={p['type']} now={p.get('now','')} "
                  f"| 成员数={len(p.get('all', []))}")
        print("== 节点 ==")
        for n, p in nodes.items():
            hist = p.get("history") or []
            delay = hist[-1]["delay"] if hist else "?"
            print(f"  {n} | {p['type']} | 延迟={delay}ms")
        return 0

    if cmd == "switch":
        keyword = sys.argv[2] if len(sys.argv) > 2 else ""
        # 主选择组：成员最多的 Selector（GLOBAL 除外）
        main_group = max((p for n, p in groups.items()
                          if n != "GLOBAL" and p["type"] == "Selector"),
                         key=lambda p: len(p.get("all", [])), default=None)
        if main_group is None:
            print("未找到 Selector 分组")
            return 1
        print(f"目标分组: {main_group['name']} (当前: {main_group.get('now','')})")

        candidates = [n for n in main_group.get("all", [])
                      if n in nodes and (keyword in n or not keyword)]
        if not candidates:
            print("没有匹配的候选节点")
            return 1

        # 测速
        results = []
        for name in candidates:
            try:
                r = api(f"/proxies/{urllib.request.quote(name)}/delay"
                        f"?timeout=5000&url=https%3A%2F%2Fwww.google.com%2Fgenerate_204",
                        timeout=8)
                delay = r.get("delay")
                results.append((delay, name))
                print(f"  {name}: {delay}ms")
            except Exception as e:
                print(f"  {name}: 超时/失败")
        if not results:
            print("所有节点均不可用")
            return 1

        results.sort()
        best_delay, best = results[0]
        print(f"\n切到最快节点: {best} ({best_delay}ms)")
        api(f"/proxies/{urllib.request.quote(main_group['name'])}",
            method="PUT", body={"name": best})
        now = api(f"/proxies/{urllib.request.quote(main_group['name'])}").get("now")
        print(f"已确认分组当前节点: {now}")

        # GLOBAL 组同步切换（mode=global 时生效）
        if "GLOBAL" in groups and best in groups["GLOBAL"].get("all", []):
            try:
                api("/proxies/GLOBAL", method="PUT", body={"name": best})
                print("GLOBAL 组已同步")
            except Exception:
                pass
        return 0

    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
