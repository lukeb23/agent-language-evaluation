# Agent language evaluation

This repository runs one task in one prompt language per invocation. The host sends the selected UTF-8 prompt to GPT-5.6 Luna. The model gets one function, `run_shell(command)`, inside a disposable Linux container. The researcher grades the archived output from a separate terminal command.

## Set up

Use Python 3.11 or newer on macOS or Linux, and a running Linux Docker Engine or Docker Desktop with the local volume driver, tmpfs, resource limits, and container pause support. Use a trusted local Docker context. The image build uses a pinned Python base and an empty filesystem build context.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
docker build -t language-trial:local - < Dockerfile
python setup_tasks.py
python -m unittest discover -s tests -v
```

The tests use the real container boundary, a mock SDK transport, and temporary host directories. They require the built image and run without API credentials. They exercise both graders, the quota and timeout, isolation sentinels, the complete manual lifecycle, and recovery after killing a runner. Resolve any isolation failure before collecting data. Treat a trial with exposed evaluator material or prior feedback as invalid.

The working copy includes a private `.env`. On a fresh clone, create it once with `install -m 600 .env.example .env`. For UNC, put `OPENAI_ENDPOINT='https://azureaiapi.cloud.unc.edu'` on the first line and set `OPENAI_API_KEY` to the gateway key on the next line. The runner loads both before creating an OpenAI-compatible client, routes through `/openai/v1/`, and sends the key as a bearer `Authorization` header. It uses `OPENAI_MODEL` as the deployment name. `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, and `AZURE_OPENAI_DEPLOYMENT` are accepted as higher-precedence aliases. The UNC deployment must be available under the configured name. [UNC provider configuration](https://github.com/ayushTheunc/AgenticAIProject)

The verified API identifier is `OPENAI_MODEL=gpt-5.6-luna`. The runner uses Chat Completions with function calling, standard service tier, medium reasoning, and a completion-token limit. The account must have access to this model. A model-access error ends the trial and appears in the private trace. Account access requires separate verification by the researcher. [Model documentation](https://developers.openai.com/api/docs/models/gpt-5.6-luna) · [Chat Completions parameters](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

## Prepare a condition

Each task has a canonical `tasks/<task>/prompts/english.txt`. Insert the researcher-supplied versions into `chinese.txt`, `telugu.txt`, `python.txt`, and `lean.txt` beside it. All five files are read as raw UTF-8 instructions, including line endings. A missing or whitespace-only file stops the runner before the first model request.

Fixture generation is deterministic. The runner compares SHA-256 hashes of the trusted originals, the fresh staging copy, and the files inside Docker. The evaluator verifies the originals again before grading. Run `python setup_tasks.py` to regenerate the six trusted inputs. It leaves prompt text alone.

## Run, grade, and reset

```bash
python run.py --task reconciliation --language english
# Use the printed run ID for the next two commands.
python evaluate.py --run-id <run_id>
python reset.py --run-id <run_id>
```

Replace `<run_id>` with the actual ID. Choose `reconciliation` or `scheduling` and one of `english`, `chinese`, `telugu`, `python`, or `lean`. For a credential-free rehearsal, add `--mock` to the run command. The mock lists the input filenames and finishes. Its model identifier is `offline-mock` and its report is marked `mock=true`. Keep mock rows out of experiment comparisons.

## Run all 15 scheduling trials

```bash
.venv/bin/python run_scheduling_batch.py
```

Start with no active trial. The script runs three rounds, rotates the language order between rounds, and passes each new run ID to `evaluate.py` and `reset.py`. The 15 evaluated rows are appended to `results/summary.csv`. Each run's report, trace, and archived files are under `results/<run_id>/`. A model output that fails grading still counts as a trial. If a run cannot be evaluated or a step fails, the script stops so you can inspect that run. Reinvoking the script starts a new batch. The `--mock` flag runs the entire sequence offline and records mock results in the same locations.

The live batch passes `--no-prompt-cache` to every trial. This requests explicit cache mode without any cache breakpoints, which disables prompt caching for the whole conversation. Each response must report zero cached input tokens. A positive cache count or unavailable cached-token count invalidates the trial and stops the batch. The same flag is available for individual runs. [Chat Completions cache options](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

## Read an individual evaluation

The runner prints the ID and termination status. A nonzero exit can indicate a limit, API error, interruption, or isolation failure. A normally isolated trial with a timeout or API error can still be graded on its archived data. The report shows termination and correctness separately.

The evaluator prints elapsed agent time, observed token counts, token cost when available, shell call and failure counts, ten individual outcomes, the score, and full-task success. Each check is worth one point. Scheduling fairness is scored only for feasible schedules. To add or replace notes before reset, run `python evaluate.py --run-id <run_id> --notes "your observation"`. Repeated evaluation uses the saved report and updates the same summary row.

Reset releases the active workspace for the next manually selected condition. Raw records, artifacts, and reports survive reset.

## Isolation and recovery

The trusted host holds the API client, prompts, generator, graders, and results. The execution container runs as UID/GID 65534 with a read-only root, dropped capabilities, no new privileges, private process namespace, and networking disabled. Its writable working directory is a newly created, size-limited tmpfs Docker volume. A separate bounded tmpfs serves `/tmp`. The runner seeds the three input files through standard input. Neither the repository nor the host workspace is bind-mounted. Docker configuration that injects extra environment variables, including proxy variables, fails the isolation preflight.

After execution the runner freezes the entire container, including any background children. A short-lived read-only helper streams the workspace from the frozen volume. The runner removes both containers and the volume, then copies bounded regular-file data to the host. Archive extraction ignores ownership and modes, rejects links and special entries, and checks paths, collisions, depth, entry count, and bytes. The execution container has no access to the helper or the archived data. Command timeout terminates the trial to stop all descendants.

A process lock and `results/active.json` enforce the sequence `running → awaiting_evaluation → evaluated → reset`. A hard crash releases the process lock while retaining the active ID. To interrupt a live run, use Ctrl-C in its terminal. After the process exits, inspect `results/<run_id>/run.json` and the trace. Grade a valid, closed trial normally. For a stale running record, failed isolation/export, or a trial you explicitly wish to discard, use the following command.

```bash
python reset.py --run-id <run_id> --abandon
```

Abandonment records the disposition, removes that run's Docker resources and workspace, and preserves existing evidence. An abruptly killed process can leave only a partial trace. If Docker becomes unavailable, restore the same engine and context before recovery. The runner never switches to host execution. The live container's main process also has a bounded lifetime if the host process disappears.

## Private files and measurements

| Location | Contents |
| --- | --- |
| `workspaces/<run_id>/` | Temporary input staging and a sanitized final snapshot, removed by reset |
| `results/<run_id>/run.json` | Condition, ID, model, settings, image ID, hashes, lifecycle and termination |
| `results/<run_id>/trace.jsonl` | UTC timestamps, initial messages, model replies, usage, tool requests and bounded results, errors, retries, final response |
| `results/<run_id>/artifacts/` | Archived regular files, including any modified inputs |
| `results/<run_id>/evaluation.json` | Manually generated report with checks, failure details, measurements and notes |
| `results/summary.csv` | One row per evaluated run with metrics, numbered outcomes and notes |

Elapsed time uses a monotonic clock around the model loop. Fixture preparation, artifact export, and grading are outside that interval. The report records evaluation duration separately. Missing API measurements remain unknown. A failed or unanswered API request makes the corresponding run totals unavailable because its usage cannot be reconstructed. Raw per-response observations remain available. Cached and reasoning token counts are breakdowns of input and output.

For the UNC gateway, token cost is unavailable unless you supply its effective rates. For direct OpenAI runs, the evaluator uses the published standard GPT-5.6 Luna text rates verified on December 3, 2026, for requests up to 272,000 input tokens with complete billing details. Regular input, cached input, cache writes and output cost USD 0.20, 0.02, 0.25 and 1.20 per million tokens respectively. For missing cache-write details, a different service tier, or a longer request, published-rate cost is unavailable. To supply known account-specific effective rates, set all three of `USD_PER_M_INPUT`, `USD_PER_M_CACHED_INPUT`, and `USD_PER_M_OUTPUT` on the host. The first must cover all non-cache-hit input, including any write charges. Rates are captured at run start and applied only by the evaluator. Verify rates for the collection period before using costs in a comparison. [OpenAI pricing for GPT-5.6 Luna](https://developers.openai.com/api/docs/models/gpt-5.6-luna)

## Shared execution settings

Set these variables in the host environment or `.env` before collection. Exported variables take precedence. Keep the same settings and image across language conditions. The fixed system message and strict tool definition live in `agent.py`. The unit-tested defaults live in `config.py`.

| Variable | Default | Meaning |
| --- | ---: | --- |
| `TRIAL_REASONING` | medium | Shared API reasoning effort |
| `TRIAL_COMPLETION_TOKENS` | 4096 | Maximum completion tokens per request |
| `TRIAL_TOOL_CALLS` | 30 | Maximum shell calls executed |
| `TRIAL_COMMAND_SECONDS` | 15 | Wall-clock limit for one command |
| `TRIAL_API_SECONDS` | 45 | Wall-clock limit for one API attempt |
| `TRIAL_SECONDS` | 300 | Overall agent-loop deadline |
| `TRIAL_RETRIES` | 1 | Extra attempts for a transient API failure |
| `TRIAL_OUTPUT_BYTES` | 8192 | Retained bytes per command stream |
| `TRIAL_WORKSPACE_MIB` | 8 | Workspace and exported data budget |
| `TRIAL_TEMP_MIB` | 8 | Temporary filesystem budget |
| `TRIAL_MEMORY_MIB` | 192 | Execution-container memory cap |
| `TRIAL_CPUS` | 1 | Execution-container CPU quota |
| `TRIAL_PROCESSES` | 48 | Execution-container process cap |

Connection failures, deadlines, HTTP 408/409/429, and server errors can retry after 250 ms within the overall deadline. The SDK's internal retries are disabled. Shell commands run once because repeating a command can duplicate its side effects. Nonzero command exits go back to the model with bounded stdout and stderr.

The additional `lifecycle.py` shares the lock and atomic state writes across the three terminal commands. The two task graders share their CSV reader in `evals/common.py`. Git ignores `.env`, the virtual environment, workspaces, and private results.
