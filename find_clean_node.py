#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""找一个不做 TLS 劫持的干净节点（检查 apkpure 证书链）"""
import json
import ssl
import sys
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


def check_node(node):
    api("/proxies/" + urllib.parse.quote("Proxies"), method="PUT",
        body={"name": node})
    ctx = ssl.create_default_context()
    try:
        req = urllib.request.Request(
            "https://d.apkpure.com/b/XAPK/com.google.android.gsf?version=latest")
        req.add_header("User-Agent",
                       "Mozilla/5.0 (Windows NT 10.0; Win64; x64)")
        r = urllib.request.urlopen(req, timeout=25, context=ctx)
        head = r.headers
        clen = head.get("Content-Length")
        ctype = head.get("Content-Type")
        return f"✅ 干净 (Content-Type={ctype}, 大小={clen})"
    except ssl.SSLCertVerificationError as e:
        return f"❌ TLS 劫持 ({str(e)[:60]})"
    except Exception as e:
        return f"? 其他: {str(e)[:80]}"


nodes = ["🇸🇬 新加坡", "🇺🇸 美国", "CN丨台湾01", "🇰🇷 韩国", "DE丨德国", "UK丨英国",
         "US丨洛杉矶丨家宽", "SG丨新加坡01", "JP丨日本01"]
for node in nodes:
    try:
        print(f"{node}: {check_node(node)}")
    except Exception as e:
        print(f"{node}: 错误 {e}")
