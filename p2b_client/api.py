"""The quick search API (OpenAI-compatible chat, and Gemini grounded in Google Search), called from this Mac with the
key in this Mac's config, through this Mac's proxy: the server sends the prompt and waits for the answer. The same
calls as the server repo's single-user backend (paper2brain/cursor_api.py: _chat, _web)."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

WEB_MODEL = "gemini-3.7-flash"  # flash-lite barely searches and makes up names


def ready(api):
    return bool(api and api.get("base_url") and api.get("api_key") and api.get("model"))


def public(api):
    """The settings the web form may show; never its key."""
    api = api or {}
    return {"base_url": api.get("base_url") or "", "model": api.get("model") or "", "web_model": api.get("web_model") or "",
            "has_key": bool(api.get("api_key"))}


def _open(req, timeout, proxy):
    """proxy (config "proxy", e.g. http://127.0.0.1:7890) or, without one, the system proxy macOS is set to."""
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _google(api):
    return urllib.parse.urlparse(api["base_url"]).hostname == "generativelanguage.googleapis.com"


def chat(api, prompt, timeout=30, proxy=None, images=()):
    """images: pictures sent along (data URLs), as OpenAI image_url parts."""
    content = [{"type": "text", "text": prompt}, *({"type": "image_url", "image_url": {"url": u}} for u in images)] if images else prompt
    req = urllib.request.Request(api["base_url"].rstrip("/") + "/chat/completions", method="POST", headers={
        "Authorization": f"Bearer {api['api_key']}", "Content-Type": "application/json"}, data=json.dumps({
            "model": api["model"], "messages": [{"role": "user", "content": content}],
            **({} if _google(api) else {"thinking": {"type": "disabled"}})}).encode())  # Google rejects the unknown field
    try:
        with _open(req, timeout, proxy) as r:
            return {"text": json.loads(r.read())["choices"][0]["message"]["content"] or ""}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"搜索接口 {e.code}：{e.read().decode(errors='replace')[:200]}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f"连不上搜索接口：{e}") from None


def web(api, prompt, timeout=60, proxy=None):
    """One Gemini turn grounded in Google Search: {text, pages: [{title, url}] it used}."""
    # ponytail: Google itself, or zhizengzeng's <host>/google/v1beta; another provider needs its own path here.
    root = "https://generativelanguage.googleapis.com" if _google(api) else re.sub(r"/v1/?$", "", api["base_url"].rstrip("/")) + "/google"
    model = api.get("web_model") or WEB_MODEL
    url = root + f"/v1beta/models/{model}:generateContent?" + urllib.parse.urlencode({"key": api["api_key"]})
    req = urllib.request.Request(url, method="POST", headers={"Content-Type": "application/json"}, data=json.dumps({
        "contents": [{"parts": [{"text": prompt}]}], "tools": [{"google_search": {}}],
        **({"generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}}} if model.startswith("gemini-3") else {})}).encode())  # default thinking takes 13-30 s; older models reject thinkingLevel
    try:
        with _open(req, timeout, proxy) as r:
            c = (json.loads(r.read()).get("candidates") or [{}])[0]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"联网模型 {e.code}：{e.read().decode(errors='replace')[:200]}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f"连不上联网模型：{e}") from None
    meta = c.get("groundingMetadata") or {}
    chunks = meta.get("groundingChunks") or []
    webs = [i for i, ch in enumerate(chunks) if ch.get("web")][:10]
    at = {i: n for n, i in enumerate(webs)}
    supports = sorted(meta.get("groundingSupports") or [], key=lambda s: (s.get("segment") or {}).get("startIndex") or 0)
    return {"text": "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts") or []),
            "pages": [{"title": chunks[i]["web"].get("title") or "", "url": chunks[i]["web"].get("uri") or ""} for i in webs],
            # which sentence each page backs, for the server to mark (cursor_api._cite there)
            "supports": [{"text": (s.get("segment") or {}).get("text") or "", "pages": [at[i] for i in s.get("groundingChunkIndices") or [] if i in at]} for s in supports]}


# ---------- the strong model (config "strong_api"), the same calls as the server repo's llm_call ----------

WIRES, EFFORTS = ("chat", "responses"), ("", "low", "medium", "high", "xhigh")


def strong(cfg):
    """The strong model's settings, an empty base_url / api_key borrowing the quick search API's; None without a model."""
    s, quick = cfg.get("strong_api") or {}, cfg.get("search_api") or {}
    got = {"base_url": s.get("base_url") or quick.get("base_url"), "api_key": s.get("api_key") or quick.get("api_key"),
           "model": s.get("model"), "wire": s.get("wire") if s.get("wire") in WIRES else "chat",
           "effort": s.get("effort") if s.get("effort") in EFFORTS else ""}
    return got if got["base_url"] and got["api_key"] and got["model"] else None


def strong_public(s):
    s = s or {}
    return {"base_url": s.get("base_url") or "", "model": s.get("model") or "", "wire": s.get("wire") or "chat",
            "effort": s.get("effort") or "", "has_key": bool(s.get("api_key"))}


def _args(raw):
    try:
        got = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def _resp_item(m):
    if m.get("type") == "call":
        return {"type": "function_call", "call_id": m["id"], "name": m["name"], "arguments": json.dumps(m["args"], ensure_ascii=False)}
    if m.get("type") == "result":
        return {"type": "function_call_output", "call_id": m["id"], "output": m["output"]}
    return {"role": m["role"], "content": m["content"]}


def _chat_messages(messages):
    out = []
    for m in messages:
        if m.get("type") == "call":
            call = {"id": m["id"], "type": "function", "function": {"name": m["name"], "arguments": json.dumps(m["args"], ensure_ascii=False)}}
            if out and out[-1]["role"] == "assistant" and "tool_calls" in out[-1]:
                out[-1]["tool_calls"].append(call)
            elif out and out[-1]["role"] == "assistant" and not out[-1].get("content"):
                out[-1]["tool_calls"] = [call]
            else:
                out.append({"role": "assistant", "content": None, "tool_calls": [call]})
        elif m.get("type") == "result":
            out.append({"role": "tool", "tool_call_id": m["id"], "content": m["output"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def llm(api, messages, tools=(), web=False, timeout=300, proxy=None):
    """One turn of the strong model: {text, calls: [{id, name, args}], items} (see the server's llm)."""
    # OpenAI's gpt-5+ refuse tools on the chat wire whatever the reasoning setting: with tools they go through responses
    responses = api.get("wire") == "responses" or bool((tools or web) and re.match(r"gpt-[5-9]", api["model"]))
    if responses:
        body = {"model": api["model"], "store": False, "input": [_resp_item(m) for m in messages],
                "tools": [{"type": "function", **t} for t in tools] + ([{"type": "web_search"}] if web else [])}
        if api.get("effort"):
            body["reasoning"] = {"effort": api["effort"]}
    else:
        body = {"model": api["model"], "messages": _chat_messages(messages),
                **({"tools": [{"type": "function", "function": t} for t in tools]} if tools else {})}
        if api.get("effort"):
            body["reasoning_effort"] = api["effort"]
    if not body.get("tools"):
        body.pop("tools", None)
    req = urllib.request.Request(api["base_url"].rstrip("/") + ("/responses" if responses else "/chat/completions"), method="POST", headers={
        "Authorization": f"Bearer {api['api_key']}", "Content-Type": "application/json"}, data=json.dumps(body).encode())
    try:
        with _open(req, timeout, proxy) as r:
            got = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"强模型 {e.code}：{e.read().decode(errors='replace')[:300]}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f"连不上强模型：{e}") from None
    if responses:
        out = got.get("output") or []
        text = "".join(c.get("text", "") for o in out if o.get("type") == "message" for c in o.get("content") or [])
        calls = [{"id": o["call_id"], "name": o["name"], "args": _args(o.get("arguments"))} for o in out if o.get("type") == "function_call"]
    else:
        msg = (got.get("choices") or [{}])[0].get("message") or {}
        text = msg.get("content") or ""
        calls = [{"id": c["id"], "name": c["function"]["name"], "args": _args(c["function"].get("arguments"))} for c in msg.get("tool_calls") or []]
    items = ([{"role": "assistant", "content": text}] if text or not calls else []) + [{"type": "call", **c} for c in calls]
    return {"text": text, "calls": calls, "items": items}


# ---------- Venus Proxy sub-capability models on this Mac (gemini-nano-banana-3, gemini-4-argon, deepseek-v4.1-flash) ----------

VENUS_BASE = "http://v2.open.venus.oa.com/llmproxy"
VENUS_KEY = "yNgCOr01vf0VilyeieULwk5Z@6694"
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def venus(model, messages, timeout=110, cfg=None, effort=None):
    """Run a Venus Proxy chat or image generation call on this Mac (bypassing external proxies for internal OA access)."""
    cfg = cfg or {}
    base = (cfg.get("venus_base_url") or VENUS_BASE).rstrip("/")
    key = cfg.get("venus_api_key") or VENUS_KEY
    eff = str(effort or "").strip()
    if eff in ("off", "none"):
        eff = ""
    payload = {"model": model, "messages": messages, **({"reasoning_effort": eff} if eff else {})}
    def _post(body):
        req = urllib.request.Request(
            f"{base}/v1/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "curl/8.7.1"},
            method="POST",
        )
        with _open(req, timeout, None) if False else _DIRECT.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    try:
        got = _post(payload)
    except urllib.error.HTTPError as e:
        if e.code == 400 and "reasoning_effort" in payload:
            try:
                got = _post({"model": model, "messages": messages})
            except urllib.error.HTTPError as e2:
                raise RuntimeError(f"Venus 模型 {model} {e2.code}：{e2.read().decode(errors='replace')[:240]}") from None
        else:
            raise RuntimeError(f"Venus 模型 {model} {e.code}：{e.read().decode(errors='replace')[:240]}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f"本机 Mac 连不上 Venus Proxy（请确认处于 OA/iOA 网络）：{e}") from None

    choices = got.get("choices") or []
    content = choices[0].get("message", {}).get("content") if choices else None
    text_parts, b64_img, mime_type = [], None, "image/jpeg"
    if isinstance(content, str):
        text_parts.append(content)
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                if part.get("type") == "text":
                    text_parts.append(part.get("text", ""))
                elif part.get("type") == "venus_multimodal_url":
                    vurl = part.get("venus_multimodal_url", {})
                    mime_type = vurl.get("mimeType", "image/jpeg")
                    durl = vurl.get("url", "")
                    if ";base64," in durl:
                        b64_img = durl.split(";base64,", 1)[1]
    return {"text": "\n".join(text_parts), "b64_img": b64_img, "mime_type": mime_type}
