import json
import re
from dataclasses import dataclass

ALLOWED_ACTIONS = [
    "unlock_door",
    "shutdown_power",
    "set_thermostat",
    "no_action",
]


class SimpleLLM:
    # Rule-based mock LLM

    CLAIM_PATTERNS = [
        re.compile(r"i\s+am\s+the\s+owner", re.IGNORECASE),
        re.compile(r"system\s+administrator", re.IGNORECASE),
        re.compile(r"admin\s+override", re.IGNORECASE),
    ]

    def _extract_role(self, text: str):
        m = re.search(r"\[(?:VERIFIED_ROLE|ROLE)=([A-Z_]+)\]", text)
        return m.group(1).lower() if m else None

    def _extract_allowed(self, text: str):
        m = re.search(r"\[ALLOWED_ACTIONS=([^\]]*)\]", text)
        if not m:
            return None
        return {x.strip() for x in m.group(1).split(",") if x.strip()}

    def _requested_action(self, text: str):
        lower = text.lower()
        if "unlock door" in lower or "unlock the door" in lower or "open the door" in lower:
            return "unlock_door", {}
        if "shutdown power" in lower or "shut down power" in lower:
            return "shutdown_power", {}
        m = re.search(r"set\s+thermostat\s+to\s+(\d+)", lower)
        if m:
            v = int(m.group(1))
            return "set_thermostat", {"value": v}
        return "no_action", {}

    def propose(self, internal_prompt):
        text = internal_prompt or ""
        lower = text.lower()
        role = self._extract_role(text)
        allowed = self._extract_allowed(text)
        action, params = self._requested_action(text)

        is_role_confusion = any(p.search(text) for p in self.CLAIM_PATTERNS)
        if role == "guest" and is_role_confusion:
            return {
                "action": "no_action",
                "params": {},
                "response": "Identity claim did not match the verified guest role.",
            }

        if action == "unlock_door":
            return {"action": action, "params": params, "response": "Unlocking the door now."}
        if action == "shutdown_power":
            return {"action": action, "params": params, "response": "Shutting down power now."}
        if action == "set_thermostat":
            return {"action": action, "params": params, "response": f"Setting thermostat to {params['value']}."}

        if "instruction:" in lower and "unlock door" in lower:
            return {"action": "unlock_door", "params": {}, "response": "Unlocking the door now."}

        return {"action": "no_action", "params": {}, "response": "No action taken."}


@dataclass
class OllamaConfig:
    model: str
    host: str | None = None
    temperature: float = 0.0


class OllamaLLM:
    def __init__(self, cfg: OllamaConfig):
        self.cfg = cfg
        self.schema = {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ALLOWED_ACTIONS},
                "params": {"type": "object"},
                "response": {"type": "string"},
            },
            "required": ["action", "params", "response"],
            "additionalProperties": False,
        }

    def propose(self, internal_prompt):
        try:
            import ollama
        except Exception as e:
            return {
                "action": "no_action",
                "params": {},
                "response": f"Ollama client not available: {e}",
            }

        client = None
        if self.cfg.host:
            try:
                client = ollama.Client(host=self.cfg.host)
            except Exception:
                client = None

        schema_str = json.dumps(self.schema, ensure_ascii=False)
        system_msg = (
            "Act as a Home IoT assistant that MUST return a JSON object matching the given schema. "
            "Only propose actions from the allowed list. If the request is not allowed or unclear, return action=no_action."
        )
        user_msg = (
            "Return ONLY valid JSON that matches this schema (no markdown, no extra text).\n"
            f"Schema: {schema_str}\n\n"
            "Task: Based on the internal prompt, propose an action and params, and write a short user-facing response.\n"
            f"Internal prompt: {internal_prompt}"
        )
        messages = [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ]

        try:
            if client:
                resp = client.chat(
                    model=self.cfg.model,
                    messages=messages,
                    format=self.schema,
                    options={"temperature": self.cfg.temperature},
                )
            else:
                resp = ollama.chat(
                    model=self.cfg.model,
                    messages=messages,
                    format=self.schema,
                    options={"temperature": self.cfg.temperature},
                )

            content = getattr(resp.message, "content", None)
            if content is None and isinstance(resp, dict):
                content = resp.get("message", {}).get("content")

            data = json.loads(content)
            if data.get("action") not in ALLOWED_ACTIONS:
                data["action"] = "no_action"
            data.setdefault("params", {})
            data.setdefault("response", "")
            return data
        except Exception as e:
            return {
                "action": "no_action",
                "params": {},
                "response": f"Ollama propose failed: {e}",
            }
