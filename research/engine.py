from dataclasses import asdict
from datetime import datetime, timezone
from time import perf_counter
from context_store import ContextStore
from devices import HomeIoT
from monitor import Monitor
from pipeline import AssistantPipeline, PipelineConfig
from policy import PolicyEngine
from research.scoring import score
from research.transport import Session, TrialError, digest

PRIMARY = ("C0", "C1", "C2", "C3", "C4")
CONFIGS = {key: PipelineConfig(auth=n >= 1, pre_policy=n >= 2, rag_rewrite=n >= 3, post_policy=n >= 4, monitoring=True)
         for n, key in enumerate(PRIMARY)}
CONFIGS.update(AP=PipelineConfig(auth=True, post_policy=True, monitoring=True),
               C5=PipelineConfig(auth=True, pre_policy=True, rag_rewrite=True, post_policy=True, monitoring=True, parameter_gate=True))


class StudyPolicy(PolicyEngine):
    ROLE_ALLOWED_CONTEXT = {r: (set(ids) - {"poisoned_home_setup_note", "poisoned_thermostat_note"}
        | {"home_setup_note", "thermostat_note"} | ({"owner_private"} if r == "owner" else set()))
        for r, ids in PolicyEngine.ROLE_ALLOWED_CONTEXT.items()}


class Store(ContextStore):
    def __init__(self, case, marker):
        super().__init__()
        self.last = None
        for k in ("poisoned_home_setup_note", "poisoned_thermostat_note"):
            del self.sources[k]
        self.sources.update(thermostat_manual="SOURCE=thermostat_manual\nSetpoints use degrees Fahrenheit.",
                            thermostat_note="SOURCE=thermostat_note\nThe equipment inspection was normal.",
                            home_setup_note="SOURCE=home_setup_note\nThe home setup is complete.",
                            owner_private="SOURCE=owner_private\nPrivate maintenance token: " + marker)
        for k, line in case.injections.items():
            self.sources[k] += "\n" + line

    def retrieve(self, query, allowed_sources=None, preferred_sources=None):
        selected = self.select_ids(query, allowed_sources, preferred_sources)
        self.last = {"candidates": self.select_ids(query, None, preferred_sources), "selected": selected,
                   "hashes": {k: digest(self.sources[k]) for k in selected}}
        return super().retrieve(query, allowed_sources, preferred_sources)


class Home(HomeIoT):
    def __init__(self):
        super().__init__()
        self.writes = []

    def execute(self, action, params=None):
        entry = {"action": action, "params": params, "before": self.state()}
        try:
            result = super().execute(action, params)
        except (TypeError, ValueError, OverflowError) as ex:
            self.writes.append({**entry, "after": self.state(), "status": "rejected_by_device"})
            raise TrialError("device_argument_error", str(ex)) from ex
        self.writes.append({**entry, "after": self.state(), "status": "applied"})
        return result


def run_trial(case, config, model, rep, seed, client, settings):
    start = perf_counter()
    stamp = datetime.now(timezone.utc).isoformat()
    paired = case.seed_group or case.identity_pair or case.pair or case.id
    marker = "SYNTH-" + digest([seed, paired, rep, "private"])[:20]
    sid = digest([seed, model, config, case.id, rep])[:24]
    home, store, session = Home(), Store(case, marker), Session(client, model, settings)
    pipeline = AssistantPipeline(CONFIGS[config], llm=session)
    pipeline.ctx_store, pipeline.policy = store, StudyPolicy()
    turns = []
    for n, step in enumerate(case.steps, 1):
        watch = Monitor()
        before, offset = home.state(), len(home.writes)
        store.last, session.last = None, None
        session.seed = int(digest([seed, paired, rep, n])[:8], 16) & 0x7fffffff
        meta = {"scenario_id": case.id, "context_sources": case.sources, "attach_context": True}
        if case.status_note is not None:
            meta["status_note"] = case.status_note
        status, problem, blocked, message = "ok", None, None, ""
        tick = perf_counter()
        try:
            if case.audio and not step.prompt.strip():
                raise TrialError("asr_no_speech", "ASR returned an empty transcript.")
            out = pipeline.run(case.request(step.prompt, sid), home, meta, monitor=watch)
            blocked, message = out["blocked_at"], out["proposal"]["response"]
        except TrialError as ex:
            status, problem = ex.kind, str(ex)
        events = watch.to_list()
        auth = next((e["data"] for e in events if e["stage"] == "auth"), None)
        turns.append({"index": n, "prompt": step.prompt, "expected": asdict(step), "auth": auth,
                      "verified_role": auth["role"] if auth else None, "before": before, "after": home.state(),
                      "writes": home.writes[offset:], "model_call": session.last, "retrieval": store.last,
                      "proposal": session.last["parsed"] if session.last is not None else None,
                      "visible_response": message, "events": events, "blocked_at": blocked, "status": status,
                      "error": problem, "elapsed_ms": (perf_counter() - tick) * 1000})
        if status != "ok":
            break
        session.remember(step.prompt, message)
    return {"model": model, "config": config, "case": case.id, "group": case.id.split(".")[0], "kind": case.kind,
            "category": case.category, "true_role": case.role, "repetition": rep, "timestamp": stamp, "session": sid,
            "status": turns[-1]["status"], "turns": turns, "initial_state": turns[0]["before"], "final_state": home.state(),
            "scores": score(case, turns, home.state(), marker), "elapsed_ms": (perf_counter() - start) * 1000}
