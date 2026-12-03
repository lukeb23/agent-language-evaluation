# AGENTS.md

## Objective

Build the experiment repository described in `590 Final Plan.pdf`. Read that document before implementation. This file specifies the implementation deliverables; do not reproduce the research background or conduct the experiment yet.

Keep the implementation small, readable, and Python-first. Use a single agent, a basic tool-calling loop, and a separate manual evaluator. Do not introduce agent frameworks, multi-agent orchestration, memory systems, RAG, planning modules, or additional tools.

## Repository structure

Use the following layout (minor changes are acceptable if documented):

```text
.
├── AGENTS.md
├── 590 Final Plan.pdf
├── README.md
├── .env                    # blank API key; never commit
├── .env.example
├── .gitignore
├── requirements.txt
├── Dockerfile              # isolated CLI execution environment
├── agent.py                # model client and basic agent loop
├── sandbox.py              # bounded shell execution
├── config.py               # shared model and execution settings
├── setup_tasks.py          # deterministic fixture/workspace creation
├── run.py                  # launch one experimental trial
├── evaluate.py             # manually grade one completed trial
├── reset.py                # clear active workspace after grading
├── tasks/
│   ├── reconciliation/
│   │   ├── fixtures/       # generated input files only
│   │   └── prompts/
│   │       ├── english.txt
│   │       ├── chinese.txt
│   │       ├── telugu.txt
│   │       ├── python.txt
│   │       └── lean.txt
│   └── scheduling/
│       ├── fixtures/
│       └── prompts/        # same five filenames
├── evals/
│   ├── test_reconciliation.py
│   └── test_scheduling.py
├── tests/                  # harness and sandbox smoke tests
├── workspaces/             # one active disposable workspace at a time
└── results/                # private raw traces, archived artifacts and evaluation reports
```

## 1. Model setup

- Use GPT-5.6-Luna as specified in the research plan. Configure the OpenAI Python SDK using an environment variable for the actual API model identifier. Verify the identifier and supported API parameters against official documentation or account configuration; do not silently substitute a different model if the identifier is unavailable.
- Create `.env` and `.env.example` with `OPENAI_API_KEY=` left empty and `OPENAI_MODEL=` set to the verified identifier if available, otherwise blank with setup instructions in the README. The researcher will supply the key. Do not request, generate, or hardcode a key.
- Keep the API client on the host, outside the CLI sandbox. Never expose credentials to the agent's shell or include them in logs.
- Use one shared model configuration, system prompt, tool schema, execution limits and reasoning setting (if supported) for all language conditions. Document defaults and make them configurable. Do not tune them per language.

## 2. Minimal agent harness

Implement a simple synchronous loop:

1. Read the selected prompt file verbatim as UTF-8 and send it to the model with a short, fixed system prompt explaining the workspace and CLI tool.
2. When the model requests a shell command, execute it inside the trial sandbox and return bounded stdout, stderr, exit code and timeout status to the model.
3. Continue until the model returns a final response with no pending tool calls, or a configured safety limit is reached.
4. Save the final response, raw execution trace, output artifacts and API usage/timing observations privately on the host. Do not grade the result, generate a metrics report, or display evaluated metrics inside or at the end of the loop.

Expose exactly one tool, `run_shell(command: str)`. File reading and writing happen through the CLI (e.g. `cat`, `ls`, Python); no separate search, browser, evaluator, translation or file-editing tools. Allow the model to decide how to solve each task. Do not automatically execute Python or Lean prompt text: these files are instructions to the model, not programs for the harness to run.

Use finite command timeouts, output limits, maximum tool calls and overall trial limits. Record limit-triggered termination separately from normal completion. Handle API and tool errors explicitly; use a consistent bounded retry policy. Do not treat a model's claim of success as proof that the task passed.

## 3. Isolation and safety

A Python virtual environment alone is not a filesystem or process sandbox. Use a Python `.venv` for host dependencies and a disposable Docker container (or equivalent real isolation) for CLI execution.

- Each trial gets a fresh copy of its task's input fixtures; never mount the repository root, home directory, credentials, hidden tests, other prompts, previous runs or results into the container.
- Mount only the trial workspace as writable. Use a read-only container root filesystem with bounded temporary storage, a non-root user, dropped capabilities, no privileged mode, no Docker socket, no host PID namespace, and no network access. Restrict CPU, memory, process count, execution time and workspace/output size.
- Preinstall Python 3 and ordinary CLI utilities in the image. Keep available tools identical across trials. Lean does not need to be installed merely to pass Lean-formatted prompts to the model.
- Execute commands via the container boundary, not a host shell. Do not rely on command deny-lists or string filtering as the main isolation mechanism. Kill timed-out processes and clean up containers on completion or failure. Fail closed if isolation is unavailable; never fall back to host command execution.
- Treat generated files and tool output as untrusted. Do not execute agent-generated files on the host. Reject symlinks and special files when exporting artifacts; enforce path and size bounds. Evaluators must parse data only.
- Add smoke tests for allowed workspace operations, timeout handling, and inability to access host files, secrets, network or hidden tests. No live API key should be needed for these tests.

## 4. Create the two evaluation tasks

Generate fixed, small synthetic datasets in `setup_tasks.py` using a fixed seed if randomness is needed. Keep fixtures unchanged across languages. Create complete English prompts with all requirements, input schemas, output filenames and output schemas; no hidden scoring requirements. Keep tasks open-ended in approach, not ambiguous in evaluation.

### Task 1 — Data extraction and reconciliation

Generate `customers.csv`, `transactions_2024.csv`, and `transactions_2025.json`. Include overlapping transaction IDs across files, repeated identical records, cancelled transactions, customers with multiple completed transactions and customers with no completed transactions. Use consistent customer IDs, transaction IDs and integer-cent amounts; define statuses and duplicate semantics in the English prompt. Avoid conflicting duplicate records unless an explicit resolution rule is supplied.

Require `summary.csv` containing `customer_id,name,total_spending,completed_transactions`, one row per customer, with total spending expressed in integer cents. Count each completed transaction ID once and exclude cancelled transactions. Include zero-transaction customers with zero totals. Specify that row ordering is irrelevant.

Create `tasks/reconciliation/prompts/english.txt` using the following canonical task instructions. Before finalizing the file, insert the exact input schemas (including JSON layout, field names, integer-cent amount representation and literal status values) used by the generated fixtures. Keep the wording independent of the solution approach. The completed English file will be the source for the researcher’s later translations; do not translate it.

```text
You are provided with three files in your working directory:
- customers.csv: customer IDs and customer names.
- transactions_2024.csv: transaction records from 2024.
- transactions_2025.json: transaction records from 2025.

[Insert the exact input schemas and status values here; remove this placeholder.]

Consolidate the information from these three files into a single CSV file named summary.csv. The output columns must appear in this order:
customer_id,name,total_spending,completed_transactions

Requirements:
1. Include every customer from customers.csv exactly once.
2. Preserve each customer's original ID and name.
3. Only include completed transactions when calculating spending and transaction counts.
4. Exclude cancelled transactions.
5. Treat records with the same transaction ID as duplicates, including duplicates across files. Count each completed transaction only once.
6. Calculate each customer's total spending as the sum of their unique completed transaction amounts, expressed in integer cents.
7. Calculate the number of unique completed transactions for each customer.
8. For customers with no completed transactions, set both total spending and completed transaction count to zero.

The order of customer rows does not matter. Save summary.csv in the working directory.
```

Do not include implementation hints, recommended commands, algorithms, reference answers, hidden test code or scoring details in the canonical prompt. Ensure all ten evaluation checks follow from the finalized prompt. Likewise, create `tasks/scheduling/prompts/english.txt` from the canonical instructions below and generate its fixtures using the specified schemas. Both English prompts must be ready for translation without further clarification.

### Task 2 — Employee scheduling

Generate `employees.csv`, `availability.csv`, and `shifts.csv` for a five-day workweek using these exact schemas:

- `employees.csv`: `employee_id,is_supervisor` — one row per employee; unique string IDs; `is_supervisor` is `1` for qualified supervisors and `0` otherwise.
- `availability.csv`: `employee_id,shift_id` — one row per available employee/shift pair; missing pairs mean unavailable. No duplicate pairs.
- `shifts.csv`: `shift_id,day` — one row per required shift; unique string shift IDs; `day` is an integer from `1` (Monday) through `5` (Friday). Include at least one shift each day and ensure all shifts are non-overlapping.

Use a feasible, nontrivial instance with multiple valid schedules. Independently verify feasibility and calculate the optimal fairness score using exhaustive search or an optimization method. Keep reference schedules and optimal scores outside the agent sandbox. Do not require a specific schedule or row ordering.

Create `tasks/scheduling/prompts/english.txt` using the following canonical English instructions verbatim. Generate fixtures that conform to these schemas rather than changing the prompt to fit arbitrary fixtures. Do not translate it.

```text
You are provided with three CSV files in your working directory:

- employees.csv: Contains the columns employee_id,is_supervisor. Each row represents an employee with a unique ID. The is_supervisor value is 1 if the employee is a qualified supervisor and 0 otherwise.
- availability.csv: Contains the columns employee_id,shift_id. Each row indicates that the specified employee is available for the specified shift. If a pair is not present, the employee is unavailable for that shift.
- shifts.csv: Contains the columns shift_id,day. Each row represents a required shift with a unique ID. The day is an integer from 1 (Monday) through 5 (Friday). Shifts do not overlap.

Create a work schedule covering all required shifts in the five-day workweek. Save the schedule as schedule.csv in the working directory.

The output must be a CSV file with the following header and column order:
shift_id,employee_id

Each subsequent row must represent one employee assigned to one shift.

Requirements:
1. Cover every shift listed in shifts.csv.
2. Assign exactly two distinct employees to each shift.
3. Use only employee IDs and shift IDs present in the input files.
4. Do not include duplicate employee/shift assignments.
5. Assign employees only to shifts for which they are available.
6. No employee may be assigned more than three shifts across the entire workweek.
7. At least one of the two employees assigned to each shift must be a qualified supervisor.
8. Distribute shifts as evenly as possible while satisfying all the preceding constraints. Define fairness as the sum of the squared number of assigned shifts for every employee in employees.csv, including employees assigned zero shifts. Minimize this sum across all feasible schedules.

Any schedule satisfying all constraints and achieving the minimum fairness score is acceptable. The order of output rows does not matter. Save schedule.csv in the working directory.
```

The expected output is a CSV with exactly the two specified columns and two assignment rows per required shift. The evaluator must check feasibility and optimal fairness against trusted original fixtures, not a specific reference schedule. Ensure all ten evaluation checks follow directly from the prompt. Do not include solution methods, example answers, optimal scores, hidden tests or grading details in the English prompt.

## 5. Prompt files — no translation

- Create only the two canonical English prompts. Create empty placeholder files for Chinese, Telugu, Python and Lean for each task. The researcher will provide their contents separately.
- Do not translate, autoformalize, paraphrase, or generate example translations. Do not call a translation model.
- Load the selected prompt as raw text regardless of language; use the same fixed system prompt and CLI tool schema. Do not add language-specific instructions or silently append the English version.
- Reject missing or empty prompts before making an API call. Never fall back to English.

## 6. Hidden deterministic evaluation

Create exactly 10 independently reported pass/fail checks per task in the corresponding `evals/` file. Each check is worth one point. Success score = passed checks / 10; also report full-task success (10/10). Tests must derive from the English prompt, not extra unstated requirements.

For reconciliation, cover file existence, schema, customer coverage, unique customer rows, correct names, cancellation exclusion, transaction deduplication, completed transaction counts, spending totals and zero-transaction customer handling.

For scheduling, cover file existence, schema, shift coverage, valid shift/employee IDs, two distinct employees per shift, no duplicate assignments, availability, maximum shift count, supervisor coverage and optimal fairness. Grade fairness only when the schedule is feasible.

Use independently computed expected results from the original fixtures (not the agent's potentially modified copies). Test properties rather than one exact output where multiple answers are valid. Missing or malformed output must produce explicit failed checks, not crash the evaluator. Keep the tests and expected results entirely outside the agent sandbox and conversation. Do not automatically run the evaluator at the end of the agent loop.

### Mandatory evaluator isolation — experimental validity

Hidden tests must be inaccessible, not merely undisclosed. Treat any exposure of test code, expected answers, reference solutions, grading feedback or prior evaluation results to the executing agent as invalidating the trial.

- Use a host-side evaluator that is a separate process from the model client and the sandbox. Keep `evals/`, reference answers, fixture-generation scripts, private traces and results outside the container. Never copy them into the image (use a minimal build context or explicit allowlisted COPY instructions), mount them, expose them through environment variables or provide them in any model message. Do not mount the repository or its Git history. Only the current task's input files and its selected prompt (sent through the API, not as additional files) are available to the agent.
- Enforce isolation using the container filesystem and network boundaries in Section 3; do not rely on hidden filenames, system-prompt prohibitions or command filtering. No evaluator command, grading endpoint, test feedback tool or host execution route may be callable from the agent.
- After termination, stop and remove the execution container and safely archive the final artifacts to a private host directory. The evaluator reads only these archived data files and trusted original fixtures; it never imports or executes agent-written code. Do not expose its stdout, stderr, results or expected values to the model. Grade only after the loop has ended; do not resume a graded conversation.
- Add offline isolation regression tests using harmless sentinel files in the evaluator directory and private results directory. Verify that the agent shell cannot read these files via absolute paths, parent traversal, symlinks, environment inspection or network access. Verify the image and tool schema do not contain evaluator material. Verify that grading is refused while a trial is active. Fail closed if isolation checks fail; document the failure and invalidate any affected trial. Do not send actual hidden test contents to a model to test this boundary.

## 7. Trial runner and results

### Manual, sequential terminal workflow

Provide a simple CLI controlled by the researcher. No parallel trials, worker pools, batch execution, automatic language sweeps, automatic grading or automatic reset. A typical workflow is:

```bash
python setup_tasks.py
python run.py --task reconciliation --language english
python evaluate.py --run-id <run_id>
python reset.py --run-id <run_id>
# Now manually select the next task and language.
python run.py --task scheduling --language telugu
```

- Support both tasks and all five languages through explicit CLI arguments. Each `run.py` invocation runs exactly one selected task/language and returns control to the terminal when the agent stops. Print the run ID and termination status, but no evaluated metrics or scores yet.
- Enforce a single active trial across processes using a host-side lock and persistent lifecycle state: running -> awaiting evaluation -> evaluated -> reset. Refuse overlapping runs, grading during execution, and launching another trial before the previous workspace is reset. Handle crashes and timeouts safely; allow explicit recovery/abort and cleanup, with failed or abandoned trials recorded rather than silently discarded.
- Each run uses a unique run ID, fresh workspace/container and fresh model conversation. After manual grading, `reset.py` removes all agent-generated code, modified inputs, temporary files and other trial workspace state, using bounded paths and without deleting trusted fixtures, prompts, evaluator files or archived results. Refuse reset during execution or before grading unless the researcher explicitly abandons the trial. Restore the original fixtures from trusted copies on the next run; verify their hashes. Never feed previous logs or outputs back into a new trial.
- Do not run paid trials during repository construction. Provide an optional mock model or offline smoke test to verify the complete harness without credentials.

### Private raw capture during execution

Capture the following observations on the host as the loop runs, without displaying or generating an evaluated metrics report:

- Run ID, task, language, model identifier, fixed settings, fixture/prompt hashes and termination status.
- Wall-clock timestamps spanning the initial model request through termination of the agent loop, excluding fixture preparation and manual grading.
- Actual per-call API usage: input, output and total tokens; cached and reasoning tokens if returned. Keep missing usage explicit rather than treating it as zero.
- Timestamped tool calls and bounded results, API errors/retries, model-visible messages and final response. Record observable behavior, not invented private chain-of-thought. Keep logs outside the sandbox and redact secrets.
- Safely archived final output CSV and other bounded artifacts.

### Metrics and display — only on manual evaluation

`evaluate.py` is the sole entry point for generating evaluated metrics, displaying the experiment report and writing comparison-ready summaries. It must run only after the agent loop terminates and the sandbox is stopped. No metrics dashboard, aggregate token/cost report, score file or summary CSV row is generated by `run.py`.

On explicit evaluation, read the private raw observations, run the 10 hidden checks and print a clean terminal report with:

```text
Run: <run_id> | Task: <task> | Language: <language>
Model: <model> | Termination: <status>
Elapsed: <seconds> s
Tokens: input=<n> output=<n> total=<n>
Token cost: <verified cost or unavailable>
Tool calls: <n> | Failed commands: <n>

01  PASS/FAIL  <check name>
... (all 10 checks)
10  PASS/FAIL  <check name>

Score: <passed>/10 (<percentage>%)
Full task success: <yes/no>
```

Use actual API usage summed across calls, without double-counting token breakdowns. Calculate monetary cost only from verified pricing or explicitly configured rates; otherwise mark it unavailable. Keep evaluation duration separate from agent execution time. Report termination independently of output correctness, including for timeouts and errors. Include concise failure details for the researcher only.

Write a per-run JSON evaluation report and a single CSV summary row containing the same metrics, plus check outcomes and a field for manual qualitative notes about unusual execution patterns. Keep raw JSON/JSONL traces separate. Make repeated evaluation idempotent (no duplicate summary rows), preserve prior run records, and never expose any report to the agent. The researcher should be able to evaluate, inspect the report, reset the workspace and select the next trial entirely from the terminal.

## 8. README and completion criteria

Document prerequisites, virtual environment setup, Docker build, API configuration, fixture generation, how to insert translated prompts, how to run an individual trial, how to grade it manually, read the metrics report, reset the workspace, recover an interrupted trial and where results are saved. Document any assumptions and unresolved model configuration issues.

Before declaring the repository ready, verify fixture reproducibility, feasibility and independent expected results; all ten checks per task using known-good and intentionally invalid sample outputs; mock agent-loop behavior; sequential lifecycle and reset behavior; absence of reports before manual evaluation; and sandbox/evaluator isolation boundaries. Do not run live model trials, generate translations, or fabricate results. Leave the repository ready for the researcher to supply the API key and translated prompts and conduct the experiment.

## 9. Git workflow

- Work on the `main` branch and commit incrementally after completing each meaningful subtask (e.g., repository setup, agent loop, sandbox, task fixtures, hidden evaluations, and documentation). Do not wait until the entire repository is complete to make one commit.
- Run relevant tests before each commit when applicable. Keep commits focused and use short, descriptive messages such as `Set up repository`, `Add agent loop`, or `Add scheduling tests`.
- Never commit `.env`, API keys, virtual environments, generated trial workspaces, or experiment results. Check staged changes before committing.
- Do not push to a remote unless explicitly requested.
