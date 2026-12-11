"""xiaohongshu-mcp on this Mac: the local MCP server (xpzouying/xiaohongshu-mcp, http://127.0.0.1:18060/mcp)
drives a bundled Chromium already logged in to the user's 小红书 account, so publishing happens here with the user's
own session — never on the shared server, and never with their password.

The binary lives in ~/.paper2brain-tools/xiaohongshu-mcp/; it is started on demand and reused while it runs."""
import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
TOOLS = HOME / ".paper2brain-tools" / "xiaohongshu-mcp"
BIN = TOOLS / "xiaohongshu-mcp-darwin-arm64"
PORT = int(os.environ.get("XHS_MCP_PORT", "18060"))
URL = f"http://127.0.0.1:{PORT}/mcp"
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 本机端口，别走公司代理


class McpError(RuntimeError):
    pass


def _rpc(method, params=None, rid=1, timeout=20):
    req = urllib.request.Request(
        URL,
        data=json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        method="POST",
    )
    with _opener.open(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    # 服务器可能回 SSE 帧（event: message / data: {...}）
    if raw.lstrip().startswith(("event:", "data:")):
        for line in raw.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                break
    got = json.loads(raw)
    if got.get("error"):
        raise McpError(str(got["error"].get("message") or got["error"])[:400])
    return got.get("result") or {}


def alive():
    try:
        _rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "paper2brain", "version": "1"}}, timeout=3)
        return True
    except (urllib.error.URLError, OSError, ValueError, McpError):
        return False


def start(wait=40):
    """Start the local MCP server if it is not up yet (it downloads its Chromium once)."""
    if alive():
        return True
    if not BIN.is_file():
        raise McpError(f"没装 xiaohongshu-mcp：{BIN} 不存在")
    subprocess.Popen([str(BIN), "-port", f":{PORT}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    deadline = time.time() + wait
    while time.time() < deadline:
        if alive():
            return True
        time.sleep(1)
    raise McpError("xiaohongshu-mcp 没能在 40 秒内启动（首次运行要先下载内置浏览器）")


def call(name, args=None, timeout=120):
    """One MCP tool call → {text, images: [base64 png], is_error}."""
    start()
    _rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "paper2brain", "version": "1"}})
    res = _rpc("tools/call", {"name": name, "arguments": args or {}}, timeout=timeout)
    texts, images = [], []
    for c in res.get("content") or []:
        if c.get("type") == "text":
            texts.append(c.get("text") or "")
        elif c.get("type") == "image" and c.get("data"):
            images.append(c["data"])
    return {"text": "\n".join(t for t in texts if t).strip(), "images": images,
            "is_error": bool(res.get("isError"))}


def login_status():
    got = call("check_login_status", timeout=40)
    return {"logged_in": "未登录" not in got["text"] and not got["is_error"], "text": got["text"]}


def login_qrcode():
    got = call("get_login_qrcode", timeout=60)
    img = f"data:image/png;base64,{got['images'][0]}" if got["images"] else ""
    return {"text": got["text"], "qrcode": img}


def publish(title, content, images, tags=None, visibility="公开可见", is_original=False, is_ai_generated=None):
    """images: list of local absolute paths (or http links). Returns the MCP reply text."""
    args = {"title": title, "content": content, "images": list(images), "visibility": visibility}
    if tags:
        args["tags"] = list(tags)
    if is_original:
        args["is_original"] = True
    if is_ai_generated is not None:
        args["is_ai_generated"] = bool(is_ai_generated)
    got = call("publish_content", args, timeout=300)
    if got["is_error"]:
        raise McpError(got["text"] or "发布失败")
    return got["text"]


def write_images(images, folder):
    """Base64 PNG/JPEG from the web page → files the MCP tool can upload."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, item in enumerate(images):
        head, _, data = item.partition(",")
        ext = ".jpg" if "jpeg" in head or "jpg" in head else ".png"
        path = folder / f"{i + 1:02d}{ext}"
        path.write_bytes(base64.b64decode(data or item))
        paths.append(str(path))
    return paths
