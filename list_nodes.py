#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
list_nodes.py — 列出 Clash 分组/节点，并逐个测出口 IP + Google 注册可达性
"""
import json
import sys
import time
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

CTRL = "http://127.0.0.1:9097"
PROXY = "http://127.0.0.1:7897"


def api(path, method="GET", body=None, timeout=15):
    req = urllib.request.Request(CTRL + path, method=method)
    req.add_header("Authorization", "Bearer mysecret")
    req.add_header("Content-Type", "application/json")
    data = json.dumps(body).encode() if body else None
    raw = urllib.request.urlopen(req, data=data, timeout=timeout).read().decode()
    return json.loads(raw) if raw else {}


def opener():
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))


def probe(url, timeout=20):
    try:
        r = opener().open(urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout)
        return r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return f"__ERR__{str(e)[:60]}"


def main():
    proxies = api("/proxies")["proxies"]
    groups = [(n, p) for n, p in proxies.items()
              if p["type"] in ("Selector", "URLTest", "Fallback") and n != "GLOBAL"]
    print("=== 分组 ===")
    for n, p in groups:
        print(f"  [{n}] 当前={p.get('now')} 成员={len(p.get('all', []))}")
        print("    ", p.get("all"))

    if not groups:
        print("无 Selector 分组")
        return 1

    gname, gp = groups[0]
    skip = {"DIRECT", "REJECT", "GLOBAL", "自动选择", "故障转移", "Pass", "Global"}
    nodes = [x for x in gp.get("all", []) if x not in skip]

    print(f"\n=== 逐节点测出口 (组 '{gname}') ===")
    print(f"{'节点':<26} {'出口IP':<17} {'地区':<20} GoogleSignup")
    print("-" * 95)
    results = []
    for node in nodes:
        try:
            api("/proxies/" + urllib.parse.quote(gname), method="PUT",
                body={"name": node})
        except Exception as e:  # noqa: BLE001
            print(f"  {node:<26} 切换失败 {e}")
            continue
        time.sleep(1.6)
        ip = probe("https://api.ipify.org")
        if ip.startswith("__ERR__"):
            print(f"  {node:<26} {ip}")
            results.append((node, None, None, False))
            continue
        geo = probe("https://ipinfo.io/json")
        try:
            gj = json.loads(geo)
            loc = f"{gj.get('city','')}/{gj.get('country','')} {gj.get('org','')[:18]}"
        except Exception:  # noqa: BLE001
            loc = geo[:30]
        # Google 注册页可达性
        g = probe("https://accounts.google.com/signup")
        gok = "gstatic" in g or "accounts.google" in g
        print(f"  {node:<26} {ip:<17} {loc:<20} {'OK' if gok else 'FAIL'}")
        results.append((node, ip, loc, gok))

    print("\n=== 推荐 (Google 可达 + 出口 IP) ===")
    good = [r for r in results if r[3] and r[1]]
    for node, ip, loc, _ in good:
        print(f"  {node:<26} {ip:<17} {loc}")
    if not good:
        print("  (无)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
