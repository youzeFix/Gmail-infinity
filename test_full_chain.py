#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并测试: 出口 IP → 新提取 → 经当前节点链路验证"""
import json
import socket
import ssl
import struct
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


# 1) 当前出口 IP
proxy = urllib.request.ProxyHandler(
    {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"})
opener = urllib.request.build_opener(proxy)
exit_ip = json.loads(
    opener.open("https://api.ipify.org?format=json", timeout=20).read().decode()
)["ip"]
print(f"[1] 当前出口 IP: {exit_ip}")

# 2) 新提取（美国, HTTP 协议）
API_URL = ("https://www.ipwo.net/api/proxy/get_proxy_ip?num=10&regions=US"
           "&protocol=http&return_type=txt&lb=1&sb=")
req = urllib.request.Request(API_URL)
req.add_header("User-Agent", "curl/8.0.1")
body = urllib.request.urlopen(req, timeout=20).read().decode()
plist = []
for line in body.splitlines():
    line = line.strip()
    if line and ":" in line and line[0].isdigit():
        h, _, p = line.partition(":")
        plist.append((h, int(p)))
print(f"[2] 新提取 {len(plist)} 条: {plist[:3]}...")

# 3) 经当前节点 → ip:port → HTTP CONNECT → 目标
def chain_test(phost, pport):
    s = socket.create_connection(("127.0.0.1", 7897), timeout=15)
    try:
        s.settimeout(12)
        s.sendall(b"\x05\x01\x00")
        s.recv(2)
        hb = phost.encode()
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb
                  + struct.pack(">H", pport))
        r = s.recv(64)
        if r[1] != 0:
            return f"Clash→代理失败 REP={r[1]}"
        req = (f"CONNECT api.ipify.org:443 HTTP/1.1\r\n"
               f"Host: api.ipify.org:443\r\n"
               f"User-Agent: curl/8.0.1\r\n\r\n")
        s.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = s.recv(256)
            if not d:
                return "代理无响应"
            buf += d
        status = buf.split(b"\r\n")[0].decode("latin1")
        if " 200" not in status:
            return f"CONNECT 失败: {status}"
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ts = ctx.wrap_socket(s, server_hostname="api.ipify.org")
        ts.sendall(b"GET /?format=json HTTP/1.1\r\nHost: api.ipify.org\r\n"
                   b"Connection: close\r\n\r\n")
        data = b""
        ts.settimeout(15)
        try:
            while True:
                d = ts.recv(2048)
                if not d:
                    break
                data += d
        except Exception:
            pass
        return "✅ " + data[-90:].decode("utf-8", "replace")
    finally:
        try:
            s.close()
        except Exception:
            pass


ok = 0
for phost, pport in plist[:5]:
    try:
        result = chain_test(phost, pport)
        print(f"  {phost}:{pport} → {result}")
        if "✅" in result:
            ok += 1
    except Exception as e:
        print(f"  {phost}:{pport} → 错误: {e}")
print(f"\n通过: {ok}/5")
