#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试各节点到 apkmirror 的 TLS 是否干净，并尝试抓取 GSF 兼容版本"""
import json
import re
import ssl
import sys
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def api(path, method="GET", body=None, timeout=15):
    req = urllib.request.Request("http://127.0.0.1:9097" + path, method=method)
    req.add_header("Authorization", "Bearer mysecret")
    req.add_header("Content-Type", "application/json")
    data = json.dumps(body).encode() if body else None
    r = urllib.request.urlopen(req, data=data, timeout=timeout)
    raw = r.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def https_get(url, timeout=25):
    """走系统代理(Clash) + 严格证书校验"""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": "http://127.0.0.1:7897",
                                      "https": "http://127.0.0.1:7897"}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    return opener.open(req, timeout=timeout).read()


nodes = ["US丨洛杉矶丨家宽", "🇺🇸 美国", "🇸🇬 新加坡", "CN丨台湾01",
         "🇰🇷 韩国", "DE丨德国", "UK丨英国", "🇯🇵 日本"]
good = []
for node in nodes:
    try:
        api("/proxies/" + urllib.parse.quote("Proxies"), method="PUT",
            body={"name": node})
        html = https_get("https://www.apkmirror.com/apk/google-inc/google-services-framework/")
        n = len(re.findall(r"/apk/google-inc/google-services-framework/", html))
        print(f"{node}: ✅ apkmirror 可达 (页面 {len(html)} 字节, 变体链接 {n})")
        good.append(node)
        break
    except ssl.SSLCertVerificationError as e:
        print(f"{node}: ❌ TLS 劫持")
    except Exception as e:
        print(f"{node}: ? {str(e)[:70]}")

if not good:
    print("\n没有干净节点可访问 apkmirror")
    sys.exit(1)

node = good[0]
print(f"\n使用节点: {node}")
html = https_get("https://www.apkmirror.com/apk/google-inc/google-services-framework/").decode(
    "utf-8", "replace")
# 变体链接: /apk/google-inc/google-services-framework/google-services-framework-<ver>-android-apk-download/
variants = re.findall(
    r'href="(/apk/google-inc/google-services-framework/[^"]+?android-apk-download/)"',
    html)
seen = set()
for v in variants:
    name = v.rsplit("/", 1)[-1]
    if name in seen:
        continue
    seen.add(name)
    print("  变体:", name)
