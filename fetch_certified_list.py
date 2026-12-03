#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""换节点下载 Google 已认证设备列表"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
URL = "https://storage.googleapis.com/play_public_v2/com.android.vending/current.json"
OUT = os.path.join("data", "play_certified_devices.json")


def api(path, method="GET", body=None, timeout=15):
    req = urllib.request.Request("http://127.0.0.1:9097" + path, method=method)
    req.add_header("Authorization", "Bearer mysecret")
    req.add_header("Content-Type", "application/json")
    data = json.dumps(body).encode() if body else None
    r = urllib.request.urlopen(req, data=data, timeout=timeout)
    raw = r.read().decode("utf-8")
    return json.loads(raw) if raw else {}


proxies = api("/proxies")["proxies"]
groups = [(n, p) for n, p in proxies.items()
          if p["type"] == "Selector" and n != "GLOBAL"]
gname = groups[0][0]
nodes = [x for x in groups[0][1].get("all", [])
         if x not in ("DIRECT", "REJECT", "自动选择", "故障转移")]

for node in nodes:
    try:
        api("/proxies/" + urllib.parse.quote(gname), method="PUT",
            body={"name": node})
        time.sleep(1.5)
        proxy = urllib.request.ProxyHandler(
            {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"})
        opener = urllib.request.build_opener(proxy)
        req = urllib.request.Request(URL, headers={"User-Agent": "curl/8"})
        data = opener.open(req, timeout=90).read()
        os.makedirs("data", exist_ok=True)
        with open(OUT, "wb") as f:
            f.write(data)
        print(f"✅ {node}: 下载成功 {len(data) // 1024} KB")
        break
    except Exception as e:
        print(f"  {node}: {str(e)[:80]}")
else:
    print("所有节点都失败")
    sys.exit(1)
