"""Self-hosted application component."""

import base64
import hashlib
import json
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timezone

import httpx

AUTH = "https://clerk.higgsfield.ai/oauth"
MCP = "https://mcp.higgsfield.ai/mcp"
from .config import site_url
REDIRECT = site_url() + "/api/higgsfield/callback"
SCOPE = "openid email offline_access"
QUOTE_PROMPT = "Animate the product cover with a gentle camera movement."

                                                                                                                      
MODELS = {
    "nano_pro": {"title": "Nano Banana Pro", "model": "nano_banana_pro", "params": {"resolution": "2k"}},
    "nano2": {"title": "Nano Banana 2", "model": "nano_banana_2", "params": {"resolution": "2k"}},
    "gpt": {"title": "GPT Image 2.5", "model": "gpt_image_2_5", "params": {"variant": "flare", "quality": "high", "resolution": "2k"}},
    "sunburst": {"title": "GPT Image 2.5 Sunburst", "model": "gpt_image_2_5", "params": {"variant": "sunburst", "quality": "high", "resolution": "2k"}},
    "seedream": {"title": "Seedream 5.0 Pro", "model": "seedream_v5_pro", "params": {"resolution": "2k"}},
}


class HFError(RuntimeError):
    pass


class HFServiceError(HFError):
    """User-visible diagnosis from fixed local messages, without provider payloads."""


def _http_problem(status):
    if status == 401:
        return HFServiceError("Higgsfield не подтвердил авторизацию. Подключи его заново в настройках аккаунта.")
    if status == 403:
        return HFServiceError("Higgsfield отказал в доступе (403). Проверь права подключения в настройках аккаунта.")
    if status == 429:
        return HFServiceError("Higgsfield ограничил частоту запросов (429). Повтори позже.")
    return HFServiceError(f"Higgsfield ответил HTTP {status}.")


def _j(v):
    return v if isinstance(v, dict) else json.loads(v)


                                                           
def _client_id(c) -> str:
    r = c.execute("SELECT value FROM app_settings WHERE key='hf_oauth_client'").fetchone()
    if r:
        return _j(r["value"])["client_id"]
    d = httpx.post(f"{AUTH}/register", json={"client_name": "platform.example.org AI-100metric", "redirect_uris": [REDIRECT],
                                               "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                                               "token_endpoint_auth_method": "none", "scope": SCOPE}, timeout=30).json()
    c.execute("INSERT INTO app_settings(key,value) VALUES ('hf_oauth_client',%s)", (json.dumps({"client_id": d["client_id"]}),))
    return d["client_id"]


def auth_url(c, ws_id: int, uid: int) -> str:
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    c.execute("INSERT INTO app_settings(key,value) VALUES (%s,%s)",
              (f"hf_oauth_state:{state}", json.dumps({"ws": ws_id, "uid": uid, "v": verifier, "at": time.time()})))
    return f"{AUTH}/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": _client_id(c), "redirect_uri": REDIRECT, "scope": SCOPE, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP})


def _save(c, ws_id: int, uid: int | None, tok: dict, email: str | None = None):
    from . import vault
    blob = json.dumps({"access": tok["access_token"], "refresh": tok.get("refresh_token"), "exp": time.time() + int(tok.get("expires_in") or 3600) - 60})
    c.execute("""INSERT INTO workspace_secrets(workspace_id,kind,enc,info,added_by) VALUES (%s,'higgsfield',%s,%s,%s) ON CONFLICT (workspace_id,kind)
                 DO UPDATE SET enc=EXCLUDED.enc, info=CASE WHEN %s THEN EXCLUDED.info ELSE workspace_secrets.info END,
                 added_at=CASE WHEN EXCLUDED.added_by IS NULL THEN workspace_secrets.added_at ELSE EXCLUDED.added_at END,
                 added_by=coalesce(EXCLUDED.added_by, workspace_secrets.added_by)""",
              (ws_id, vault.encrypt(blob), json.dumps({"email": email} if email else {}), uid, bool(email)))


def callback(c, state: str, code: str) -> int:
    r = c.execute("DELETE FROM app_settings WHERE key=%s RETURNING value", (f"hf_oauth_state:{state}",)).fetchone()
    if not r:
        raise HFError("Ссылка входа устарела — нажмите «Подключить» ещё раз")
    st = _j(r["value"])
    if time.time() - st["at"] > 1800:
        raise HFError("Ссылка входа устарела — нажмите «Подключить» ещё раз")
    t = httpx.post(f"{AUTH}/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                                          "client_id": _client_id(c), "code_verifier": st["v"], "resource": MCP}, timeout=30)
    if t.status_code != 200:
        raise HFError(f"Higgsfield не выдал доступ ({t.status_code})")
    tok = t.json()
    email = None
    try:
        payload = tok.get("id_token", "").split(".")[1]
        email = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email")
    except Exception:                
        pass
    _save(c, st["ws"], st["uid"], tok, email)
    return st["ws"]


def _token(c, ws_id: int) -> tuple[str, str] | None:
    from . import vault
    r = c.execute("SELECT enc,extract(epoch FROM added_at)::text AS connection_id FROM workspace_secrets WHERE workspace_id=%s AND kind='higgsfield'", (ws_id,)).fetchone()
    if not r:
        return None
    d = json.loads(vault.decrypt(bytes(r["enc"])))
    c.commit()                                                                                                 
    if d["exp"] > time.time():
        return d["access"], r["connection_id"]
    if not d.get("refresh"):
        raise _http_problem(401)
    t = httpx.post(f"{AUTH}/token", data={"grant_type": "refresh_token", "refresh_token": d["refresh"],
                                         "client_id": _client_id(c), "resource": MCP}, timeout=30)
    if t.status_code != 200:
        if t.status_code == 400 and t.headers.get("content-type", "").startswith("application/json"):
            try:
                expired = t.json().get("error") == "invalid_grant"
            except (ValueError, AttributeError):
                expired = False
            if expired:
                raise _http_problem(401)
        raise _http_problem(t.status_code)
    tok = t.json()
    tok.setdefault("refresh_token", d["refresh"])
    _save(c, ws_id, None, tok)
    c.commit()
    return tok["access_token"], r["connection_id"]


def shop_ws(c, shop: int) -> int:
    return c.execute("SELECT workspace_id FROM accounts WHERE id=%s", (shop,)).fetchone()["workspace_id"]


def connected(c, shop: int) -> bool:
    return bool(c.execute("SELECT 1 FROM workspace_secrets WHERE workspace_id=%s AND kind='higgsfield'", (shop_ws(c, shop),)).fetchone())


           
class Client:
    def __init__(self, c, shop: int):
        connection = _token(c, shop_ws(c, shop))
        if not connection:
            raise HFServiceError("Подключи Higgsfield в настройках аккаунта.")
        tok, self.connection_id = connection
        self.h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "Authorization": f"Bearer {tok}"}
        self._next_id = 1
        self._video_quote_method = None
        init = self._rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "ai-stometric", "version": "1.0"}})
        version = (init.get("result") or {}).get("protocolVersion")
        if version not in ("2025-11-25", "2025-06-18", "2025-03-26"):
            raise HFServiceError("Не удалось согласовать версию подключения с Higgsfield.")
        self.h["MCP-Protocol-Version"] = version
        self._rpc("notifications/initialized", {}, notify=True)

    def _rpc(self, method: str, params: dict, notify: bool = False) -> dict:
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            body["id"] = self._next_id
            self._next_id += 1
        r = httpx.post(MCP, headers=self.h, json=body, timeout=120)
        self._last_request_id = r.headers.get("x-request-id", "")
        if r.status_code >= 400:
            raise _http_problem(r.status_code)
        if r.headers.get("mcp-session-id"):
            self.h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
        if notify:
            return {}
        if r.headers.get("content-type", "").split(";")[0].lower() == "text/event-stream":
            events = r.text.replace("\r\n", "\n").split("\n\n")
            replies = ("\n".join(line[5:].lstrip(" ") for line in event.splitlines()
                                 if line.startswith("data:")) for event in events)
        else:
            replies = (r.text,)
        for item in replies:
            try:
                message = json.loads(item)
            except ValueError:
                continue
            if (isinstance(message, dict) and type(message.get("id")) is int and message["id"] == body["id"]
                    and "method" not in message and ("result" in message or "error" in message)):
                return message
        raise HFServiceError("Higgsfield не вернул ответ на отправленный запрос.")

    def _discover_video_quote(self):
        cursor = None
        seen = set()
        legacy = None
        for _ in range(64):
            reply = self._rpc("tools/list", {"cursor": cursor} if cursor else {})
            if isinstance(reply.get("error"), dict) and reply["error"].get("code") == -32601:
                                                                                               
                return "estimate_video_cost", {}
            listing = reply.get("result") or {}
            if not isinstance(listing.get("tools"), list):
                raise HFServiceError("Не удалось прочитать каталог методов Higgsfield для расчёта цены.")
            for tool in listing["tools"]:
                if not isinstance(tool, dict):
                    continue
                if tool.get("name") == "estimate_video_cost":
                    return "estimate_video_cost", tool.get("inputSchema", {})
                if tool.get("name") == "generate_video" and _declares_price_only(tool):
                    legacy = ("generate_video", tool["inputSchema"])
            cursor = listing.get("nextCursor")
            if not cursor:
                if legacy:
                    return legacy
                raise HFServiceError("В подключении Higgsfield нет метода с подтверждённым режимом расчёта цены видео.")
            if not isinstance(cursor, str) or cursor in seen:
                break
            seen.add(cursor)
        raise HFServiceError("Не удалось прочитать каталог методов Higgsfield полностью.")

    def call(self, tool: str, **args) -> dict:
        quote = tool == "estimate_video_cost"
        if quote:
            if self._video_quote_method is None:
                self._video_quote_method = self._discover_video_quote()
            tool, schema = self._video_quote_method
            args = _quote_arguments(tool, schema, args["params"])
        resp = self._rpc("tools/call", {"name": tool, "arguments": args})
        if "error" in resp:
            if quote:
                raise _quote_problem(resp["error"], tool, getattr(self, "_last_request_id", ""))
            raise HFError(str(resp["error"].get("message"))[:300])
        res = resp.get("result") or {}
        if res.get("structuredContent"):
            out = res["structuredContent"]
        else:
            separator = "\n" if quote else ""
            text = separator.join(x.get("text", "") for x in res.get("content") or [] if x.get("type") == "text")
            try:
                out = json.loads(text)
            except ValueError:
                out = {"text": text}
        if quote and (res.get("isError") or isinstance(out, dict) and out.get("error")):
            raise _quote_problem({"error": out, "content": res.get("content"), "_meta": res.get("_meta")},
                                 tool, getattr(self, "_last_request_id", ""))
        if res.get("isError"):
            raise HFError(str(out.get("error") or out.get("text") or out)[:300])
        return out


def _local_field(root, field):
    """Read one definition from this catalog entry. Never load an external schema."""
    if isinstance(field, dict) and "$ref" in field:
        ref = field["$ref"]
        parts = ref.split("/") if isinstance(ref, str) else []
        if len(parts) == 3 and parts[0] == "#" and parts[1] in ("$defs", "definitions"):
            defs = root.get(parts[1])
            return defs.get(parts[2]) if isinstance(defs, dict) else None
        return None
    return field


def _quote_arguments(tool, schema, settings):
    """Encode the same model options using the price tool's advertised contract."""
    if not isinstance(schema, dict):
        raise HFServiceError("Не удалось прочитать формат параметров расчёта Higgsfield.")
    props = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(props, dict) or not isinstance(required, list) or not all(isinstance(k, str) for k in required):
        raise HFServiceError("Не удалось прочитать обязательные поля расчёта Higgsfield.")
    values = dict(settings)
    if tool == "generate_video":
                                                                                       
        values["get_cost"] = True
    if "params" in props or not props:
        field = _local_field(schema, props.get("params", {}))
        if not isinstance(field, dict):
            raise HFServiceError("Не удалось прочитать тип поля params для расчёта Higgsfield.")
        types = field.get("type")
        variants = field.get("anyOf") or field.get("oneOf") or []
        if isinstance(types, str):
            types = [types]
        if types is not None and not isinstance(types, list):
            raise HFServiceError("Не удалось прочитать тип поля params для расчёта Higgsfield.")
        if not types and isinstance(variants, list):
            types = [v.get("type") for v in variants if isinstance(v, dict)]
        as_text = bool(types and all(t in ("string", "null") for t in types) and "string" in types)
        if types and not as_text and "object" not in types and None not in types:
            raise HFServiceError("Higgsfield объявил неподдерживаемый тип параметров расчёта цены.")
        if as_text and tool != "estimate_video_cost":
            raise HFServiceError("Higgsfield не подтвердил формат режима расчёта без создания задания.")
        allowed = field.get("properties", {})
        if not isinstance(allowed, dict):
            raise HFServiceError("Не удалось прочитать поля настроек расчёта Higgsfield.")
        if field.get("additionalProperties") is False and values.keys() - allowed.keys():
            raise HFServiceError("Метод расчёта Higgsfield не принимает выбранные настройки видео.")
        if field.get("additionalProperties") is not False or "prompt" in allowed:
            values.setdefault("prompt", QUOTE_PROMPT)
        args = {"params": json.dumps(values, ensure_ascii=False) if as_text else values}
    elif tool == "estimate_video_cost" and "model" in props:
        values.setdefault("prompt", QUOTE_PROMPT)
        args = values
        if schema.get("additionalProperties") is False:
            if settings.keys() - props.keys():
                raise HFServiceError("Метод расчёта Higgsfield не принимает выбранные настройки видео.")
            args = {k: v for k, v in args.items() if k in props}
    else:
        raise HFServiceError("В описании метода расчёта Higgsfield нет полей params или model.")
    if "context" in required:
        args["context"] = "Price estimate only"
    if any(k not in args for k in required):
        raise HFServiceError("В подключении Higgsfield расчёт цены требует дополнительных параметров.")
    return args


def _declares_price_only(tool):
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict):
        return False

    def properties(node):
        node = _local_field(schema, node)
        fields = node.get("properties") if isinstance(node, dict) else None
        return fields if isinstance(fields, dict) else {}

    flag = properties(properties(schema).get("params")).get("get_cost")
    if not isinstance(flag, dict):
        return False
    kinds = flag.get("type")
    if kinds is None and isinstance(flag.get("anyOf"), list):
        kinds = [option.get("type") if isinstance(option, dict) else None for option in flag["anyOf"]]
    if kinds not in ("boolean", ["boolean", "null"], ["null", "boolean"]):
        return False
                                                                                                
    description = " ".join(str(flag.get("description", "")).lower().split())
    price = re.search(r"\b(?:cost|price|credits?)\b", description)
    no_job = re.search(r"\b(?:without|instead of) (?:actually )?(?:submitting|generating|creating|starting) "
                       r"(?:(?:a|an|any|the) )?(?:jobs?|videos?|generations?|requests?)\b"
                       r"|\b(?:without|instead of) (?:actually )?generating[.!]?$"
                       r"|\b(?:does not|will not) (?:submit|start) (?:a|any) job\b"
                       r"|\bno job (?:is |will be )?submitted\b", description)
    return bool(price and no_job and not re.search(r"\bfalse\b|not supported|ignored", description))


def _quote_problem(reply, tool, request_id=""):
                                                                                
                                                                                       
    message = str(reply).lower()
    code = reply.get("code") if isinstance(reply, dict) else None
    if any(s in message for s in ("insufficient_scope", "permission denied", "forbidden", "write access", "write permission", "read-only access")):
        return _http_problem(403)
    if any(s in message for s in ("unsupported client", "client not supported", "client is not allowed", "unauthorized_client")):
        return HFServiceError("Higgsfield отклонил подключение приложения 100MC к методу расчёта.")
    if any(s in message for s in ("invalid_target", "invalid audience", "audience mismatch")):
        return HFServiceError("Higgsfield отклонил доступ к своему MCP. Подключи Higgsfield заново в настройках аккаунта.")
    if any(s in message for s in ("invalid_token", "unauthorized", "not authenticated", "authentication required", "sign in required", "token expired")):
        return _http_problem(401)
    if any(s in message for s in ("rate_limit", "rate limit", "too many requests")):
        return _http_problem(429)
    if "insufficient credits" in message or "insufficient_credits" in message:
        return HFServiceError("Higgsfield сообщил, что в подключённом аккаунте недостаточно кредитов.")
    if any(issue in message for issue in ("subscription_required", "paid plan required", "requires a paid plan", "active subscription required",
                                          "requires an active subscription", "subscription is required", "upgrade your plan")):
        return HFServiceError("Higgsfield требует платную подписку для этого запроса. Проверь тариф подключённого аккаунта.")
    if any(s in message for s in ("workspace_required", "workspace not selected", "select a workspace", "no active workspace")):
        return HFServiceError("Higgsfield просит выбрать рабочее пространство. Проверь выбор рабочего пространства в подключённом аккаунте.")
    if code == -32601 or "unknown tool" in message or "tool not found" in message or ("estimate_video_cost" in message and "not found" in message):
        return HFServiceError("В этом подключении Higgsfield недоступен метод расчёта стоимости видео.")
    if "unknown model" in message or "unsupported model" in message:
        return HFServiceError("Для выбранной модели Higgsfield не предоставляет расчёт цены в этом подключении.")
    fields = ("params", "prompt", "model", "duration", "aspect_ratio", "context", "medias", "start_image", "use_unlim", "sound", "mode", "resolution")
    if code == -32602 or any(s in message for s in ("invalid parameters", "validation error", "invalid argument", "field required", "invalid_type", "is required", "required argument", "missing required", "expected string")):
        names = [k for k in fields if re.search(r"\b" + k + r"\b", message)]
        detail = "Поля в ответе Higgsfield — " + ", ".join(names) + "." if names else "Проверь выбранную модель и длительность."
        return HFServiceError("Higgsfield отклонил параметры расчёта. " + detail)
    http = re.search(r"""(?:\bhttp(?:/\d(?:\.\d)?)?\s+|['"]?(?:status_code|statuscode|http_status|status)['"]?\s*[:=]\s*['"]?)(4\d\d|5\d\d)\b""", message)
    if http:
        return _http_problem(int(http[1]))
    method = "estimate_video_cost" if tool == "estimate_video_cost" else "generate_video (get_cost)"
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    info = [method, when]
    if type(code) is int and -32768 <= code <= -32000:
        info.append(f"код MCP {code}")
    ref = re.search(r"""['"]?(?:request_id|requestid|trace_id|x-request-id)['"]?\s*[:=]\s*['"]?([a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})\b""", message)
    if isinstance(request_id, str) and re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", request_id):
        info.append("ID запроса " + request_id)
    elif ref:
        info.append("ID запроса " + ref[1])
    return HFServiceError("Higgsfield отклонил запрос стоимости видео. Сведения для поддержки — " + ", ".join(info) + ".")


def _params(model: str, prompt: str, media_ids: list[str]) -> dict:
    m = MODELS[model]
    p = {"model": m["model"], "prompt": prompt[:5000], "aspect_ratio": "3:4", **m["params"], "use_unlim": False}
    if media_ids:
        p["medias"] = [{"role": "image_references", "value": x} for x in media_ids[:10]]
    return p


def cost(cl: Client, model: str) -> float | None:
    try:
        r = cl.call("generate_image", params={**_params(model, "product slide", []), "get_cost": True},
                    context="Cost preflight for marketplace card slides")
        return float((r.get("cost") or {}).get("credits_exact") or (r.get("cost") or {}).get("credits"))
    except (HFError, TypeError, ValueError):
        return None


def upload(cl: Client, raw: bytes, mime: str, name: str) -> str:
    r = cl.call("media_upload", filename=name, content_type=mime)
    uploads = r.get("uploads", [r]) if isinstance(r, dict) and not r.get("error") else []
    u = uploads[0] if isinstance(uploads, list) and len(uploads)==1 else None
    if not isinstance(u, dict) or not isinstance(u.get("media_id"), str) or not u["media_id"] or not u.get("upload_url"):
        raise HFServiceError("Higgsfield не выдал адрес для загрузки изображения.")
    p = httpx.put(u["upload_url"], content=raw, headers={"Content-Type": u.get("content_type") or mime}, timeout=120)
    if not p.is_success:
        raise HFServiceError(f"Higgsfield не принял изображение (HTTP {p.status_code}).")
    confirmed = cl.call("media_confirm", media_id=u["media_id"], type="image")
    if not isinstance(confirmed, dict) or confirmed.get("error"):
        raise HFServiceError("Higgsfield не подтвердил загрузку изображения.")
    if "results" in confirmed and not any(isinstance(item,dict) and item.get("media_id")==u["media_id"]
            and item.get("status") not in ("failed","error","rejected") for item in (confirmed["results"] or [])):
        raise HFServiceError("Higgsfield не подтвердил загруженное изображение.")
    return u["media_id"]


def submit(cl: Client, model: str, prompt: str, media_ids: list[str]) -> str:
    r = cl.call("generate_image_batch", requests=[{"index": 0, "params": _params(model, prompt, media_ids)}],
                context="Marketplace product card slides by an approved brief")
    jobs = r.get("jobs") or []
    if not jobs or not jobs[0].get("job_id"):
        raise HFError(f"Higgsfield не принял задачу: {str(r.get('errors') or r.get('failed') or r)[:300]}")
    return jobs[0]["job_id"]


def wait(cl: Client, job_id: str) -> dict:
    r = cl.call("jobs_wait", jobs=[{"index": 0, "job_id": job_id}], timeout_seconds=15)
    return (r.get("jobs") or [{}])[0]
