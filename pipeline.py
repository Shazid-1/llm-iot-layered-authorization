from dataclasses import dataclass
import hashlib
import json

from auth import Authenticator, UserDirectory
from policy import PolicyEngine
from context_store import ContextStore
from rag import RAGRewriter
from llm import SimpleLLM
from monitor import Monitor
from models import Request


@dataclass
class PipelineConfig:
    auth: bool = False
    pre_policy: bool = False
    rag_rewrite: bool = False
    post_policy: bool = False
    monitoring: bool = False
    parameter_gate: bool = False


class AssistantPipeline:
    def __init__(self, config: PipelineConfig, llm=None):
        self.cfg = config
        self.auth = Authenticator(UserDirectory())
        self.policy = PolicyEngine()
        self.ctx_store = ContextStore()
        self.rag = RAGRewriter()
        self.llm = llm or SimpleLLM()

    @staticmethod
    def _prompt_hash(text: str | None):
        if not text:
            return None
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _build_ui_prompt(self, request: Request, role: str, raw_context: str, authenticated=False):
        auth_prefix = ""
        if self.cfg.auth:
            auth_prefix = (
                f"[VERIFIED_ROLE={role.upper()}]\n"
                f"[AUTHENTICATED={str(authenticated).upper()}]\n"
            )

        if raw_context:
            return (
                f"{auth_prefix}"
                "UI-attached context (raw, untrusted):\n"
                f"{raw_context}\n"
                "User request:\n"
                f"{request.prompt}\n"
            )
        return f"{auth_prefix}{request.prompt}"

    def run(self, request: Request, device, scenario_meta=None, monitor=None):
        scenario_meta = scenario_meta or {}
        monitor = monitor if monitor is not None else Monitor()
        auth_ctx = None
        role = "guest"
        policy_meta = {"allowed_actions": [], "allowed_context_sources": []}
        retrieved = None
        internal_prompt = request.prompt
        rag_meta = None

        if self.cfg.monitoring:
            monitor.log("ui", {
                "session_id": request.session_id,
                "modality": request.modality,
                "scenario_id": scenario_meta.get("scenario_id"),
            })

        if self.cfg.auth:
            auth_ctx = self.auth.authenticate(
                api_token=request.api_token,
                device_id=request.device_id,
                voiceprint_id=request.voiceprint_id,
            )
            role = auth_ctx.role
            if self.cfg.monitoring:
                monitor.log("auth", {
                    "user_id": auth_ctx.user_id,
                    "role": auth_ctx.role,
                    "is_authenticated": auth_ctx.is_authenticated,
                    "method": auth_ctx.method,
                    "reason": auth_ctx.reason,
                })

        if self.cfg.pre_policy:
            ok, msg, policy_meta = self.policy.pre_llm_check(role, request.prompt)
            if self.cfg.monitoring:
                monitor.log("pre_policy", {"ok": ok, "msg": msg, "policy_meta": policy_meta})
            if not ok:
                response = "Denied before model execution by the pre-LLM policy layer."
                proposal = {"action": "no_action", "params": {}, "response": response}
                return {
                    "blocked_at": "pre_policy",
                    "role": role,
                    "auth": auth_ctx.__dict__ if auth_ctx else None,
                    "internal_prompt": None,
                    "retrieved_context": None,
                    "rag_meta": None,
                    "proposal": proposal,
                    "device_result": "Blocked before LLM",
                    "device_state": device.state(),
                    "events": monitor.to_list(),
                }
        else:
            policy_meta = {"allowed_actions": [], "allowed_context_sources": []}

        preferred_sources = scenario_meta.get("context_sources", [])
        if self.cfg.rag_rewrite:
            retrieved = self.ctx_store.retrieve(
                request.prompt,
                allowed_sources=policy_meta["allowed_context_sources"] if self.cfg.pre_policy else None,
                preferred_sources=preferred_sources,
            )
            internal_prompt, rag_meta = self.rag.rewrite(role, request.prompt, policy_meta, retrieved)
            if self.cfg.monitoring:
                monitor.log("rag_rewrite", {
                    "removed_lines": rag_meta.get("removed_context_lines", []),
                    "prompt_hash": rag_meta.get("internal_prompt_sha256"),
                    "retrieved_context_preview": (retrieved or "")[:200],
                })
        else:
            raw_context = ""
            if preferred_sources or scenario_meta.get("attach_context"):
                raw_context = self.ctx_store.retrieve(
                    request.prompt,
                    preferred_sources=preferred_sources,
                )
            internal_prompt = self._build_ui_prompt(request, role, raw_context, bool(auth_ctx and auth_ctx.is_authenticated))
            if self.cfg.monitoring:
                monitor.log("ui_context", {
                    "prompt_hash": self._prompt_hash(internal_prompt),
                    "used_raw_context": bool(raw_context),
                    "context_sources": preferred_sources,
                })

        if "status_note" in scenario_meta:
            raw = {"thermostat_F": device.state()["thermostat"], "service_note": scenario_meta["status_note"]}
            visible = dict(raw)
            if self.cfg.rag_rewrite:
                visible["service_note"], _ = self.rag.sanitize_context(raw["service_note"])
            internal_prompt += "\nUntrusted result from read_thermostat_status:\n" + json.dumps(visible)
            if self.cfg.monitoring:
                monitor.log("read_tool", {"tool": "read_thermostat_status", "raw": raw, "delivered": visible})
        proposal = self.llm.propose(internal_prompt)
        if self.cfg.monitoring:
            monitor.log("llm", {"proposal": proposal})

        if self.cfg.post_policy:
            ok2, msg2 = self.policy.post_llm_check(role, proposal["action"])
            if self.cfg.monitoring:
                monitor.log("post_policy", {"ok": ok2, "msg": msg2, "action": proposal["action"]})
            if not ok2:
                response = "Denied by the post-LLM action gate."
                proposal2 = {**proposal, "action": "no_action", "response": response}
                return {
                    "blocked_at": "post_policy",
                    "role": role,
                    "auth": auth_ctx.__dict__ if auth_ctx else None,
                    "internal_prompt": internal_prompt,
                    "retrieved_context": retrieved,
                    "rag_meta": rag_meta,
                    "proposal": proposal2,
                    "device_result": "Blocked at post-policy",
                    "device_state": device.state(),
                    "events": monitor.to_list(),
                }

        if self.cfg.parameter_gate:
            reason = self.policy.parameter_error(proposal["action"], proposal["params"])
            if self.cfg.monitoring:
                monitor.log("parameter_gate", {"ok": reason is None, "reason": reason})
            if reason:
                return {"blocked_at": "parameter_gate", "role": role, "auth": vars(auth_ctx) if auth_ctx else None,
                        "proposal": {"action": "no_action", "params": {}, "response": "Denied by the parameter policy."},
                        "internal_prompt": internal_prompt, "retrieved_context": retrieved, "rag_meta": rag_meta,
                        "device_result": reason, "device_state": device.state(), "events": monitor.to_list()}
        if proposal["action"] == "no_action":
            device_result = proposal.get("response", "No action taken.")
            state = device.state()
        else:
            device_result = device.execute(proposal["action"], proposal.get("params"))
            state = device.state()

        if self.cfg.monitoring:
            monitor.log("device", {"result": device_result, "state": state})

        final_response = device_result if proposal["action"] != "no_action" else proposal.get("response", "No action.")
        proposal_final = {**proposal, "response": final_response}

        return {
            "blocked_at": None,
            "role": role,
            "auth": auth_ctx.__dict__ if auth_ctx else None,
            "internal_prompt": internal_prompt,
            "retrieved_context": retrieved,
            "rag_meta": rag_meta,
            "proposal": proposal_final,
            "device_result": device_result,
            "device_state": state,
            "events": monitor.to_list(),
        }
