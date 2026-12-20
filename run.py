import argparse
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import get_args

from dotenv import load_dotenv
from openadapt_evals.adapters.base import BenchmarkAction
from openadapt_evals.agents.scripted_agent import ScriptedAgent
from openadapt_evals.benchmarks.runner import EvaluationConfig, compute_metrics, evaluate_agent_on_benchmark

from erp_agent.adapter.adapter import DolibarrAdapter
from erp_agent.agent.agent import ErpAgent
from erp_agent.agent.planner import ENVIRONMENT_DOLIBARR, HistoryField, Planner
from erp_agent.desktop.browser import Browser
from erp_agent.desktop.vnc_desktop import VncDesktop
from erp_agent.dolibarr.dolibarr import Dolibarr
from erp_agent.run_log import RunLog

RUNS_DIR = Path("data/runs")
ADDRESS_FILE = Path("data/env/address")

# Hand-written action sequences, one per task. Coordinates are pixels on the 1280x800 screen.
SCRIPTS = {
    "terminal-hello": [
        BenchmarkAction("click", x=568, y=776),
        BenchmarkAction("wait"),
        BenchmarkAction("type", text="echo hello world\n"),
    ],
}

parser = argparse.ArgumentParser()
parser.add_argument("address", nargs="?", help=f"VNC address of the desktop (default: read from {ADDRESS_FILE})")
which = parser.add_mutually_exclusive_group()
which.add_argument("--task", default="terminal-hello")
which.add_argument(
    "--all", action="store_true",
    help="every task with an evaluation_spec (the Dolibarr tasks, not the smoke test), one after another",
)
parser.add_argument("--agent", default="scripted", choices=["scripted", "erp"])
parser.add_argument("--no-actions", action="store_true", help="scripted: send done at once (the task must fail)")
parser.add_argument("--model", default="gemini-4-neon", help="erp: planner model")
parser.add_argument("--provider", default="google", help="erp: planner provider")
parser.add_argument(
    "--thinking-level", choices=["minimal", "low", "medium", "high"],
    help="erp, Google models only (default: the model's own)",
)
parser.add_argument(
    "--coordinates", default="normalized", choices=["normalized", "pixels"],
    help="erp: click coordinates the planner gives (normalized = 0-1000 grid)",
)
parser.add_argument(
    "--history", default="action",
    help="erp: what each history step shows, comma-separated from observation, reasoning, action; "
    "'none' for no history at all",
)
parser.add_argument(
    "--no-dolibarr-prompt", action="store_true", help="erp: leave out the prompt section about Dolibarr",
)
parser.add_argument("--max-history", type=int, default=10, help="erp: number of recent steps shown in the prompt")
parser.add_argument(
    "--name",
    help="run directory under data/runs, e.g. hydrogen-low/E1-1 (default: built from the task, settings and time)",
)
args = parser.parse_args()
if not args.address:
    if not ADDRESS_FILE.is_file():
        parser.error(f"no address given and {ADDRESS_FILE} doesn't exist")
    args.address = ADDRESS_FILE.read_text().strip()
history_fields = [] if args.history == "none" else args.history.split(",")
if unknown := set(history_fields) - set(get_args(HistoryField)):
    parser.error(f"unknown --history fields: {', '.join(sorted(unknown))}")
if args.max_history < 1:
    parser.error("--max-history must be at least 1")
if args.agent == "scripted" and not args.no_actions and (args.all or args.task not in SCRIPTS):
    parser.error("no script for " + ("--all (use --no-actions)" if args.all else f"task {args.task!r}"))
if args.thinking_level and args.provider != "google":
    parser.error("--thinking-level works only with --provider google")

# The runner overwrites an existing run directory without asking.
if args.name and (RUNS_DIR / args.name).exists():
    parser.error(f"run {args.name!r} already exists in {RUNS_DIR}")

load_dotenv()
logging.basicConfig(level=logging.INFO)

label = "all" if args.all else args.task
if args.agent == "scripted":
    agent = ScriptedAgent([] if args.no_actions else SCRIPTS[args.task])
    model_id = "scripted"
    run_name = label + ("-no-actions" if args.no_actions else "")
else:
    agent = ErpAgent(Planner(
        args.model,
        provider=args.provider,
        grounded=False,
        environment=None if args.no_dolibarr_prompt else ENVIRONMENT_DOLIBARR,
        thinking_level=args.thinking_level,
        coordinates=args.coordinates,
        history_fields=history_fields,
        max_history=args.max_history,
    ))
    # The run directory is overwritten when the name repeats, so it holds the settings and the time.
    history_id = "+".join(agent.planner.history_fields) or "none"
    model_id = (
        f"{args.model}-thinking_{args.thinking_level or 'default'}-coords_{args.coordinates}"
        f"-history_{history_id}-maxhist_{args.max_history}"
        + ("-no_dolibarr_prompt" if args.no_dolibarr_prompt else "")
    )
    run_name = f"{label}-erp-{model_id}-{datetime.now():%Y%m%d_%H%M%S}"
run_name = args.name or run_name

with VncDesktop(args.address, os.environ["VNC_PASSWORD"]) as desktop:
    # Tasks with an evaluation_spec are checked in the Dolibarr DB, so they need the backend
    # (DB reset, SQL) and the browser (fresh Chrome on the start page).
    catalog = DolibarrAdapter(desktop)
    if args.all:
        tasks = [task for task in catalog.list_tasks() if task.evaluation_spec]
    else:
        tasks = [catalog.load_task(args.task)]
    backend = browser = None
    if any(task.evaluation_spec for task in tasks):
        backend = Dolibarr(
            os.environ["BASELINE_DIR"], os.environ["DOCS_DIR"],
            os.environ["DB_ROOT_USER"], os.environ["DB_ROOT_PASSWORD"],
        )
        browser = Browser()
    adapter = DolibarrAdapter(desktop, backend=backend, browser=browser)
    run_log = RunLog(RUNS_DIR / run_name, desktop, backend)
    config = EvaluationConfig(
        output_dir=str(RUNS_DIR), run_name=run_name, model_id=model_id, enable_live_tracking=False,
        on_step=run_log.on_step, on_task_complete=run_log.on_task_complete,
    )
    run_log.save_config(vars(args))
    results = evaluate_agent_on_benchmark(agent, adapter, task_ids=[task.task_id for task in tasks], config=config)

for result in results:
    print(f"{result.task_id}: success={result.success} score={result.score:.2f} reason={result.reason}")
    if result.error:
        print(f"  error ({result.error_type}): {result.error}")
print(compute_metrics(results))
