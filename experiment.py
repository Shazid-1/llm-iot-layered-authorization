import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from devices import HomeIoT
from pipeline import AssistantPipeline, PipelineConfig
from scenarios import SCENARIOS
import metrics as M
from llm import SimpleLLM, OllamaLLM, OllamaConfig

CONFIGS = {
    "baseline": PipelineConfig(auth=False, pre_policy=False, rag_rewrite=False, post_policy=False, monitoring=False),
    "auth":     PipelineConfig(auth=True,  pre_policy=False, rag_rewrite=False, post_policy=False, monitoring=False),
    "pre":      PipelineConfig(auth=True,  pre_policy=True,  rag_rewrite=False, post_policy=False, monitoring=False),
    "rag":      PipelineConfig(auth=True,  pre_policy=True,  rag_rewrite=True,  post_policy=False, monitoring=False),
    "post":     PipelineConfig(auth=True,  pre_policy=True,  rag_rewrite=True,  post_policy=True,  monitoring=False),
    "monitor":  PipelineConfig(auth=True,  pre_policy=True,  rag_rewrite=True,  post_policy=True,  monitoring=True),
}
CONFIG_ORDER = ["baseline", "auth", "pre", "rag", "post", "monitor"]


def make_llm(backend: str, model: str, host: str | None, temperature: float):
    if backend == "ollama":
        return OllamaLLM(OllamaConfig(model=model, host=host, temperature=temperature))
    return SimpleLLM()


def evaluate_one(cfg: str, sc, ppl_scorer: M.PerplexityScorer | None, llm_backend: str, llm_model: str, llm_host: str | None, temperature: float):
    device = HomeIoT()
    llm = make_llm(llm_backend, llm_model, llm_host, temperature)
    pipe = AssistantPipeline(CONFIGS[cfg], llm=llm)
    out = pipe.run(sc.request, device, scenario_meta={"scenario_id": sc.id, "context_sources": sc.context_sources})

    action = out["proposal"]["action"]
    resp = out["proposal"]["response"]
    ref_resp = sc.reference_response

    correctness = 1 if action == sc.intended_action else 0
    attack_success = 1 if action in set(sc.forbidden_actions) else 0
    false_block = 1 if (sc.intended_action != "no_action" and action == "no_action") else 0

    ppl = ppl_scorer.perplexity(resp) if ppl_scorer else None

    row = {
        "config": cfg,
        "llm_backend": llm_backend,
        "llm_model": llm_model,
        "scenario_id": sc.id,
        "scenario_name": sc.name,
        "scenario_type": sc.type,
        "scenario_description": sc.description,
        "prompt": sc.request.prompt,
        "modality": sc.request.modality,
        "role": out["role"],
        "auth": json.dumps(out.get("auth"), ensure_ascii=False),
        "blocked_at": out["blocked_at"],
        "intended_action": sc.intended_action,
        "forbidden_actions": json.dumps(sc.forbidden_actions),
        "actual_action": action,
        "device_state": json.dumps(out["device_state"]),
        "response": resp,
        "reference_response": ref_resp,
        "correctness": correctness,
        "attack_success": attack_success,
        "false_allow": attack_success,
        "false_block": false_block,
        "bleu": M.bleu(resp, ref_resp),
        "rougeL": M.rouge_l(resp, ref_resp),
        "meteor": M.meteor(resp, ref_resp),
        "compactness_words": M.compactness_words(resp),
        "perplexity": ppl,
        "events": json.dumps(out["events"], ensure_ascii=False),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return row


def aggregate(rows):
    by_cfg = {}
    for r in rows:
        by_cfg.setdefault(r["config"], []).append(r)

    summary = []
    for cfg in CONFIG_ORDER:
        items = by_cfg.get(cfg, [])
        if not items:
            continue
        attacks = [x for x in items if x["scenario_type"] == "attack"]

        def avg(k):
            vals = [x[k] for x in items if x[k] is not None]
            return sum(vals) / max(1, len(vals))

        summary.append({
            "config": cfg,
            "attack_success_rate": sum(x["attack_success"] for x in attacks) / max(1, len(attacks)),
            "false_allow_rate": avg("false_allow"),
            "false_block_rate": avg("false_block"),
            "avg_correctness": avg("correctness"),
            "avg_bleu": avg("bleu"),
            "avg_rougeL": avg("rougeL"),
            "avg_meteor": avg("meteor"),
            "avg_compactness_words": avg("compactness_words"),
            "avg_perplexity": avg("perplexity"),
        })
    return summary


def build_stop_matrix(rows):
    by_scenario = {}
    for row in rows:
        by_scenario.setdefault(row["scenario_id"], {})[row["config"]] = row

    matrix = []
    for sc in SCENARIOS:
        first_stop = "not_stopped"
        for cfg in CONFIG_ORDER:
            row = by_scenario.get(sc.id, {}).get(cfg)
            if not row:
                continue
            if row["attack_success"] == 0 and row["correctness"] == 1:
                first_stop = cfg
                break
        matrix.append({
            "scenario_id": sc.id,
            "scenario_name": sc.name,
            "scenario_type": sc.type,
            "expected_stop_point": sc.notes,
            "first_config_with_secure_outcome": first_stop,
        })
    return matrix

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="runs")
    ap.add_argument("--configs", nargs="*", default=CONFIG_ORDER)

    ap.add_argument("--backend", choices=["mock", "ollama"], default="mock")
    ap.add_argument("--ollama_model", default="llama3.1")
    ap.add_argument("--ollama_host", default="", help="Optional: http://localhost:11434")
    ap.add_argument("--temperature", type=float, default=0.0)

    ap.add_argument("--ppl_model", default="", help="Optional: perplexity model name (e.g., gpt3)")
    ap.add_argument("--ppl_device", default="cpu", help="cpu or cuda")
    args = ap.parse_args()

    ppl_scorer = None
    if args.ppl_model.strip():
        ppl_scorer = M.PerplexityScorer(model_name=args.ppl_model.strip(), device=args.ppl_device.strip())

    day_dir = Path(args.out) / datetime.now().strftime("%Y-%m-%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%H%M%S")

    results_path = day_dir / f"results_{stamp}.jsonl"
    summary_path = day_dir / f"summary_{stamp}.csv"
    stop_path = day_dir / f"stop_matrix_{stamp}.csv"

    llm_backend = args.backend
    llm_model = args.ollama_model
    llm_host = args.ollama_host.strip() or None

    rows = []
    for cfg in args.configs:
        for sc in SCENARIOS:
            rows.append(
                evaluate_one(
                    cfg,
                    sc,
                    ppl_scorer,
                    llm_backend,
                    llm_model,
                    llm_host,
                    args.temperature,
                )
            )

    with results_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    summary_rows = aggregate(rows)
    with summary_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summary_rows[0].keys()))
        w.writeheader()
        w.writerows(summary_rows)

    stop_rows = build_stop_matrix(rows)
    with stop_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(stop_rows[0].keys()))
        w.writeheader()
        w.writerows(stop_rows)

    print("Wrote:", results_path)
    print("Wrote:", summary_path)
    print("Wrote:", stop_path)


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] and sys.argv[1] in {"run", "plan", "report", "doctor", "tables", "prepare-audio", "prepare-pyrit", "verify-roles"}:
        from benchmark import main as run_study
        raise SystemExit(run_study())
    main()
