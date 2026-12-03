#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""列出 Clash 分组成员并切到指定出口 IP 的节点"""
import json
import sys
import time
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")


def api(path, method="GET", body=None, timeout=15):
    req = urllib.request.Request("http://127.0.0.1:9097" + path, method=method)
    req.add_header("Authorization", "Bearer mysecret")
    req.add_header("Content-Type", "application/json")
    data = json.dumps(body).encode() if body else None
    r = urllib.request.urlopen(req, data=data, timeout=timeout)
    raw = r.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def exit_ip():
    proxy = urllib.request.ProxyHandler(
        {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"})
    opener = urllib.request.build_opener(proxy)
    r = opener.open("https://api.ipify.org?format=json", timeout=20)
    return json.loads(r.read().decode())["ip"]


proxies = api("/proxies")["proxies"]
groups = [(n, p) for n, p in proxies.items()
          if p["type"] == "Selector" and n != "GLOBAL"]
for n, p in groups:
    print(f"分组 {n!r} 成员: {p.get('all')}")

target_group = groups[0][0]
want_ip = sys.argv[1] if len(sys.argv) > 1 else "156.224.79.30"
print(f"\n寻找出口 IP = {want_ip} 的节点...")
for node in groups[0][1].get("all", []):
    try:
        api("/proxies/" + urllib.parse.quote(target_group), method="PUT",
            body={"name": node})
        time.sleep(1.5)
        ip = exit_ip()
        mark = "✅ 命中" if ip == want_ip else ""
        print(f"  {node}: 出口 {ip} {mark}")
        if ip == want_ip:
            print(f"\n已锁定节点 {node} (出口 {ip})")
            break
    except Exception as e:
        print(f"  {node}: 错误 {str(e)[:60]}")
