import socket
import hashlib
import base64
import json
import urllib.request
import time
import struct
import os

def simple_ws_connect(ws_url):
    url_clean = ws_url.replace("ws://", "")
    host_port, path = url_clean.split("/", 1)
    host, port = host_port.split(":")
    port = int(port)
    path = "/" + path

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.connect((host, port))

    sec_key = base64.b64encode(os.urandom(16)).decode('utf-8')
    headers = [
        f"GET {path} HTTP/1.1",
        f"Host: {host}:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {sec_key}",
        "Sec-WebSocket-Version: 13",
        "\r\n"
    ]
    s.sendall("\r\n".join(headers).encode('utf-8'))

    resp = b""
    while b"\r\n\r\n" not in resp:
        data = s.recv(4096)
        if not data:
            break
        resp += data

    if b"101 " not in resp:
        raise Exception(f"WS handshake failed: {resp.decode('utf-8', errors='ignore')}")

    return s

def send_ws_text(sock, text):
    payload = text.encode('utf-8')
    length = len(payload)
    mask_key = os.urandom(4)
    header = bytearray()
    header.append(0x81)

    if length <= 125:
        header.append(0x80 | length)
    elif length <= 65535:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))

    header.extend(mask_key)
    masked = bytearray(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    sock.sendall(header + masked)

msg_id = 100

def cdp_eval(ws, expr):
    global msg_id
    msg_id += 1
    cmd = {
        "id": msg_id,
        "method": "Runtime.evaluate",
        "params": { "expression": expr }
    }
    send_ws_text(ws, json.dumps(cmd))
    time.sleep(0.05)

def main():
    # 1. 查找已打开的 Edge 页面
    targets_data = urllib.request.urlopen("http://127.0.0.1:9222/json").read().decode('utf-8')
    targets = json.loads(targets_data)
    page_target = next((t for t in targets if t.get("type") == "page"), None)
    
    if not page_target:
        print("未找到活动页面，请确认 Edge 是否在 9222 端口运行。")
        return

    ws_url = page_target["webSocketDebuggerUrl"]
    print("CDP 连接已建立:", ws_url)
    ws = simple_ws_connect(ws_url)

    # 2. 导航到本地协同 HTML
    file_path = os.path.abspath("shared_workspace.html").replace("\\", "/")
    nav_cmd = {
        "id": 1,
        "method": "Page.navigate",
        "params": { "url": f"file:///{file_path}" }
    }
    send_ws_text(ws, json.dumps(nav_cmd))
    time.sleep(1.2) # 等待页面就绪

    # 3. AI 模拟动作序列
    cdp_eval(ws, "appendLog('ai', '🤖 AI Agent 已通过 CDP 协议接入当前会话，准备演示人机协同。');")
    time.sleep(1.0)

    # 动作 1: AI 移动虚拟光标到右侧的任务框
    cdp_eval(ws, "appendLog('ai', '🤖 AI 正在移动虚拟光标定位目标输入框...');")
    cdp_eval(ws, "aiMoveCursor(750, 185);")
    time.sleep(0.8)

    # 动作 2: 点击输入框
    cdp_eval(ws, "aiClickEffect(750, 185);")
    cdp_eval(ws, "document.getElementById('ai-task-input').focus();")
    time.sleep(0.5)

    # 动作 3: 逐字打字
    text_to_type = "Codex-Style Shared Engine: 双端同屏协同演示中..."
    curr = ""
    for char in text_to_type:
        curr += char
        cdp_eval(ws, f"document.getElementById('ai-task-input').value = '{curr}';")
        time.sleep(0.06)

    cdp_eval(ws, "appendLog('ai', '🤖 AI 完成自动化表单录入，准备触发提交...');")
    time.sleep(0.8)

    # 动作 4: 移动到执行按钮并点击
    cdp_eval(ws, "aiMoveCursor(670, 245);")
    time.sleep(0.6)
    cdp_eval(ws, "aiClickEffect(670, 245);")
    cdp_eval(ws, "document.getElementById('ai-status-text').innerText = '✅ 任务执行成功！AI 正在同屏待命。';")
    cdp_eval(ws, "appendLog('ai', '🎉 AI 任务执行完成！此时请你在左侧随意用鼠标点击或打字，验证人机并行不阻塞。');")

    print("AI 自动化演示动作执行完毕。保持 CDP 监听中...")

    # 动作 5: 开启循环心跳并让出控制权给人类
    for i in range(1, 15):
        time.sleep(2)
        cdp_eval(ws, f"appendLog('system', '⚡ [同屏心跳] 第 {i*2} 秒：AI 与人类处于同一个 DOM 上下文，随时响应双向操作。');")

    ws.close()
    print("演示结束。")

if __name__ == "__main__":
    main()
