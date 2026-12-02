#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""快速测速所有节点（排除已用过的日本01/02）并切到最快者。"""
import json
import sys
import urllib.parse
import urllib.request

CTRL = "http://127.0.0.1:9097"
SECRET = "mysecret"
SKIP = {"日本01", "日本02"}


def api(path, method="GET", body=None, timeout=12):
    req = urllib.request.Request(CTRL + path, method=method)
    req.add_header("Authorization", f"Bearer {SECRET}")
    req.add_header("Content-Type", "application/json")
    data = json.dumps(body).encode() if body else None
    return json.load(urllib.request.urlopen(req, data=data, timeout=timeout))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    proxies = api("/proxies")["proxies"]
    groups = {n: p for n, p in proxies.items()
              if p["type"] in ("Selector", "URLTest", "Fallback")}
    main = max((p for n, p in groups.items()
                if n != "GLOBAL" and p["type"] == "Selector"),
               key=lambda p: len(p.get("all", [])))
    print(f"分组: {main['name']} (当前 {main.get('now')})")

    results = []
    for name in main["all"]:
        if name in SKIP or name not in proxies:
            continue
        try:
            r = api("/proxies/" + urllib.parse.quote(name) +
                    "/delay?timeout=6000&url=https%3A%2F%2Fwww.google.com%2Fgenerate_204",
                    timeout=9)
            results.append((r["delay"], name))
            print(f"  {name}: {r['delay']}ms")
        except Exception:
            print(f"  {name}: 失败")

    if not results:
        print("没有可用节点")
        return 1
    results.sort()
    delay, best = results[0]
    print(f"\n最快可用节点: {best} ({delay}ms)")
    api("/proxies/" + urllib.parse.quote(main["name"]), method="PUT",
        body={"name": best})
    try:
        api("/proxies/GLOBAL", method="PUT", body={"name": best})
    except Exception:
        pass
    print("已切换:", api("/proxies/" + urllib.parse.quote(main["name"]))["now"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
