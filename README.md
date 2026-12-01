<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/phaseeval-logo-dark.svg">
    <img src="docs/phaseeval-logo-light.svg" alt="PhaseEval" width="360">
  </picture>
</p>

# PhaseEval

**Expert Review Eval Environment/Interface for Agentic XRD Analysis**

by Gabe Graves @ Detrix.ai

PhaseEval lets a diffraction expert check the phase identifications that an AI agent makes from powder X-ray diffraction (XRD) patterns, and turns those checks into records that later models are graded against. It runs on your own computer and opens in your browser.

Open PhaseEval with its launcher. Sign-in carries across tabs and server restarts for 24 hours, until you choose **Sign out**. Owner pages and blind review retain their separate permissions. Use this local launcher on a trusted computer.

**GIXRD workflow.** Run `./phaseeval.sh --open gixrd`, or open `/gixrd` in any signed-in tab. The expert imports a measured 1D grazing-incidence profile, changes the peak region, background and peak-detection settings, reruns, compares attempts against candidate film and substrate reflection positions, and saves judgments with reasons. The primary demonstration is a public measured scan (Jäker et al. 2022, Zenodo 6560384, CC-BY-4.0) that `python -m phaseeval.gixrd_public` installs from the published archive with pinned hashes. **Open the synthetic example** installs a generated profile, labeled as such, for software checks. Agents call the same analysis route. Supported input, scope and the API are in [docs/gixrd.md](docs/gixrd.md). A judgment grants no evaluation or training use.

**GIWAXS review.** The owner navigation opens `/workbench?kind=giwaxs` with the same sign-in. Detector evidence, native reductions, correction branches, exact replay, trajectory feedback and review timing use the existing GIWAXS engine and store. For an engine on the rig, configure both launcher paths `giwaxs_socket` and `giwaxs_owner_file`. The operator maintains the private SSH socket forward. The protected owner file maps the same owner identity to its existing upstream credential, which stays on the server. An unavailable connection stops the request. Browser reviewers never paste a bearer token. This single-owner development connection does not authorize evaluation or training.

**Data review.** Open `/data-review` in any signed-in tab. Installed frozen packets link to the existing pattern, fit and trajectory reviews and display their audit findings and source files. The owner can save feedback, request changes, or approve the packet's stated use. Version 1 packets cover evaluation only. Version 2 packets can bind an exact F8 SFT selection, every included episode's scientific snapshot, and permitted expert feedback. These decisions do not create scientific labels or start a job. A new packet requires a new decision. The current page supports PXRD snapshot packets; GIWAXS data admission and RL selections are not wired into it yet.

Training packets can show live tracker data for an operator-registered run. Existing runs remain read-only unless the operator explicitly registers a control script. The data-review header opens the native MLflow and local Langfuse interfaces through the owner's PhaseEval session. Langfuse reuses its existing local account without a password prompt. These views require private SSH socket connections and reject blind reviewers. A signed SFT receipt expires after five minutes and is separate from launch authorization. Active-producer adoption remains open.

PhaseEval reviews the output of AgentXRD, our XRD analysis agent. This repository holds:

- PhaseEval itself: the review workbench, triage, the scorecard and qualification cases.
- The BGMN refinement code that refits use.
- `harness/`: AgentXRD's six functions (`read_evidence`, `case_brief`, `candidates`, `screen`, `refine`, `write_analysis`), an OpenAI-compatible runner, and a DEV006 example with open COD structures. The runner permits bounded inspection of native scan/fit rows and recorded context; candidate search remains limited to the supplied library.
- Import and export commands that bring your own runs into PhaseEval (`python -m phaseeval.workbench.cli`).
- `scripts/submit_run.py`, which submits an export to the public dataset [kineticdrive/phaseeval-runs](https://huggingface.co/datasets/kineticdrive/phaseeval-runs) as a pull request for review.
- Six AgentXRD runs by Qwen3.6-27B to review.
- Importers that bring a refinement finished in GSAS-II, BGMN or Profex into the review queue (`import-gpx`, `import-bgmn`).

The GSAS-II importer and the BGMN/Profex importer are now public. They were still private when the one-page write-up was submitted, so the write-up lists them as not public. "Review a refinement from GSAS-II, BGMN or Profex" below gives the commands.

The Harbor task builder, the candidate CIF library and the private reinforcement learning wrapper are not included; `rl/` holds the public part of the RL work and its plan. The one-page write-up is [docs/PhaseEval-writeup.pdf](docs/PhaseEval-writeup.pdf). "Run your own agent" below gives the commands.

![The PhaseEval review page on DEV006: the cited fit, each phase's calculated peaks, and the unexplained peak at 23.95 degrees](docs/phaseeval-review.png)

## Review a refinement from GSAS-II, BGMN or Profex

A refinement finished in GSAS-II, BGMN or Profex can join the review queue beside the agent runs. The expert reviews it on the same page, with the same plot, residual check and rubric. Nothing is refit. PhaseEval reads the saved fit, matches it to a case and queues it. The record says which software made it, and it is never shown as an agent run.

Both commands take a case folder in the harness layout (`harness/README.md`): the scan as `.xy`, a `manifest.json` and the candidate CIFs. The refined scan must be the case's scan, and every refined phase must be one of the case's candidates. If a phase name differs from its candidate id, map it with `--phase NAME=CANDIDATE_ID`. A phase that matches nothing stops the import. A case without labels comes in as a user case, with no reference answer and nothing scored.

The stage comes from the saved refinement. A Pawley or Le Bail fit is shown as Pawley, without phase amounts. Because the imported answer is the fit's own phase list, the check that the answer matches its fit is marked not applicable.

**BGMN or Profex.** Point `--run-dir` at the folder with the `.sav` control file and its `.lst`, `.dia` and `.par` outputs, or at a Profex project `.zip`. If the folder holds several stages, name one with `--control`.

```sh
PYTHONPATH=src uv run --project launcher python -m phaseeval.workbench.cli import-bgmn \
  --case-dir harness/examples/dev006/input --run-dir harness/examples/dev006/output/cod-precursors/fit \
  --control DEV006_rietveld.sav --case DEV006
```

**GSAS-II.** A `.gpx` file is a Python pickle, so opening it can run any code the file contains. PhaseEval never opens one in its own process:

- `import-gpx` reads the project with your GSAS-II inside a [bubblewrap](https://github.com/containers/bubblewrap) sandbox: no network, an empty environment, only the Python runtime and GSAS-II mounted read-only, and one small temporary folder writable.
- The reader's output, disk use, file sizes and memory are capped, and the read is killed after 300 seconds.
- Shared memory and the number of processes are only ended by that deadline. This is a local command you run yourself, so a hostile project can use your free memory and process slots for up to 300 seconds before it is killed.
- It needs Linux with `bwrap` on a merged-`/usr` layout (Debian and Ubuntu since 2019, Fedora, Arch). Elsewhere, including macOS, Windows and Alpine, it refuses and never falls back to opening the file directly.
- Of what the project says about itself, only the GSAS-II version is kept. No user name, host name or path reaches the store or an export.

Set `PHASEEVAL_GSASII_SOURCE` to your GSAS-II source folder (the one holding the `GSASII` package), and `PHASEEVAL_GPX_PYTHON` if GSAS-II needs a different Python. GSAS-II is your own install under its own licence; PhaseEval neither includes nor downloads it.

```sh
export PHASEEVAL_GSASII_SOURCE=/path/to/GSAS-II/source
PYTHONPATH=src uv run --project launcher python -m phaseeval.workbench.cli import-gpx \
  --case-dir cases/my-case --project my-refinement.gpx --case MY001 --phase "Nickel oxide=cod_1010093"
```

Each command prints the snapshot id it queued. Add `--store PATH` to use a separate store, as with `import`. Then open PhaseEval with the launcher and review it in the browser. `export` carries it like any other run.

## From failure to fix

```bash
PYTHONPATH=src uv run --project launcher python scripts/failure_brief.py EXPORT_DIR [--run ID] [--out brief.md] [--json]
```

The brief shows how one run failed: the case and model, each workflow step's outcome (pass, fail or unassessed) and the source that decided it (deterministic check, model judge or human label), the recorded evidence behind each failure (residual peak height, Rwp, answer against the cited fit), any reviewer critique, and a "Where to look" line that points each failed step at a harness tool call or at the model's final answer. Fields the records lack are named in the footer, not filled in.

A human expert or another agent can read the brief (or its `--json`) and change the harness or retrain the model. The same cases can then grade the change. Example: `docs/examples/failure-brief/`.

## Scientific environment and RL readiness

The public runner now records frozen input identities, bounded tool observations, episode endings and incomplete costs. The [fixed-attempt profiler](rl/README.md) preserves failed and missing trials and keeps withheld scientific rewards unknown.

The [GIWAXS development environment](harness/giwaxs/README.md) extends that runner to detector images, reciprocal maps and declared profile extraction, and exports an inspectable owner method packet. Scientific rewards, expert qualification and live-model usability remain unestablished.

Private Verifiers training environments (targeting prime-rl first, with Miles as fallback) live outside this public repository. Expert outcome labels, reward qualification, independent evaluation cases and an actual scientific optimizer update remain prerequisites; no one-click training release is promised. Historical private Verifiers wrappers and the public replay scorer are documented in [`rl/`](rl/).

## What AgentXRD does

AgentXRD takes a powder pattern and the sample's declared precursors. A language model (in the bundled runs, Qwen3.6-27B on our own GPU) searches a crystal structure library for candidate phases. It runs Rietveld refinements in BGMN through recorded tool calls. It then reports the phases, their amounts and the fit it relied on.

A low fit statistic does not prove that the phase list is right. Someone who knows diffraction still has to look. PhaseEval is where they look.

## What PhaseEval does

- **Triage.** PhaseEval reads each answer's checks and routes it to an expert when a check flags it. One check is a residual peak at or above 5 percent of the strongest net peak. Another is an answer that differs from the fit it cites. Weaker residual peaks are listed for review. The routing threshold is provisional.
- **Expert review.** The review page shows the evidence first: the fit with unexplained peaks marked, each phase's calculated peaks, and chemistry evidence per phase (charge balance, distance from the convex hull with its source, element balance). The agent's write-up comes next, then a rubric. The rubric asks whether each phase is supported by the pattern and chemically plausible for the sample, whether the amounts are defensible on their stated basis, and whether the fit supports the conclusion. For a rater who has not seen it, the server withholds the reference answer until it has stored that rater's sign-off.
- **Refit.** The expert can remove a phase or add one and refit in BGMN. The refit appears as a child attempt beside its parent. A DEV006 refit takes about two minutes at 8 threads.
- **One-click report.** After their sign-off, the rater can download an analysis report and the raw files. The report states how the server recorded the sign-off, for example "owner, revealed".
- **Scorecard.** The scorecard shows every agent run step by step: phase search, phase selection, refinement setup and convergence, quantification, and final answer. Each step reads pass, fail or unknown, and names the source that decided it: a deterministic check, a published reference answer, a model judge or an expert label. This repository ships no reference answers and no labels. On the bundled data only the refinement step is decided, by its check, and the other steps read unknown.
- **Qualification.** Eligible expert judgments become qualification cases, and a model's answers are graded against them with accepted and rejected rates kept apart. Qualification needs expert labels. The bundled demo has none, so this repository shows qualification only in its code.
- **Export.** Episodes, answer snapshots, labels and step feedback export as versioned JSON lines with JSON Schemas in `schemas/` and a validator in `scripts/workbench/validate_eval_dataset.py`.
- **Review timing.** Expert records carry `review_id`, `started_at_utc`, `ended_at_utc` and cumulative `active_seconds`. The browser counts while the loaded review is visible and focused, stopping after 120 seconds without input. It checkpoints about every 15 seconds, on leaving the review and with each save. The header shows counting/paused and saved/unsaved status. Enable review storage in **Participation choices** to save PXRD timing. Time accumulated while storage is refused is discarded. GIWAXS owner timing stays in the owner's review download.

Timing measures browser activity, including unfinished reviews. It excludes work outside the browser and is not verified labor. Historical records have unknown timing. For totals, use one row per reviewer and `review_id` in `review_sessions.jsonl`; do not sum the cumulative copies attached to judgments and corrections. The scorecard's existing expert wall time remains a separate first-to-last-record estimate.

Dataset exports apply the reviewer's current data-use permissions. A timed episode without permission for the requested use is excluded whole, preserving its record identities. The low-level `python -m phaseeval.workbench.exports` output is a private replay archive, includes stored timing and has no declared downstream use.

## Install and run

PhaseEval runs on macOS and Linux. The Windows launcher is included but has not been tested. The first start needs an internet connection. It installs [uv](https://docs.astral.sh/uv/), the Python manager PhaseEval runs on, if uv is missing, and uv then installs Python 3.12 and the locked dependencies into the repository's `launcher/.venv`.

To run PhaseEval by double-click:

1. Download this repository and unzip it, or clone it with git.
2. Open the folder and double-click the launcher for your system:
   - macOS: `PhaseEval.command`. If macOS blocks it, right-click it, choose **Open**, then confirm.
   - Linux: `phaseeval.sh`. To add PhaseEval to the app menu, run `./phaseeval.sh --install-desktop` once.
   - Windows: `PhaseEval.bat`.
3. Wait for your browser to open on the PhaseEval review queue. You are signed in already. The **Scorecard** link opens the aggregate results.

To install and run from a terminal in one line:

```sh
git clone https://github.com/gabegraves/phase_eval.git && cd phase_eval && ./phaseeval.sh
```

A terminal window stays open while PhaseEval runs. To stop PhaseEval, close that window or press Ctrl+C in it. Double-clicking the launcher again while PhaseEval runs opens a new browser tab on the running server.

The launcher serves on `127.0.0.1` only, from the first free port from 18800. It creates fresh sign-in tokens on every start, keeps them in its state folder with owner-only permissions, and deletes them on stop. A one-time code, valid for 120 seconds, signs the browser in with an HttpOnly session cookie. Bearer tokens stay on the server. The local launcher does not implement production email/password accounts. To change the port, the data or the BGMN location, edit `launcher/phaseeval.toml`. Each setting is explained in that file.

### BGMN

Refits need BGMN, a Rietveld refinement program by J. Bergmann (http://www.bgmn.de). BGMN is third-party software with its own terms, so this repository does not include it. PhaseEval looks for BGMN in `~/.axa/bgmn`, in a Profex-BGMN install and on your `PATH`. If none is found, PhaseEval downloads BGMN on first use into `~/.axa/bgmn` from the mirror that the [DARA](https://github.com/CederGroupHub/dara) project uses. If the download fails, PhaseEval still runs, and the refit buttons are turned off with a note that says how to install BGMN. To turn the download off, set `bgmn = "none"` in `launcher/phaseeval.toml`.

## Run your own agent

You can run your own agent on your own case and review the run in PhaseEval. The import and export commands work offline and make no network calls.

1. Run the agent on your case. Point `--base-url` at your own model server.

   ```sh
   PYTHONPATH=src launcher/.venv/bin/python harness/agent/run_agent.py --input-dir cases/my-case --case MY001 --base-url <your model server>/v1 --model <your model> --out jobs/my-job/r1
   ```

2. Import the run into your local PhaseEval store. This is the store the launcher serves.

   ```sh
   PYTHONPATH=src uv run --project launcher python -m phaseeval.workbench.cli import --case-dir cases/my-case --run-dir jobs/my-job/r1 --case MY001
   ```

   A case of your own needs no labels. If the case folder has no `case_labels.json` or `custody.json`, the import marks it as a user case with no reference answer and no labels, and prints a note that says so. The import refuses a run whose files do not hash to the case's manifest. It also refuses an answer that names a phase outside the case's candidate library.

3. Open PhaseEval with the launcher and review the run in the browser. Then export the store.

   ```sh
   PYTHONPATH=src uv run --project launcher python -m phaseeval.workbench.cli export --out export
   ```

   The export is a dataset folder. Its episodes are in `export/episodes.jsonl`. It carries no local paths and no network addresses. This export holds every run in the launcher's store, including the six bundled demo runs. To share only your own runs, import them into a separate store as well and export that one:

   ```sh
   PYTHONPATH=src uv run --project launcher python -m phaseeval.workbench.cli import --case-dir cases/my-case --run-dir jobs/my-job/r1 --case MY001 --store my-runs/store
   PYTHONPATH=src uv run --project launcher python -m phaseeval.workbench.cli export --out export --store my-runs/store
   ```

   Check the export against the published schemas:

   ```sh
   PYTHONPATH=src uv run --project launcher --with jsonschema python scripts/workbench/validate_eval_dataset.py export
   ```

4. Submit the run if you want to share it.

   ```sh
   uv run --project launcher --with huggingface_hub hf auth login
   PYTHONPATH=src uv run --project launcher --with jsonschema --with huggingface_hub python scripts/submit_run.py export/episodes.jsonl --name <your handle> --i-hold-the-rights
   ```

   This uploads the file to a public Hugging Face dataset as a pull request. The maintainers review it before it is merged.

## What is measured and what is not

The bundled data are six AgentXRD runs by Qwen3.6-27B: three on DEV006 and three on DEV102. All six answered within the 3,440-second budget. All six reported the phase list of the published reference.

On DEV006, the eight-minute scan of an unheated mix of NiO, Li2CO3 and Bi2O3 from the DARA benchmark, the Qwen answers leave a residual peak at 23.95 degrees. Its height is 3.18 percent of the strongest net peak in all three runs. At that angle the three precursors contribute almost nothing to the fit. The check lists the peak for review. It is below the 5 percent routing threshold, so triage does not route this case. DARA's own first solution reported Bi2CO5 there, and the published reference omits it. Whether Bi2CO5 is present is an expert call. PhaseEval scores none of these answers.

At 5 percent of the strongest net peak, the K2 check flagged 21 of 25 reference-list near misses and 1 of 33 reference-list matches. These figures come from a private research note that is not yet published. They were measured on seven scans from one instrument. The threshold was chosen on those same scans.

We do not claim:

- that Bi2CO5 is present in DEV006;
- that any agent is more accurate than another (three runs per case is no accuracy comparison);
- any learning gain or training result (no model was trained on this data);
- any agreement between a model judge and experts, or any calibrated judge performance;
- held-out accuracy, routing recall or a qualification pass rate;
- scientific validation of any analysis;
- that review timing is verified working time, or that it shows time saved: it is the browser's own activity estimate;
- that blindness is proven over the whole server. Property-based regression tests check that no reference answer or other rater's label reaches a blind rater's view on the routes they cover.

## Data

`data/dataset-v0-public/` is the public export of the six Qwen runs. `data/README.md` describes each file, how the records were made, and what is missing. The demo store that the launcher unpacks on first start, `launcher/demo/phaseeval-demo.tar.xz`, holds the same six runs rebuilt as a review store, with a public-scope export of that store beside it. The rebuild gives the snapshots new digests, so the two exports hold the same runs under different digests.

The data contain no expert labels, no model-judge labels, no sign-offs and no reference answers. The labels you make in the demo stay in your own state folder.

`data/workbench/cases/` holds the three scans the demo cases use: DEV001 and DEV006 from the DARA benchmark, and DEV102 from the Precursor Genome release. Both sources are CC BY 4.0. `NOTICE` gives the full attribution.

## Run the tests

From the repository root, after the launcher has run once:

```sh
uv run --project launcher --with pytest --with hypothesis --with jsonschema python -m pytest
```

## References

- The A-Lab paper: Szymanski et al., "An autonomous laboratory for the accelerated synthesis of inorganic materials", Nature 624, 86-91 (2023), https://doi.org/10.1038/s41586-023-06734-w
- The critique of its phase calls, and the source of the quote "no value of Rwp or χ2 alone can ever be sufficient to conclude that a model is even approximately correct": Leeman, Liu, Stiles, Lee, Bhatt, Schoop and Palgrave, "Challenges in High-Throughput Inorganic Materials Prediction and Autonomous Synthesis", PRX Energy 3, 011002 (2024), https://doi.org/10.1103/PRXEnergy.3.011002
- DARA benchmark data (the demo scans), CC BY 4.0: https://doi.org/10.5281/zenodo.17410051
- Crystallography Open Database (the open structures), CC0: https://www.crystallography.net/cod/

## License

PhaseEval is licensed under the Apache License 2.0 (see `LICENSE`). `NOTICE` lists the third-party code and data in this repository and their licenses: DARA code (MIT), the DARA benchmark scans and the Precursor Genome scan (CC BY 4.0), Crystallography Open Database structures (CC0), and Materials Project hull values (CC BY 4.0). BGMN is not included.

## Citation

If you use PhaseEval, cite this repository:

```bibtex
@software{phaseeval2026,
  author = {Graves, Gabe},
  title  = {PhaseEval: Expert Review Eval Environment/Interface for Agentic XRD Analysis},
  year   = {2026},
  url    = {https://github.com/gabegraves/phase_eval}
}
```

If you use the bundled scans, also cite their sources as listed in `NOTICE`, including the DARA paper: Chemistry of Materials 38, 1364 (2026), https://doi.org/10.1021/acs.chemmater.5c02820.
