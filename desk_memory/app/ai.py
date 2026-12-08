"""Pluggable AI providers: Anthropic (Claude), Google Gemini, OpenAI, Ollama, any OpenAI-compatible server."""
import json
import re
import urllib.parse

from net import HttpError, request

PROVIDERS = {
    "anthropic": {"label": "Anthropic (Claude)", "base": "https://api.anthropic.com", "key": True},
    "gemini": {"label": "Google Gemini", "base": "https://generativelanguage.googleapis.com/v1beta", "key": True},
    "openai": {"label": "OpenAI", "base": "https://api.openai.com/v1", "key": True},
    "ollama": {"label": "Ollama (local)", "base": "http://homeassistant.local:11434", "key": False},
    "openai_compatible": {"label": "OpenAI-compatible (LM Studio, OpenRouter, Azure, vLLM…)", "base": "", "key": False},
    "none": {"label": "Off (no AI, notes are filed by hand)", "base": "", "key": False},
}


class AiError(Exception):
    pass


def _base(cfg):
    return (cfg.get("base_url") or PROVIDERS.get(cfg.get("provider"), {}).get("base") or "").rstrip("/")


def _parse_json(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise AiError("The AI didn't reply with valid JSON. Try a larger or newer model.")


def chat(cfg, system, user, want_json=True, max_tokens=4000):
    p = cfg.get("provider") or "none"
    model = cfg.get("model") or ""
    if p == "none":
        raise AiError("AI is turned off in Settings.")
    if not model:
        raise AiError("Pick an AI model in Settings first.")
    temp = float(cfg.get("temperature", 0.2))
    try:
        if p == "anthropic":
            if not cfg.get("api_key"):
                raise AiError("Add your Anthropic API key in Settings.")
            r = request("POST", _base(cfg) + "/v1/messages",
                        headers={"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"},
                        body={"model": model, "max_tokens": max_tokens, "temperature": temp,
                              "system": system, "messages": [{"role": "user", "content": user}]})
            text = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
        elif p == "gemini":
            if not cfg.get("api_key"):
                raise AiError("Add your Google Gemini API key in Settings (from aistudio.google.com).")
            name = model if model.startswith("models/") else "models/" + model
            gen = {"temperature": temp, "maxOutputTokens": max(max_tokens, 8192)}
            if want_json:
                gen["responseMimeType"] = "application/json"
            r = request("POST", f"{_base(cfg)}/{urllib.parse.quote(name, safe='/')}:generateContent",
                        headers={"x-goog-api-key": cfg["api_key"]},
                        body={"systemInstruction": {"parts": [{"text": system}]},
                              "contents": [{"role": "user", "parts": [{"text": user}]}],
                              "generationConfig": gen}, timeout=300)
            cands = r.get("candidates") or []
            if not cands:
                reason = (r.get("promptFeedback") or {}).get("blockReason") or "no answer"
                raise AiError(f"Google Gemini returned no answer ({reason}).")
            parts = (cands[0].get("content") or {}).get("parts") or []
            text = "".join(pt.get("text", "") for pt in parts if not pt.get("thought"))
            if not text:
                raise AiError(f"Google Gemini returned an empty answer ({cands[0].get('finishReason')}).")
        elif p == "ollama":
            body = {"model": model, "stream": False, "options": {"temperature": temp, "num_ctx": int(cfg.get("context", 16384))},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            if want_json:
                body["format"] = "json"
            r = request("POST", _base(cfg) + "/api/chat", body=body, timeout=600)
            text = (r.get("message") or {}).get("content", "")
        else:  # openai / openai_compatible
            headers = {}
            if cfg.get("api_key"):
                headers["Authorization"] = "Bearer " + cfg["api_key"]
            elif p == "openai":
                raise AiError("Add your OpenAI API key in Settings.")
            if not _base(cfg):
                raise AiError("Add the server's base URL in Settings, e.g. http://192.168.1.20:1234/v1")
            body = {"model": model, "temperature": temp,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            if want_json and p == "openai":
                body["response_format"] = {"type": "json_object"}
            r = request("POST", _base(cfg) + "/chat/completions", headers=headers, body=body, timeout=300)
            text = r["choices"][0]["message"].get("content") or ""
    except HttpError as e:
        detail = e.body.get("error", e.body) if isinstance(e.body, dict) else e.body
        if isinstance(detail, dict):
            detail = detail.get("message") or json.dumps(detail)
        raise AiError(f"{PROVIDERS[p]['label']} returned an error ({e.status}): {str(detail)[:300]}") from None
    return _parse_json(text) if want_json else text


def list_models(cfg):
    p = cfg.get("provider")
    try:
        if p == "anthropic":
            r = request("GET", _base(cfg) + "/v1/models?limit=100",
                        headers={"x-api-key": cfg.get("api_key", ""), "anthropic-version": "2023-06-01"})
            return [m["id"] for m in r.get("data", [])]
        if p == "gemini":
            out, token = [], ""
            for _ in range(5):
                r = request("GET", _base(cfg) + "/models?pageSize=100" + ("&pageToken=" + urllib.parse.quote(token) if token else ""),
                            headers={"x-goog-api-key": cfg.get("api_key", "")})
                out += [m["name"].removeprefix("models/") for m in r.get("models", [])
                        if "generateContent" in (m.get("supportedGenerationMethods") or [])]
                token = r.get("nextPageToken")
                if not token:
                    break
            return sorted(out)
        if p == "ollama":
            r = request("GET", _base(cfg) + "/api/tags")
            return sorted(m["name"] for m in r.get("models", []))
        if p in ("openai", "openai_compatible"):
            headers = {"Authorization": "Bearer " + cfg["api_key"]} if cfg.get("api_key") else {}
            r = request("GET", _base(cfg) + "/models", headers=headers)
            return sorted(m["id"] for m in r.get("data", []))
    except HttpError as e:
        raise AiError(f"Couldn't list models: {e}") from None
    return []


def test(cfg):
    r = chat(cfg, "Reply with JSON only.", 'Return {"ok": true, "model": "<your model name>"}', max_tokens=100)
    return bool(r.get("ok"))
