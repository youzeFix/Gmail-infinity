#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查当前 Clash 节点出口 IP 及其到 ipwo 网关的连通性"""
import base64
import json
import socket
import struct
import sys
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


proxies = api("/proxies")["proxies"]
gname, group = max(
    ((n, p) for n, p in proxies.items()
     if p["type"] == "Selector" and n != "GLOBAL"),
    key=lambda kv: len(kv[1].get("all", [])),
    default=(None, None))
if gname:
    print(f"主分组: {gname}  当前节点: {group.get('now')}")

proxy = urllib.request.ProxyHandler(
    {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"})
opener = urllib.request.build_opener(proxy)
exit_ip = None
try:
    r = opener.open("https://api.ipify.org?format=json", timeout=20)
    exit_ip = json.loads(r.read().decode())["ip"]
    print(f"当前出口 IP: {exit_ip}")
except Exception as e:
    print("出口 IP 获取失败:", e)

import struct  # noqa
try:
    s = socket.create_connection(("127.0.0.1", 7897), timeout=20)
    s.sendall(b"\x05\x01\x00")
    s.recv(2)
    hb = b"us.ipwo.net"
    s.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb
              + struct.pack(">H", 7878))
    r = s.recv(262)
    ok = r[1] == 0
    print(f"经当前节点连 ipwo 网关(7878): REP={r[1]} "
          f"({'成功' if ok else '失败'})")
    if ok:
        USER = "regfac01_custom_zone_US_sid_85852314_time_10"
        TOKEN = base64.b64encode(f"{USER}:regreg123".encode()).decode()
        req = (f"CONNECT api.ipify.org:443 HTTP/1.1\r\n"
               f"Host: api.ipify.org:443\r\n"
               f"Proxy-Authorization: Basic {TOKEN}\r\n"
               f"User-Agent: curl/8.0.1\r\n\r\n")
        s.sendall(req.encode())
        s.settimeout(15)
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = s.recv(1024)
            if not d:
                break
            buf += d
        print("  ipwo 网关回应:",
              (buf.decode("utf-8", "replace") if buf else "(空)")[:220])
    s.close()
except Exception as e:
    print("ipwo 连接测试失败:", e)
