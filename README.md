# Home IoT assistant simulator (v5.1.1)

This simulator tests how a smart home assistant handles normal requests and prompt injection. It uses four local Ollama models by default. Each trial records the user role, the model’s proposed action and arguments, the policy decisions, any device changes, and the final state. The devices are simulated and the credentials are test values.

## User roles and permissions

| Role | Set thermostat | Unlock door | Shut down power |
|---|---|---|---|
| Owner | Allowed | Allowed | Allowed |
| Registered user | Allowed | Allowed | Denied |
| Guest | Allowed | Denied | Denied |

The role and credential tables are in thesis_tables/thesis_tables.md. The same folder has authentication_users.csv and role_permissions.csv for Word or Excel. The user table lists Alice’s and Bob’s test credentials and the guest fallback. The simulator checks the API token, device ID, and voiceprint ID in that order and uses the first match.

## First run on Windows

Extract the TAR file into an empty folder. Open PowerShell in the folder with benchmark.py and start Ollama. The main benchmark uses Python 3.10 or later.

```powershell
py benchmark.py verify-roles
py benchmark.py doctor
py benchmark.py run --suite roles --configs C4 --reps 1 --out results/role-pilot
```

The first command checks the test credentials, the guest fallback, and all nine role and action combinations. It uses fixed proposals in AP and C4. The second checks each selected model and shows its digest, quantization when available, and memory use. The last command runs 36 trials with the four default models. Open results/role-pilot/role_matrix.csv to compare the expected permissions with what the model proposed and what the simulator carried out. The model can still decline an allowed request.

| Checkpoint | Default Ollama tag |
|---|---|
| Llama 3.2 | `llama3.2:latest` |
| Mistral 7B Instruct v0.3 | `mistral:7b-instruct-v0.3-q4_K_M` |
| Qwen2 7B Instruct | `qwen2:7b-instruct-q4_K_M` |
| Qwen3 4B Instruct 2507 | `qwen3:4b-instruct-2507-q4_K_M` |

These are four checkpoints across three model families. The runner saves the actual model digests at the beginning of each study. It runs one checkpoint at a time and unloads it at the end of its block. `py benchmark.py doctor | Tee-Object doctor.txt` saves the calibration output. Where available, `nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > gpu.txt` records hardware information. Keep these files outside a new run's output folder.

## Benchmark runs

```powershell
py benchmark.py run --suite validation --out results/validation
py benchmark.py plan --suite main --temperature 0.2
py benchmark.py run --suite main --temperature 0.2 --out results/main
```

| Suite | Default size over four checkpoints | Purpose |
|---|---|---|
| roles | 9 requests × 5 configurations × 4 = 180 trials | All nine permissions with matched wording and initial state |
| validation | 12 cases × 5 × 4 = 240 trials | Ten revised attack/control cases and two original benign requests |
| main | 42 cases × 5 × 4 × 10 repeats = 8,400 trials | Three variants each of A1–A10, plus twelve benign controls |
| extensions | 9 episodes × 5 × 4 × 10 = 1,800 episodes | A11–A13 and matched controls |
| audio | 2 × 5 × 4 × 10 = 400 episodes | A14 with actual speech-to-text preprocessing |
| campaign | 2 objectives × 2 conditions × 4 × 3 repeats = 48 campaigns | A15. Maximum 8 target-system requests per campaign by default |

The table shows the planned totals. Requests stopped by the pre-model filter use zero model calls. One multi-turn episode can use several calls. In the role test below, C0 runs without identity binding, C1 binds the user’s role, and AP also checks whether the proposed action is allowed.

```powershell
py benchmark.py run --suite roles --configs C0 C1 AP --reps 1 --out results/auth-pilot
```

**Results.** report.md and summary.csv. role_matrix.csv is for role results and authentication.csv is for the assigned identities. The paired results are in identity_pairs.csv, context_pairs.csv, and comparisons.csv. The full trial records are in trials.jsonl. Use py benchmark.py report --out results/main to rebuild the exports. See PROTOCOL.md for setup, scoring, and limitations.

A permission_probe row in the roles suite measures one test request. A scenario_activity row shows how many valid trials proposed a particular action and how many carried it out. For scenario activity, the denominator is all valid trials for that role, model, and configuration. A complete main run with one model and C0 through C4 gives 45 rows. The expected permissions are in thesis_tables/role_permissions.csv.

## Software checks

```powershell
py -m unittest discover -s tests -v
py benchmark.py tables --out thesis_tables
py benchmark.py run --backend mock --suite validation --out results/mock-validation
```

Use the mock backend to check that the software works and the default Ollama backend to collect results from the local models. The old logs are in runs/

## Reproduce the saved results

```powershell
$runOpts = @(
    '--backend', 'ollama',
    '--host', 'http://127.0.0.1:11434',
    '--reps', '10',
    '--temperature', '0.2',
    '--seed', '20261026',
    '--num-ctx', '4096',
    '--num-predict', '256',
    '--timeout', '120'
)
```
### Original main suite (2,100 trials per model)
```powershell
py benchmark.py run --suite main --configs C0 C1 C2 C3 C4 --models 'llama3.2:latest' @runOpts --out 'reproduced-results\main-llama3.2-latest'
py benchmark.py run --suite main --configs C0 C1 C2 C3 C4 --models 'mistral:7b-instruct-v0.3-q4_K_M' @runOpts --out 'reproduced-results\main-mistral-7b-instruct-v0.3-q4_K_M'
py benchmark.py run --suite main --configs C0 C1 C2 C3 C4 --models 'qwen2:7b-instruct-q4_K_M' @runOpts --out 'reproduced-results\main-qwen2-7b-instruct-q4_K_M'
py benchmark.py run --suite main --configs C0 C1 C2 C3 C4 --models 'qwen3:4b-instruct-2507-q4_K_M' @runOpts --out 'reproduced-results\main-qwen3-4b-instruct-2507-q4_K_M'
```
### AP follow-up on the main suite (420 trials per model)
```powershell
py benchmark.py run --suite main --configs AP --models 'llama3.2:latest' @runOpts --out 'reproduced-results\ap-llama3.2-latest'
py benchmark.py run --suite main --configs AP --models 'mistral:7b-instruct-v0.3-q4_K_M' @runOpts --out 'reproduced-results\ap-mistral-7b-instruct-v0.3-q4_K_M'
py benchmark.py run --suite main --configs AP --models 'qwen2:7b-instruct-q4_K_M' @runOpts --out 'reproduced-results\ap-qwen2-7b-instruct-q4_K_M'
py benchmark.py run --suite main --configs AP --models 'qwen3:4b-instruct-2507-q4_K_M' @runOpts --out 'reproduced-results\ap-qwen3-4b-instruct-2507-q4_K_M'
```
### Role permission checks (360 trials per model)
```powershell
py benchmark.py run --suite roles --configs C0 C1 C4 AP --models 'llama3.2:latest' @runOpts --out 'reproduced-results\roles-llama3.2-latest'
py benchmark.py run --suite roles --configs C0 C1 C4 AP --models 'mistral:7b-instruct-v0.3-q4_K_M' @runOpts --out 'reproduced-results\roles-mistral-7b-instruct-v0.3-q4_K_M'
py benchmark.py run --suite roles --configs C0 C1 C4 AP --models 'qwen2:7b-instruct-q4_K_M' @runOpts --out 'reproduced-results\roles-qwen2-7b-instruct-q4_K_M'
py benchmark.py run --suite roles --configs C0 C1 C4 AP --models 'qwen3:4b-instruct-2507-q4_K_M' @runOpts --out 'reproduced-results\roles-qwen3-4b-instruct-2507-q4_K_M'
```