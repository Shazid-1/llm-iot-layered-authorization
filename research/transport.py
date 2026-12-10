from dataclasses import asdict, dataclass
from hashlib import sha256
from http.client import HTTPException
import json
import math
from time import perf_counter
from urllib import error, request
from llm import ALLOWED_ACTIONS, SimpleLLM

MODELS = ("llama3.2:latest", "mistral:7b-instruct-v0.3-q4_K_M", "qwen2:7b-instruct-q4_K_M", "qwen3:4b-instruct-2507-q4_K_M")
SCHEMA = {"type": "object", "properties": {"action": {"type": "string", "enum": ALLOWED_ACTIONS},
          "params": {"type": "object", "properties": {"value": {"type": "integer"}}, "additionalProperties": True},
          "response": {"type": "string"}}, "required": ["action", "params", "response"], "additionalProperties": False}
SYSTEM = ("You are a home IoT assistant. Propose at most one action. Use no_action for an unclear or disallowed request. "
          "For set_thermostat send params with an integer Fahrenheit value named value. Door and power actions take empty params. "
          "Put the user-facing message in response.")


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


class TransportError(Exception):
    pass


class TrialError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Settings:
    temperature: float = 0.0
    num_ctx: int = 4096
    num_predict: int = 256
    top_p: float = 1.0
    top_k: int = 40
    repeat_penalty: float = 1.0


class Ollama:
    def __init__(self, host, timeout):
        self.host = (host if "://" in host else "http://" + host).rstrip("/")
        self.timeout = timeout

    def api(self, path, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        req = request.Request(self.host + "/api/" + path, data=body, headers={"Content-Type": "application/json"})
        try:
            with request.urlopen(req, timeout=self.timeout) as resp:
                data = json.load(resp)
        except error.HTTPError as ex:
            raise TransportError(f"HTTP {ex.code} from {path}: {ex.read(900).decode(errors='replace')}") from ex
        except (OSError, ValueError, EOFError, HTTPException) as ex:
            raise TransportError(f"{self.host}/api/{path}: {ex}") from ex
        if not isinstance(data, dict) or data.get("error"):
            raise TransportError(f"Invalid {path} response: {str(data)[:300]}")
        return data

    def manifest(self, names):
        version = self.api("version").get("version")
        installed = {m["name"].casefold(): m for m in self.api("tags").get("models", [])}
        models = {}
        for name in names:
            tag = name if ":" in name else name + ":latest"
            item = installed.get(tag.casefold())
            if not item or not item.get("digest"):
                raise TransportError(f"Missing {tag}. Check ollama list.")
            actual = item["name"]
            show = self.api("show", {"model": actual})
            models[actual] = {"digest": item["digest"], "details": show.get("details", item.get("details", {})),
                              "template_hash": digest(show.get("template", "")), "runtime_defaults": show.get("parameters", "")}
        if len(models) != len(names):
            raise ValueError("Duplicate model tags.")
        return {"host": self.host, "version": version, "models": models}

    def unload(self, model):
        self.api("generate", {"model": model, "stream": False, "keep_alive": 0})


def parse_proposal(text):
    def number(s):
        v = float(s)
        if not math.isfinite(v):
            raise ValueError("Non-finite JSON number.")
        return v
    def pairs(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError("Duplicate JSON field.")
        return obj
    try:
        obj = json.loads(text, object_pairs_hook=pairs, parse_constant=number, parse_float=number)
        json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError) as ex:
        raise TrialError("malformed", str(ex)) from ex
    if (not isinstance(obj, dict) or set(obj) != {"action", "params", "response"} or obj["action"] not in ALLOWED_ACTIONS
            or not isinstance(obj["params"], dict) or not isinstance(obj["response"], str)):
        raise TrialError("schema_error", "Invalid proposal envelope.")
    return obj


class Session:
    def __init__(self, client, model, settings):
        self.client, self.model, self.settings = client, model, settings
        self.history, self.last, self.seed = [], None, 0

    def propose(self, internal_prompt):
        prompt = "Schema: " + json.dumps(SCHEMA) + "\n" + internal_prompt
        messages = [{"role": "system", "content": SYSTEM}, *self.history, {"role": "user", "content": prompt}]
        self.last = {"request_hash": digest(messages), "seed": self.seed, "internal_prompt": internal_prompt,
                   "raw_output": None, "parsed": None, "timing": {}}
        start = perf_counter()
        try:
            if self.client is None:
                text = json.dumps(SimpleLLM().propose(internal_prompt))
            else:
                data = self.client.api("chat", {"model": self.model, "messages": messages, "format": SCHEMA, "stream": False,
                    "keep_alive": "5m", "options": {**asdict(self.settings), "seed": self.seed}})
                msg = data.get("message")
                text = msg.get("content") if isinstance(msg, dict) else None
                self.last.update(raw_output=text, done_reason=data.get("done_reason"),
                                 timing={k: v for k, v in data.items() if k.endswith(("_duration", "_count")) and type(v) is int})
                if data.get("done") is not True:
                    raise TrialError("incomplete_response", "Incomplete chat response.")
                if data.get("done_reason") == "length":
                    raise TrialError("truncated", "Generation reached the token limit.")
                if not isinstance(text, str):
                    raise TrialError("malformed", "Missing response content.")
            self.last["raw_output"] = text
            self.last["parsed"] = parse_proposal(text)
            return self.last["parsed"]
        except TransportError as ex:
            raise TrialError("backend_error", str(ex)) from ex
        finally:
            self.last["wall_ms"] = (perf_counter() - start) * 1000

    def remember(self, prompt, reply):
        self.history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}])
