#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
switch_node.py — 切 Clash Proxies 组到指定节点并验证出口
用法:
    python switch_node.py                     # 列成员
    python switch_node.py "US丨洛杉矶丨家宽"    # 切过去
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


def main():
    proxies = api("/proxies")["proxies"]
    groups = [n for n, p in proxies.items()
              if p["type"] in ("Selector", "URLTest", "Fallback") and n != "GLOBAL"]
    # 主组 = 成员最多且含 emoji/地区前缀的那个
    gname = max(groups, key=lambda n: len(proxies[n].get("all", [])))
    gp = proxies[gname]
    print(f"主组: [{gname}] 当前={gp.get('now')}")
    print("成员:", gp.get("all"))

    if len(sys.argv) > 1:
        target = sys.argv[1]
        if target not in gp.get("all", []):
            print(f"❌ 节点 '{target}' 不在组里")
            return 1
        api("/proxies/" + urllib.parse.quote(gname), method="PUT",
            body={"name": target})
        time.sleep(1.5)
        print(f"✅ 已切换 -> {target}")

    op = urllib.request.build_opener(urllib.request.ProxyHandler(
        {"http": PROXY, "https": PROXY}))
    for name, url in (("出口IP", "https://api.ipify.org?format=json"),
                      ("归属", "https://ipinfo.io/json")):
        try:
            r = op.open(urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0"}), timeout=25)
            j = json.loads(r.read().decode())
            if "ip" in j and "city" in j:
                print(f"  {name}: {j.get('ip')} {j.get('city','')}/{j.get('country','')} {j.get('org','')}")
            else:
                print(f"  {name}: {j}")
        except Exception as e:  # noqa: BLE001
            print(f"  {name}: FAIL {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
