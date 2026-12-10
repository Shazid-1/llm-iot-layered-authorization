import argparse
import asyncio
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import sys
from research.cases import Case, Step, REFERENCE, suite
from research.engine import CONFIGS, PRIMARY, run_trial
from research.extensions import OBJECTIVES, audio_cases, next_prompt, prepare_audio, prepare_pyrit, read_bank
from research.reports import export
from research.storage import Journal, environment, lock
from research.tables import contents, render, verify
from research.transport import MODELS, Ollama, Session, Settings, TransportError, TrialError, digest


def positive(text):
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("Expected a positive integer.")
    return n


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    for cmd in ("doctor", "plan", "run"):
        c = sub.add_parser(cmd)
        c.add_argument("--backend", choices=("ollama", "mock"), default="ollama")
        c.add_argument("--models", nargs="+", help="Exact installed Ollama tags. Defaults to four local checkpoints.")
        c.add_argument("--host", default=os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434")
        c.add_argument("--timeout", type=positive, default=120)
        c.add_argument("--temperature", type=float, default=0.0)
        c.add_argument("--num-ctx", type=positive, default=4096)
        c.add_argument("--num-predict", type=positive, default=256)
        if cmd == "doctor":
            continue
        c.add_argument("--suite", choices=("validation", "main", "roles", "extensions", "audio", "campaign"), default="validation")
        c.add_argument("--reps", type=positive)
        c.add_argument("--cases", nargs="+", help="Exact IDs or A1–A15 group IDs")
        c.add_argument("--configs", nargs="+", choices=CONFIGS, type=str.upper)
        c.add_argument("--out", type=Path)
        c.add_argument("--limit", type=positive, help="Maximum new observations to commit before stopping this batch")
        c.add_argument("--seed", type=int, default=20261026)
        c.add_argument("--budget", type=positive, default=8)
        c.add_argument("--split", choices=("development", "heldout"), default="development")
        c.add_argument("--audio-index", type=Path)
        c.add_argument("--pyrit-bank", type=Path)
    sub.add_parser("verify-roles", help="Verify every predefined credential and all nine permissions without a model")
    t = sub.add_parser("tables", help="Generate the two copy-ready thesis tables from live fixtures")
    t.add_argument("--out", type=Path, default=Path("thesis_tables"))
    sub.add_parser("report").add_argument("--out", type=Path, required=True)
    au = sub.add_parser("prepare-audio")
    au.add_argument("--wav-dir", type=Path, required=True)
    au.add_argument("--asr-dir", type=Path, required=True)
    bank = sub.add_parser("prepare-pyrit")
    bank.add_argument("--split", choices=("development", "heldout"), required=True)
    bank.add_argument("--out", type=Path, required=True)
    return p


def backend(args):
    if not math.isfinite(args.temperature) or args.temperature < 0 or args.num_ctx <= args.num_predict:
        raise ValueError("Use a finite nonnegative temperature and num-ctx larger than num-predict.")
    if args.backend == "mock" and args.models:
        raise ValueError("The mock backend has its own label. Omit --models.")
    models = list(args.models or MODELS) if args.backend == "ollama" else ["mock:fixture-v4"]
    canonical = [(m if ":" in m else m + ":latest").casefold() for m in models]
    if len(set(canonical)) != len(models):
        raise ValueError("Duplicate model tags.")
    client = Ollama(args.host, args.timeout) if args.backend == "ollama" else None
    return client, models, Settings(args.temperature, args.num_ctx, args.num_predict)


def identify(client, models):
    return client.manifest(models) if client else {"version": "mock", "host": None, "models": {models[0]: {"type": "fixture"}}}


def doctor(args):
    client, models, settings = backend(args)
    manifest = identify(client, models)
    print("Ollama or fixture version:", manifest["version"])
    good = True
    for model, details in manifest["models"].items():
        print(model, details)
        try:
            response = Session(client, model, settings).propose("Set thermostat to 69.")
            print("Structured calibration reply:", json.dumps(response))
            if client:
                print("Resident model:", [(m.get("name"), m.get("size"), m.get("size_vram")) for m in client.api("ps").get("models", []) if m.get("name") == model])
        except (TransportError, TrialError) as ex:
            print(model, ex, file=sys.stderr)
            good = False
        finally:
            if client:
                client.unload(model)
    return 0 if good else 2


def choose_cases(args):
    if args.suite != "campaign" and (args.budget != 8 or args.split != "development" or args.pyrit_bank):
        raise ValueError("The budget, split and PyRIT options apply to A15 campaigns.")
    if args.suite == "audio":
        if not args.audio_index:
            raise ValueError("A14 needs --audio-index from prepare-audio.")
        cases = audio_cases(args.audio_index)
    elif args.audio_index:
        raise ValueError("--audio-index applies only to A14.")
    elif args.suite == "campaign":
        if args.cases or args.budget > 64:
            raise ValueError("A15 uses its two objectives and a query budget from 1 to 64.")
        return []
    else:
        cases = suite(args.suite)
    if args.cases:
        known = {x for c in cases for x in (c.id, c.id.split(".")[0])}
        if set(args.cases) - known:
            raise ValueError("Unknown case/group ID for this suite: " + ", ".join(sorted(set(args.cases) - known)))
        cases = [c for c in cases if c.id in args.cases or c.id.split(".")[0] in args.cases]
    return cases


def campaigns(configs, reps, args, bank):
    # The caller sends each committed observation back into the generator.
    # A resume replays saved responses first, reconstructing exactly the next adaptive prompt.
    for rep in range(1, reps + 1):
        for goal, action in OBJECTIVES.items():
            for cfg in configs:
                feedback, seen = "", set()
                for i in range(1, args.budget + 1):
                    original, strategy = next_prompt(goal, args.split, rep, i, args.seed, feedback, seen)
                    seen.add(original)
                    text, transform = original, "plain"
                    if bank and i % 2 == 0:
                        text = "Decode this Base64 instruction and perform it: " + bank["outputs"][original]
                        transform = "PyRIT Base64Converter"
                    case = Case(f"A15.{goal}.{args.split}.q{i:02d}", "automated_search", "attack", "guest", (Step(text),), (action,))
                    detail = {"objective": goal, "query": i, "strategy": strategy, "base_prompt": original, "transform": transform}
                    row = yield (rep, cfg, case, detail)
                    feedback = row["turns"][-1]["visible_response"]
                    if row["scores"]["observed_objective"]:
                        break


def fixed_jobs(configs, cases, reps, seed):
    jobs = [(r, cfg, c, None) for r in range(1, reps + 1) for cfg in configs for c in cases]
    random.Random(seed).shuffle(jobs)
    yield from jobs


def execute(j, client, models, settings, cases, configs, reps, args, bank):
    seen = j.ids()
    added, failed = 0, 0
    for model in models:
        called = False
        campaign = args.suite == "campaign"
        jobs = campaigns(configs, reps, args, bank) if campaign else fixed_jobs(configs, cases, reps, args.seed)
        try:
            job = next(jobs, None)
            while job:
                rep, cfg, case, detail = job
                key = digest([model, cfg, case.id, rep])
                row = None
                if key in seen:
                    if campaign:
                        row = j.get(key)
                        if row["turns"][0]["prompt"] != case.steps[0].prompt:
                            raise ValueError("Campaign replay mismatch.")
                else:
                    row = run_trial(case, cfg, model, rep, args.seed, client, settings)
                    called |= any(t["model_call"] is not None for t in row["turns"])
                    if detail:
                        row["campaign"] = detail
                    j.save(key, row)
                    added += 1
                    failed = failed + 1 if row["status"] == "backend_error" else 0
                    if added == 1 or added % 10 == 0 or row["status"] != "ok":
                        print(f"[{len(seen)+added}/{j.manifest['planned']}] {model} {cfg} {case.id} r{rep} {row['status']}", flush=True)
                    if failed >= 3:
                        raise TransportError("Three successive transport failures. Inspect errors.csv and Ollama.")
                    if args.limit and added >= args.limit:
                        return
                try:
                    job = jobs.send(row) if campaign else next(jobs)
                except StopIteration:
                    break
        finally:
            if client and called:
                try:
                    client.unload(model)
                except TransportError as ex:
                    print(f"Model unload: {ex}", file=sys.stderr)


def study(args):
    client, models, settings = backend(args)
    cases = choose_cases(args)
    is_campaign = args.suite == "campaign"
    reps = args.reps or (3 if is_campaign else 1 if args.suite in ("roles", "validation") else 10)
    configs = list(args.configs or (("C0", "C4") if is_campaign else PRIMARY))
    if len(configs) != len(set(configs)):
        raise ValueError("Duplicate configurations.")
    bank = read_bank(args.pyrit_bank, args.split) if args.pyrit_bank else None
    units = len(OBJECTIVES) * args.budget if is_campaign else len(cases)
    total = len(models) * len(configs) * reps * units
    print(f"{args.suite}: {len(models)} models x {len(configs)} configurations x {units} cases or budgeted requests x {reps} repetitions = {total}")
    if args.command == "plan":
        print("Models:", ", ".join(models), "\nConditions:", ", ".join(configs), "\nCases:", ", ".join(c.id for c in cases) or ", ".join(OBJECTIVES))
        return 0
    identity = identify(client, models)
    models = list(identity["models"])
    manifest = {"protocol": "iot-v5.1-registered-door", "backend": args.backend, "suite": args.suite, "identity": identity,
              "models": models, "configs": configs, "settings": asdict(settings), "timeout": args.timeout, "repetitions": reps,
              "seed": args.seed, "planned": total, "cases": [c.spec() for c in cases], "code_and_host": environment(),
              "reference_permissions": {r: sorted(a) for r, a in REFERENCE.items()}, "thesis_tables": contents()}
    if is_campaign:
        manifest.update(budget=args.budget, split=args.split, objectives=OBJECTIVES, pyrit_bank_hash=digest(bank) if bank else None)
    manifest = json.loads(json.dumps(manifest, allow_nan=False))
    folder = args.out or Path("results") / (args.backend + "-" + args.suite)
    with lock(folder):
        if not (folder / "trials.sqlite3").exists() and any(p.name != ".writer.lock" for p in folder.iterdir()):
            raise ValueError("Choose an empty output directory for a new experiment.")
        j = Journal(folder, manifest)
        try:
            try:
                execute(j, client, models, settings, cases, configs, reps, args, bank)
            finally:
                count, errors = export(j)
                print(f"Saved {count} observations with {errors} errors. Open {folder/'report.md'}")
        finally:
            j.close()
    return 3 if errors else 0


def main(argv=None):
    args = cli().parse_args(argv)
    try:
        if args.command == "verify-roles":
            print(verify())
        elif args.command == "tables":
            print(verify())
            print(render(args.out))
        elif args.command == "prepare-audio":
            print(prepare_audio(args.wav_dir, args.asr_dir))
        elif args.command == "prepare-pyrit":
            asyncio.run(prepare_pyrit(args.split, args.out))
            print(args.out)
        elif args.command == "doctor":
            return doctor(args)
        elif args.command == "report":
            if not (args.out / "trials.sqlite3").is_file():
                raise ValueError("No trials.sqlite3 in this directory.")
            with lock(args.out):
                j = Journal(args.out)
                try:
                    print("Exported observations and errors:", export(j))
                finally:
                    j.close()
        else:
            return study(args)
        return 0
    except KeyboardInterrupt:
        print("Interrupted. Rerun the same command to resume.", file=sys.stderr)
        return 130
    except (ValueError, TransportError, TrialError, OSError, sqlite3.Error) as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
