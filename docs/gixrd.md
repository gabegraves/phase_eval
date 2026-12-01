# GIXRD workflow

PhaseEval's GIXRD workflow lets a diffraction expert inspect a measured grazing-incidence X-ray diffraction (GIXRD) profile of a film, change the analysis, rerun it, compare attempts and record judgments with reasons. Agents call the same analysis route. GIWAXS detector-image review stays a separate, optional workflow at `/workbench?kind=giwaxs`.

## Run it

```sh
./phaseeval.sh --open gixrd
```

The browser opens `/gixrd` signed in as the owner. Without `--open gixrd` the launcher opens the review workspace as before, and `/gixrd` is linked from the owner navigation.

## Public measured demonstration

The primary demonstration is a measured public scan: specimen DG_E3b of Jäker, Koziej, Detlefs, Aegerter, Fonjallaz, Städler and Kyburz (2022), [Zenodo 10.5281/zenodo.6560384](https://zenodo.org/records/6560384) v3, `GIXRD.zip`, CC-BY-4.0. Install it into a store once:

```sh
PYTHONPATH=src uv run --project launcher python -m phaseeval.gixrd_public \
  --archive GIXRD.zip --cifs DIR --store STORE
```

- `GIXRD.zip` is the Zenodo archive. Its SHA-256 and the hashes of the four members used are pinned in `src/phaseeval/gixrd_public.py`. A different file is refused.
- `DIR` holds `hematite-COD9000139.cif` ([COD 9000139](https://www.crystallography.net/cod/9000139.html), Blake et al. 1966) and `SnO2_COD1000062_sg136.cif` ([COD 1000062](https://www.crystallography.net/cod/1000062.html), Baur and Khan 1971). Their hashes are pinned too.
- `STORE` is the workbench store root, for example the launcher's demo store. The command prints the measurement digest. `/gixrd` lists the measured demonstration first.

What the demonstration holds:

- The measurement is the original XRDML file `Raw Data/Fe2O3/DG_E3b_CoFe2O4_700C_GIXRD_withoutslit.xrdml`: one 2Theta scan, 700 points from 10.05 to 79.95°, fixed Omega 0.700°, counts unchanged, Cu Kα1 1.540598 Å and Kα2 1.544426 Å with ratio 0.5. File comments, calibration offsets and sample offsets are recorded, not applied.
- The depositor's CSV and XY exports, `Labelling_Description.rtf` and the two CIFs are kept byte for byte, downloadable from **Provenance and scope**. The install checks that the CSV and XY rows equal the XRDML scan at every point.
- The specimen is labeled from the depositor's note: the file name says CoFe2O4, and the note says this sample is Fe2O3 after calcination at 700 °C. The publication describes FTO-coated glass substrates. This is published context, not an independent phase identification, and never an expert label.
- Reference positions are selected CIF-derived lines: pymatgen `XRDCalculator` d-spacings at Kα1 over the measured range. The generator drops reflections with negligible calculated powder intensity, so the lines are not an exhaustive list. Calculated intensities are not used. A test regenerates every line from the pinned CIFs. Cassiterite is a possible comparison for the FTO layer, not proof that the layer is pure SnO2.
- The data has been public since 2022. It is an interactive demonstration only: not a benchmark, evaluation, training or scientific acceptance record, and never a clean holdout.

The synthetic example stays available under **Open the synthetic example**. It installs a generated profile with invented phases, labeled synthetic on the page, in the record and in the export. It exists for software tests, not for evaluation, training or scientific claims.

## Supported scope (`gixrd-profile.v1`)

- One reduced 1D intensity profile from a fixed-incidence grazing-incidence detector scan. The import records missing geometry or incidence as unknown. This does not establish that the scan fits the supported scientific method.
- The axis is 2θ in degrees with the X-ray wavelength in Å, or the scattering-vector magnitude q in Å⁻¹.
- For 2θ input, q = 4π sin(θ)/λ. For a Kα1/Kα2 source λ is Kα1, the counts hold both lines, and Kα2 is not stripped. PhaseEval applies no refraction, footprint, absorption or incidence-angle correction. The import records whether the source says it applied a refraction correction.
- q is not split into in-plane and out-of-plane components.
- 2D detector images and profiles reduced from them belong to the GIWAXS workflow. X-ray reflectivity is not supported.

Refused input: a missing or unknown axis column, non-numeric, Boolean or non-finite values, an axis that repeats or decreases (PhaseEval does not sort data), fewer than 16 or more than 100,000 points, 2θ outside 0 to 180°, a 2θ profile without a wavelength, a wavelength that disagrees between file and form, a unit other than degrees, and a file above 8 MB. Each refusal names the line or field to correct.

The November 11, 2026 build permits null geometry under `gixrd-measurement.v1` and `gixrd-review-export.v1`. Older readers can reject these records.

## Input formats

The format is chosen explicitly. PhaseEval never infers the axis, unit or geometry from a file name or from the values.

**CSV.** Lines that start with `#` are comments. The first other line is the header. It names the axis and its unit:

```text
# Instrument export, film sample S-12
two_theta_deg,intensity
10.00,2814
10.02,2790
```

The other supported header is `q_inv_angstrom,intensity`.

**Atomscale XRD JSON.** The XRD response shape documented at `docs.atomscale.ai/api-reference/spectroscopy/xrd` (checked 2026-11-05): `two_theta`, `two_theta_unit`, `intensities`, `wavelength_angstrom`, `data_id`, `id`, `last_updated`. The response carries no geometry, so the import records supplied incidence and refraction facts, or their omission. Source `detected_peaks` stay in the stored original file and are not used. PhaseEval makes no call to Atomscale.

**PANalytical XRDML.** One measurement with one completed scan whose `scanAxis` is `2Theta`, 2Theta start and end positions in `deg`, an optional fixed Omega `commonPosition` in `deg`, one intensities array in `counts`, beam attenuation factors of 1 when present, and a stated Kα1 in Å (Kα2 and its ratio are kept when stated). When both values exist, the form angle must equal the file's Omega. The file supplies a missing form angle. Missing Omega remains unknown. 2θ values are the n equally spaced positions from start to end, the XRDML convention, and the record says so. Refused: other scan axes (including `Omega-2Theta` reflectivity and coupled scans), moving Omega, several scans or measurements, list positions, other units, non-unit attenuation, incomplete scans, and documents that declare a DOCTYPE or entities. Namespace handling follows AgentXRD's `xrdml.py`; its fallback to the first axis and its counts-only reading are not used.

**Context fields.** Specimen (what the sample is) and source (where it came from), the scientific question, incidence angle, refraction status, wavelength, instrument, and substrate material and orientation. A field left empty is recorded as not supplied, never as zero.

**Reference positions.** One phase per line, with d-spacings in Å and optional hkl:

```text
zno | ZnO wurtzite | film_candidate | <your reference entry> | 2.814 100, 2.603 002, 2.476 101
si  | Si substrate | substrate      | <your reference entry> | 3.1355 111
```

The roles are `film_candidate` and `substrate`. Positions come from the source the expert names. The import does not compute them from structures. Calculated positions can carry their generation record (structure file and hash, tool and version, wavelength and limitation), as in the public demonstration. An unedited phase keeps that record when the expert edits other lines.

## Analysis

Each run takes the resolved settings, records every default it used, and stores a new attempt linked to the attempt it changed. The page enters the region on the plotted axis. A measured 2θ scan opens in 2θ. A region entered in 2θ converts to q with Kα1, and an untouched value keeps its exact stored q.

| Setting | Meaning |
| --- | --- |
| Region start, end | Analysis region, stored in q (Å⁻¹). Data outside it is shown, not analyzed. Reference positions count as inspected only between the first and last measured points inside it. The result records the requested and the observed region. |
| Background | `rolling_minimum`: minimum, then mean of those minima, over a window of ±window/2 in q around each point (the result records the fewest and most points per window); `polynomial` (order, clipping passes); or `none`. |
| Min prominence | Fraction of the net intensity range in the region. |
| Min width (Å⁻¹) | Width at half prominence (`scipy.signal.peak_widths`, rel_height 0.5), interpolated to q. |
| Min separation (Å⁻¹) | Between refined peak positions in q. Of two closer peaks the more prominent stays. |
| Tolerance \|Δq\| (Å⁻¹) | A reference position within this distance of a peak counts as a position match. |
| Strong line from (%) | For a reference with calculated intensities: a line at or above this percent of the reference's strongest calculated line is a strong line. Default 20. |
| Detection limit (standard errors) | A strong line with no peak is absent when the signal at its position stays below this limit. Default 3. |

Peak detection finds candidates with `scipy.signal.find_peaks` by prominence, then applies the width and separation limits in actual q coordinates, so a nonuniform axis cannot loosen them. The result records how many candidates each limit removed. The peak position is the three-point parabolic vertex. Each peak lists every reference position within tolerance. For a Kα1/Kα2 source, each reflection is also compared at its Kα2 position; a peak near only a Kα2 position is labeled so, and Kα2 positions never count as matched positions. A peak without any reference position is marked unexplained.

Every result records its tool: `src/phaseeval/gixrd.py` source SHA-256, the Git commit when available, the analyzer version, and the numpy and scipy versions. Attempts made before this identity existed keep the identity they recorded. The comparison of two attempts lists changed settings, a changed tool, peaks found in both (paired within the smaller tolerance), peaks found in only one, match counts per reference, and unexplained peaks. It describes differences only.

Limits that the page, the record and the export state:

- A position match supports a hypothesis. It does not identify a phase.
- Reference positions are a supplied selection. Film texture can suppress reflections. A reference position without a peak does not refute a candidate.
- Calculated intensities only say which lines are strong. No measured intensity ratio, phase fraction, texture, strain, thickness or crystallite size is computed.
- Absent strong lines weigh against a candidate. They do not exclude a strongly textured film.
- Default settings are software starting values, not validated scientific thresholds.

### Coverage and absent strong lines

Analyzer version 3 adds two results to every attempt. Attempts stored earlier keep their bytes and show neither.

- **Coverage** is the share of the analyzed region that lies within the match tolerance of some reference position: the union of the ±tolerance windows, divided by the region width. It says how often a peak anywhere would match by chance. Each reference has its own coverage, and the result has one for the whole reference set. With many low-symmetry references coverage approaches 1, and a position match then carries little information. The page says so from 50%.
- **Absent strong lines.** A reference whose reflections carry `relative_intensity` (calculated powder intensity, in percent of its strongest line) has its strong lines tested. A strong line with a peak inside the tolerance is `matched`. Otherwise the mean intensity within ±tolerance of the position is compared with the median of the points 1.5 to 5 tolerances away, in standard errors; the noise is 1.4826 × MAD of the first differences / √2 over ±5 tolerances. Below the detection limit the line is `absent`. At or above it, with no detected peak, it is `not_assessable`: a shoulder, a neighbor's tail or a peak below the detection settings. Too few points is also `not_assessable`. The result records the rule with the values used.

References without calculated intensities, such as hand-entered positions, get coverage and no absence statement.

## Structure library

`PHASEEVAL_GIXRD_STRUCTURES` names a folder with `structures.json` and the structure files it lists. Each entry has an id, a readable name, the file name and its SHA-256, the source, the attribution, the license and an optional note. Use open sources only, for example the Crystallography Open Database or an open-access publication. The server verifies every file hash when it opens the folder.

```json
{"schema_version": "gixrd-structure-library.v1", "entries": [
  {"id": "hematite-cod9000139", "name": "Hematite α-Fe2O3", "file": "hematite-COD9000139.cif", "sha256": "…",
   "source": "https://www.crystallography.net/cod/9000139.html", "attribution": "Blake et al. (1966)", "license": "COD open data (CC0)"}]}
```

- `GET /api/attempts/gixrd/structures?elements=Ba,Zr,S,O` lists the entries made only of those elements, so the binary sulfides and oxides come back with the ternary phase. It returns names, formulas, space groups and sources, and no reflections.
- An analysis request can carry `library: {"structures": [{"id": "…", "role": "film_candidate"}], "min_relative_intensity": 1}` in place of `references`. The server calculates each structure's powder lines for that measurement with pymatgen's `XRDCalculator`: at the measurement wavelength, inside the measured q range, with `relative_intensity` relative to the structure's strongest line at any angle. Lines below the cutoff are left out. The calculated reference set is stored with the attempt, with the structure file hash, tool version and cutoff of each phase.
- On the page, the reference section has a structure search. Chosen structures replace the reference positions of the next run.

A library entry is a candidate, not an answer, and the library does not hold every known phase. Calculated intensities are for a random powder.

## Judgments and records

A judgment names one attempt and the result hash on screen. A stored result that differs is refused as a stale page. Calls are per target:

- Reference: supported, not supported, or cannot assess.
- Peak: assigned (to a named reference), unresolved, not a reflection, or cannot assess.

Each call needs a reason, and the judgment needs an overall reason. When the expert compared two attempts, the judgment names the other attempt and a preference. An unsaved draft is kept in this browser per principal, measurement and attempt, so it survives a reload and other tabs see it, with one submission id. Every save carries the expert's cumulative review timing (`review-sessions/gixrd/…`). A judgment is a scientific judgment only. It grants no evaluation, training or other data use. Data-use decisions stay in `/data-review`.

Store layout under the workbench root. Every file is published once and checked against its digest on read:

```text
gixrd/measurements/<m>.json                          measurement record, named by its sha256
gixrd/attempts/<m>/<a>.json                          attempt record, named by its sha256
gixrd/requests/<m>/<principal>/<request_id>.json     retry key of each analysis request
gixrd/judgments/<m>/<principal>/<submission_id>.json judgment
blobs/<sha256>                                       original file, parsed profile, references, results, source files
```

`GET /api/attempts/gixrd/<m>/files/<sha256>` downloads one source file of the measurement byte for byte.

`GET /api/attempts/gixrd/<m>/export.json` returns the measurement, the original file text, every attempt with its result, the judgments and the review sessions (`schemas/gixrd-review-export.v1.json`).

## Agent API

All routes are under `/api/attempts/gixrd` and use `Authorization: Bearer <token>`. An agent needs a principal of type `agent` with the role `gixrd_analyst` in `principals.json`. Label-mode raters, model judges and services are refused. The pages are not blinded.

| Route | Owner | Agent |
| --- | --- | --- |
| `GET /tools`: scope and the JSON Schemas the server validates with | yes | yes |
| `GET /measurements`, `GET /<m>`, `GET /<m>/original`, `GET /<m>/files/<sha256>` | yes | yes |
| `POST /<m>/attempts` | yes | yes |
| `GET /structures?elements=` | yes | yes |
| `GET /<m>/attempts`, `GET /<m>/attempts/<a>`, `GET /<m>/compare?a=&b=` | all attempts | own attempts only |
| `POST /measurements`, `POST /synthetic-example` | yes | no |
| `GET`/`POST /<m>/judgments`, `/<m>/review-session`, `GET /<m>/export.json` | yes | no |

An agent never reads the expert's attempts, rationales or judgments. Its attempts record it as the actor.

```sh
curl -s -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"request_id": "run-1", "settings": {"q_min": 1.5, "q_max": 3.5}}' \
  http://127.0.0.1:18800/api/attempts/gixrd/$MEASUREMENT/attempts
```

The same `request_id` with the same body returns the stored attempt (`"replayed": true`). The same `request_id` with a different body is refused with 409. After a timeout, retry with the same `request_id`.

## Local model agent runs

The owner can start a development run of a local model on the open measurement from the "Local model agent" panel of `/gixrd` (`workbench/gixrd_agent.py`). Configure the model on the server before PhaseEval starts:

```sh
export PHASEEVAL_GIXRD_AGENT_BASE_URL=http://127.0.0.1:18942/v1   # loopback http only, for example an SSH tunnel to the rig
export PHASEEVAL_GIXRD_AGENT_MODEL=qwen36-27b                     # a model id the endpoint lists at /models
export PHASEEVAL_GIXRD_STRUCTURES=/path/to/structure-library       # optional: enables search_structures and library references
```

The browser never supplies an endpoint, and the page shows only the model id. The server sends no API key. A thread in the server process calls the endpoint and executes the model's tool calls (`get_measurement`, `read_profile`, `get_references`, `analyze`, `compare`, `submit`) through the same functions as the expert's page, as a principal that exists for that run only. That principal reads the measurement, its declared source context, its references and only its own attempts. It never reads expert attempts, judgments, review timing or data-use decisions. One run is active at a time. Each model request runs in a local worker process with a total time limit, no proxy and no redirects. Stop terminates that worker at once and records no answer; the model server can still finish a generation it started. Each run is bounded by model responses, tool calls, total time, time per model request, output tokens per response and context characters per request.

The run record (`gixrd/agent-runs/<m>/<run_id>.json`) is rewritten after every event. It keeps the visible model messages, the exact tool arguments and results, timestamps, input and result hashes, the system prompt, the tool schemas, decoding, budget and the served model's identity. Private reasoning is not stored. Status is `queued`, `running`, `completed`, `failed`, `cancelled` (stopped by the owner) or `interrupted` (the server stopped during the run). `completed` means the run ended under the harness rules, not that its conclusions are accepted. The agent's attempts appear in the attempt list, where the owner shows, compares, reruns and judges them. Owner-only routes: `GET /agent-config`, `POST`/`GET /<m>/agent-runs`, `GET /<m>/agent-runs/<run_id>`, `POST /<m>/agent-runs/<run_id>/stop`, `GET /<m>/agent-runs/<run_id>/trace.json` (`schemas/gixrd-agent-run.v1.json`). Runs are not sent to Langfuse or MLflow. A run grants no evaluation, training or other data use.

Harness version 2 changed two tools. `read_profile` states that `start` counts within the selected rows, and an empty page says why. `submit` gives the model the `assigned_to` rule as JSON Schema alternatives (`Claim.actor_schema`), the same rule the runtime enforces. Runs of versions 1 and 2 are not one cohort.

Harness version 3 changes three things. Range bounds the model can execute are exact: `q_range_inv_angstrom` in `get_measurement`, the `x` and `q` of `read_profile` rows, and the measured bounds in a refused-region message. Peak, reference and other diagnostic values stay rounded to 6 significant digits. `submit` is refused until a successful, unclipped `read_profile` page from an earlier model response of the run has returned at least one row inside the analyzed region of the submitted attempt. A page requested in the same response as `submit` counts for nothing, because the model wrote its conclusions before it received that page. Empty, refused, failed and clipped pages also count for nothing. This guarantees that native rows from that region were in the model request that produced the conclusions. It does not guarantee coverage of the whole region or of each peak, and it does not show that the model used the rows. The accepted `submit` result reports the region's rows and how many of them the run returned. `submit` also refuses an `assigned_to` that the attempt does not list in `explained_by` for that peak, and a `supported` reference that explains no peak of the attempt (`gixrd_review.check_consistency`). These checks compare claims with the analysis only, not with physical truth. `unresolved`, `not_a_reflection`, `cannot_assess` and `not_supported` stay open. Expert judgments do not use these checks, so an expert can record an alternative or a correction that differs from the analysis. Runs of version 3 are not one cohort with earlier runs.

After a run ends, the owner gives feedback on each tool call in **Steps**: acceptable, needs correction or can't assess, a reason and an optional correction. The page sends the run file's sha256, the turn and the call. The server copies the call's identity, argument and result hashes and the model request that produced it. Each save is published once under `gixrd/agent-runs/<m>/feedback/<run_id>/<principal>/`. It names the record it replaces, so earlier feedback stays as history. Feedback is method feedback, separate from scientific judgments, and the model never reads it. Owner-only routes: `GET`/`POST /<m>/agent-runs/<run_id>/feedback`, `GET /<m>/agent-runs/<run_id>/review.json` (`schemas/gixrd-run-review.v1.json`).

**Prepare data review packet** on a completed run freezes the measurement, its original file, profile, references and companion source files (byte for byte; a name a packet file cannot hold gets a generated `source-<n>` name), the run file, each agent attempt and result, and the owner's judgments and feedback on the run (`POST /api/attempts/data-review/from-gixrd/<m>/<run_id>`, `schemas/gixrd-run-review-packet.v1.json`). The owner decides in `/data-review`. The decision is `data-review-decision.v1`: evaluation use at most. A raw run is not an SFT selection, and RL stays on hold. A synthetic example cannot be approved. New feedback or judgments make a new packet, which inherits no decision. A changed run file or review record fails the packet's check. A decision starts no job.

## Review queue and model routing

`/gixrd` without a measurement opens the review queue on **Needs expert review**. Every agent run of every measurement waits in one queue (`workbench/gixrd_routing.py`, owner-only `GET /api/attempts/gixrd/routing` and `GET /<m>/agent-runs/<run_id>/routing`):

- **Needs expert review**: a judge model left a scientific or novelty question, found a missing observation, deferred, or reported a possible defect that the run record does not confirm; or the two judges disagree; or both agree the run fails.
- **Random audit**: both judges approve, and the run is in the audit sample.
- **Pending model review**: the run is live, or the panel is incomplete, or a stored assessment failed its checks. A stored answer of one judge stays visible while the other is missing.
- **Missing steps**: a completed run whose own system prompt required a step the agent did not receive before it submitted. A method failure, not an expert item. If a judge answer stored earlier asks a scientific or novelty question, the run goes to Needs expert review with both reasons.
- **Engineering**: the run record ends with `provider_error`, `harness_error`, `tool_error` or `interrupted`, or the run's prompt is not a template the step checks know (`step_contract_unknown`). An unknown run state stays pending. It is not put in this queue.
- **Stopped**: the owner stopped the run (`cancelled`, `stopped_by_owner`). Not a scientific result.
- **All runs** also holds model-approved runs not drawn for audit. Every queue count stays on screen, so an empty expert queue never implies that runs passed.

Route policy `gixrd-step-checks-then-panel-v3` decides in order: the run record, then the recorded-step checks (`workbench/gixrd_steps.py`), then the panel. The step requirements come from the run's recorded system prompt, which must match a known template with its budget numbers normalized. The harness 1 to 3 prompts say "Inspect the measurement context, the native profile and the supplied reference positions.", "Choose the analysis settings and run the analysis." and "Then call submit once, for the attempt your conclusions describe." So every run needs the three inspections, a successful analysis whose complete result names a stored attempt of the run and that attempt's stored result, and one accepted submission whose call, attempt and result match `run.submission` and the store. A refused submit the agent corrected is listed but does not fail the run. Comparing attempts is optional. A step counts only when a complete, well-formed tool result carrying its evidence reached the agent before the submitting response: a specimen with a label, a question and an explicit geometry state, including null; native profile rows of `[row, x, q, intensity]` with finite numbers; or reference phases with ids and positive `d_angstrom` reflections. Any tool that returns the same evidence counts. Refused, failed, unexecuted, empty, malformed and clipped results, results first seen in the submitting response, and mentions in the agent's text count for nothing. Harness 3 prompts also state the submit gate, so its runs are checked for profile rows inside the submitted attempt's analyzed region with the gate's own functions; harness 1 and 2 runs are not. Each check lists the calls it found and their state, and the record's `step_calls` keeps the calls the step checks name apart from the judges' calls. An unknown prompt is a gap in the step policy, not an agent failure. Step checks read only the run record and call no model. They are not scientific acceptance, a reward or data-use permission. Stopped, step-failed and unknown-contract runs get no judge review. A stored judge science or novelty question on a step-failed run still sends it to the expert, also when the other judge's answer is missing; a partial panel never approves. Answers stored on them earlier stay readable as history (`panel_used: false`) and do not route them. Panel policy v2 is unchanged, so its packets and answers are reused as stored.

The panel policy `gixrd-hindsight-independent-panel-v2` has two judges: Claude Opus 5.5 (`claude-opus-5-5`) through Claude Code signed in with the claude.ai subscription, and GPT-6-Astra (`gpt-6-astra`) through `codex exec` signed in with ChatGPT. Both answer the same packet independently. Neither sees the other's answer. Each judge has one answer slot, and a slot takes only its exact model. Any mechanical report, question, missing observation, deferral or disagreement goes to the owner, whatever the order of the judges. v1 (`gixrd-hindsight-local-teacher-v1`) showed the second judge the first judge's answer. Its packets no longer count. The audit sample is 10% of model-approved runs, with v1's seed, so each run keeps its draw. The draw comes from the measurement digest and the run id, and the packet stores it. This rate is a configurable operational sample, not a measured safety threshold, and a new rate is a new policy version. The route is uncalibrated: it is not scientific acceptance, an expert label, a reward or data-use permission. A run counts as reviewed when the owner's judgment is saved on its submitted attempt. A run without a submission counts as reviewed when the judgment is on one of its attempts. Call feedback never reviews a run. A run with no attempt stays open. Reviewed is not scientific acceptance.

### Automated judge reviews

The owner starts reviews from **Pending model review** (one run, or every eligible run), and can retry or cancel them there (`workbench/gixrd_judges.py`):

- `POST /api/attempts/gixrd/routing/judge-jobs` with `{"request_id", "targets": [{"measurement", "run_id", "run_sha256"}]}` (1 to 10 runs) answers 202 at once. Every target is checked first: a run that changed since the queue loaded is refused with 409, and so is a run that is not completed or misses a required step. A slot that holds an answer is not run again, a run with an active review reuses it, and the same request id returns the same jobs.
- `GET /api/attempts/gixrd/<m>/agent-runs/<run_id>/judge-jobs` lists the run's reviews. The queue and the run's route carry the newest one as `judge_job`.
- `POST /api/attempts/gixrd/<m>/agent-runs/<run_id>/judge-jobs/<job_id>/cancel` kills the judge process group. Once the cancel is acknowledged, no answer is accepted.

One worker runs the queue, one judge call at a time, each limited to 900 s and 8 MB per output stream. A job is `queued`, `running`, `completed`, `failed` (a judge has no accepted answer), `cancelled` or `interrupted` (the server stopped). Each judge slot reads `pending`, `running`, `completed`, `existing`, `failed`, `cancelled` or `interrupted`, with an error kind: `auth`, `rate_limited`, `timeout`, `unavailable`, `isolation`, `identity`, `invalid_output`, `stale` or `provider_error`. A failed or interrupted judge leaves its slot empty for a retry. Nothing is treated as a pass.

Each judge reads only the packet's `input.json` on stdin, with `prompt.txt` as its system prompt and `response-schema.json` as its output schema. It runs in an empty temporary directory, with an environment of `HOME`, `USER`, `LOGNAME`, `LANG`, `TMPDIR`, `PATH` and `TERM` only. No API key or base URL passes. Before the call, `claude auth status` must show a claude.ai login and `codex login status` must show ChatGPT. Claude Code runs with `--safe-mode --tools '' --strict-mcp-config --mcp-config '{"mcpServers":{}}' --no-chrome --no-session-persistence --setting-sources '' --disable-slash-commands`. Its stream must show `apiKeySource: none`, no tool but the built-in structured output, no MCP server and the model `claude-opus-5-5` on `firstParty`. Codex runs with user config, rules, project docs, tools, MCP, skills, plugins and web search disabled, with the prompt as the base instructions of a one-model catalog. It runs inside a Seatbelt profile that denies reading `~/.codex/AGENTS.md`, because Codex otherwise sends that file. A loopback check of the exact invocation must first show a request for `gpt-6-astra` with no tools and only the prompt and the input. Codex events report no served model id, so the Astra identity is the verified requested model. The answer must be one completed final message, equal to the output file.

Every judge attempt writes `gixrd/routing/<m>/<run_id>/executions/<execution>.json`: the raw final answer, the CLI and its sha256, the invocation (prompt and schema named by sha256), the checks, and usage. It holds no credential, private reasoning or reasoning summary. The answer is then validated and stored through `gixrd_routing.submit` with provenance `subscription_cli`. Jobs are `gixrd/routing/<m>/<run_id>/jobs/<job_id>.json`.

The packet holds the run's messages, tool calls, results and tool schemas only. It never holds expert attempts, judgments, feedback, review timing or data-use decisions. The agent's tools never read routing.

The data review packet freezes the route as `model-routing.json` (`schemas/gixrd-run-routing.v3.json`). Packets frozen earlier hold `schemas/gixrd-run-routing.v1.json` or `v2.json` and still verify. Check G2 asks for feedback on the calls the judges or the step checks name, not on every call. G2 and G5 stay `MISSING_EVIDENCE` while model review is pending, because missing model review is not review. Approval still needs the owner's judgment on the submitted attempt.

## Judge calibration

`/gixrd/calibration` compares the panel's stored run-level method assessments with blind expert method reviews of the same runs (`workbench/gixrd_calibration.py`). It measures method and routing agreement. It does not measure phase-identification accuracy and is not claim-level calibration: the judges give one overall `Assessment` per run, and no historical judge answer, packet or schema changes. Nothing on this page calls a model, changes a route or policy, grants data use, or starts an evaluation or training job.

1. **Fix a cohort (owner).** Select runs, declare one specimen group per measurement (`declared`, or `unknown`, which is reported as a limit), describe the independence limits and the exposure history, assign reviewers and set how many counted reviews a run needs. Every run of a measurement joins its group, so reruns stay together, and a measurement keeps one group across cohorts. A run whose route did not rest on a complete, current panel after passing the step checks stays in the cohort as an exclusion with its route and reason. A cohort holds one route policy, panel policy, prompt, schema, actor model, harness and tool version. The route record of each run is stored at freeze. Same name and body replay the cohort; another body under the name is refused. Fixing a cohort is selection, not evaluation. Cohorts are owner-targeted development cohorts: held-out qualification is shown as not established.
2. **Review collection (owner).** A real cohort is served to reviewers only while its source packet (`gixrd-calibration-source-packet.v1`, prepared from the cohort page) holds the owner's latest `approve_evaluation` decision in `/data-review`. The packet binds the cohort, each run, its frozen trace and routing record, and every scientific source a reviewer sees: the measurement record, the original file, the parsed profile, the supplied references and the attached source files. This decision permits collecting and storing reviews only. It applies only while every frozen run and source of the cohort still verifies: one changed run or source stops review and comparison for the whole cohort, and the report shows why instead of a smaller denominator. A run-level packet decision never stands in for it. Synthetic cohorts make no packet and prove the software only.
3. **Review (assigned reviewer).** A reviewer needs a `rater` credential, assignment, and a permission record allowing participation and internal evaluation. The reviewer sees the run's recorded trace and task without the agent's identity, the native profile and the supplied references, in a per-reviewer order. Each assigned run is named only by the reviewer's own random key; the server keeps the mapping, so no reviewer response, URL, saved-review answer or error carries the run id, run version, judge packet or cohort. Reviewer routes never read the routing queue, routes, judge answers, owner records or other reviewers' records. The reviewer saves an `Assessment` with the judges' own checks, a required prior-exposure declaration and review timing. A revision names the review it replaces. Recorded exposure is monotonic: once a reviewer records exposure for a frozen run, every later review of that run by that reviewer, in any cohort and under any later judge packet, is exposed and never counts; an earlier blind review stays blind. The judges read the frozen packet only, so this is expert review on the same run, not an identical-information comparison. Analysis corrections stay in the GIXRD workflow.
4. **Reference selection (owner).** After reviews exist, **Prepare a reference selection** freezes the current latest reviews as `gixrd-calibration-comparison-packet.v1`: the exact review digests with their earlier revisions, the source decision, the reference protocol and rule, and a statement that timing is descriptive only. `/data-review` shows each selected review with the reviewer, exposure, verdict, reason, cited events and a link to the run at the cited call. The owner's `approve_evaluation` decision there permits comparing exactly those records. A newer review or revision stays outside the approved selection until the owner approves a new one.
5. **Compare (owner).** A real cohort's report counts only the approved selection, while the latest source and comparison decisions are approvals, every included reviewer still permits internal evaluation, and the runs and sources verify. Otherwise every rate reads pending with the reason; a withdrawn permission never shrinks the approved denominator silently. The report counts, per run and per specimen group: wrong approvals, missed failures, unnecessary escalations, escalations among accepted runs, approved but unresolved, expert agreement, panel approval coverage over every selected run, each judge's verdicts against the expert reference, and expert review time. **Expert outcomes by routing reason** shows, for each pinned routing reason, how many runs the experts say hold, fail, leave unresolved or have not reviewed. For an escalated reason, "holds" means that escalation was not needed for that run; "fails" confirms a failure the panel already flagged and does not show that an expert was needed. The table changes no route. Judge tables come from the frozen slot, model and execution provenance; operator-attested imports and observed subscription runs are separate rows, and a later panel change never relabels them. A specimen group counts once when any of its runs meets a condition: the group event, not a run-level rate. No interval is shown, because an owner-targeted selection is not a random sample. **Save this report** stores it with every review, routing record and owner decision digest it read. The saved view keeps the historical numbers and shows separately whether the consumed decisions are still the latest approvals, whether permissions hold and whether records changed. The owner view rereads status every 15 s and shows when it last updated; it never refreshes the new-cohort form or a reviewer's form.

Only expert-kind reviews count: an assigned `rater` with current permission, no recorded exposure and the frozen evidence version. Owner-rater reviews and every review through the owner launcher's review mode are owner rehearsal, shown apart and never counted. Review timing uses the `gixrd` session kind with the packet digest as its snapshot.

The frozen tool evidence retains measurement, analysis-attempt and result digests. Reviewer access does not expose owner routes through those identifiers. The workflow does not rewrite recorded scientific evidence to remove them.

Review time includes distinct sessions named by saved records through the selected revision. It excludes draft sessions that never saved a review. It is not a measure of total expert effort or time saved.

### Reviewer-only launcher

An independent reviewer uses a separate launcher that signs in only that reviewer:

```sh
python src/phaseeval/launcher.py --config <config> --reviewer <rater-id>
```

The config's `tokens` must name a directory whose `principals.json` lists the reviewer as a `user` with the `rater` role and no `owner` or `owner_rater` role. To add an existing rater, add their principal id, type `user`, roles `["rater"]` and the sha256 of their token to that file; the reviewer launcher never reads any token file. The launcher keeps its state in `<state_dir>/reviewer-<rater-id>`, serves no owner sign-in code and no review-session token, and opens `/gixrd/calibration?mode=review`. Every browser tab of that port is the reviewer, with or without the review-mode header; any other mode value is refused, and owner routes stay refused. Sign in, sign out, new tabs and restarts behave as on the owner launcher, with the same loopback, Host and Origin checks. The owner launcher is unchanged.

Owner routes: `GET /api/attempts/gixrd/calibration/candidates`, `GET`/`POST .../cohorts`, `GET .../cohorts/<c>`, `POST .../cohorts/<c>/data-review`, `POST .../cohorts/<c>/comparison`, `POST .../cohorts/<c>/reports`, `GET .../cohorts/<c>/reports/<r>`. Reviewer routes: `GET .../review`, `GET`/`POST .../review/<key>`, `POST .../review/<key>/session`; the page sends the view's projection hash as the evidence version and timing snapshot.

## Decision tasks

A decision task is one small question cut from the analysis of one film. Staged tasks have deterministic answer checks. Combined film tasks keep answer correctness and evidence support separate. The code is `workbench/gixrd_tasks.py`.

| Stage | Answer | Pass |
| --- | --- | --- |
| `candidate_set` | A set of library structures, no larger than the task allows | The set holds every structure of the accepted key |
| `phase_decision` | A set of library structures, or "cannot decide" | The answer equals one accepted alternative |
| `discriminating_line` | A structure, an hkl, and present or absent | The answer equals one accepted alternative |
| `process_outcome` | Yes, no or cannot assess | The answer equals one accepted alternative |
| `film_decision` | Film phase and intended-phase outcome | One accepted combined alternative and the declared evidence requirements |

Rules:

- Every task route is owner only. The task runner supplies its selected task to the actor. Keys and owner decisions remain hidden.
- A key is a proposal. It states its basis: a depositor statement, software output or an expert analysis.
- Only the owner accepts or rejects a key, with a reason. The decision carries the owner's review timing, as a judgment does. The key of the latest accept decision grades. A proposed or rejected key grades nothing, and the answer is `ungraded`.
- The task text is what a solver is told about the sample. A key is refused when the task text of a `candidate_set` or `phase_decision` task names an accepted structure.
- A four-index hkl and its three-index form are the same reflection.
- An accepted key grants no data use. It is not an evaluation approval and not a training approval.

The GIXRD page shows the tasks of the open measurement to the owner, below the reference table. A proposed key stays closed until the owner opens it.

Routes, below `/api/attempts/gixrd/{measurement}`:

- `GET /tasks`
- `POST /tasks/{task_id}`
- `POST /tasks/{task_id}/keys/{key_id}`
- `POST /tasks/{task_id}/decisions/{decision_id}`
- `POST /tasks/{task_id}/grade`

### Blinded task runs

The owner can run the local model on one task (`workbench/gixrd_task_runs.py`). The run uses the execution loop, budgets and stop of the agent runs, with its own tools and instructions.

- The model receives the task title, context, question, answer form, and explicit `film_context` when supplied.
- A combined task states chemistry, intended process target, and substrate facts separately from deposited observed-phase labels. Null means not supplied.
- The intended target states the process objective. It does not state the observed phase.
- Combined answers preserve `cannot_decide` for phase identification and `cannot_assess` for process outcome.
- `get_measurement` returns the geometry, the X-ray lines, the axis ranges, the default settings and the scope. It leaves out the specimen label and source, the measurement question, the substrate record, the public source context, file metadata and the supplied reference ids.
- No tool returns the supplied reference positions. `analyze` takes library structures that the model chose, or the parent of an attempt of the same run. An analysis that would use the supplied references is refused.
- `submit` takes the answer and ends the run. An answer of another kind is refused and can be corrected. The run does not show whether the answer passes.
- New runs freeze the task, accepted key, decision, and grader before execution. The terminal save stores an immutable original receipt.
- Historical runs have no stored original grade. Reads report unavailable original identity and preserve the record bytes.
- Explicit regrades create separate immutable receipts. A read never replaces the original grade.
- Records are in `gixrd/task-runs/<measurement>/`, apart from the analysis runs. The review queue, routing, judge calibration and exports do not read them. One run of any kind is active at a time.
- A task run is a development run. It is not an evaluation, a reward or a training record.

Routes, owner only: `POST /tasks/{task_id}/runs`, `GET /task-runs`, `GET /task-runs/{run_id}`, `POST /task-runs/{run_id}/stop`.

Limits:

- The blinding covers what PhaseEval sends. A model can still know a public film from its profile.
- The staged tasks of one film are not independent. Do not supply sibling tasks or their answers to the actor.
- A `film_decision` task deliberately supplies the intended target beside phase identification. That target is an explicit input, not an observed-phase answer.
- The frozen owner review packet remains outside actor messages. Future exports must allowlist actor-visible fields.
- `task_sha256` identifies the exact task content. The owner-supplied `task_version` is a descriptive label.
- The page shows a task run as one row with its answer and grade. The step view of the agent runs does not open task runs; the run record opens as JSON.
- Substrate-line and texture stages are not built.

### Combined film grading

The actor receives explicit film inputs and task-declared evidence requirements. The intended target does not establish an observed phase.
An accepted key binds the exact task digest. Each accepted answer combines a phase set and a process outcome.
Structure order does not change a set. A solver cannot combine parts of different accepted alternatives for complete success.
Unresolved extra phases keep the result review pending. Candidate lists and fit quality cannot establish scientific success.
Missing powder lines do not prove phase absence in a textured film.

Each evidence requirement declares `criterion_id`, `decision`, `tool`, and `description` in the task.
Each key rule declares exact supporting `observation_sha256` values and their expert basis.
A rule can also declare `contradicted_observation_sha256` values. The two sets must be disjoint.
These hashes identify reviewed tool content. An attempt identifier establishes custody, not scientific support.
The hash removes the top-level `budget`, `attempt`, `parent`, `a`, and `b` fields.
The receipt retains the complete original calls, including those fields.

A submission cites `evidence: [{"criterion_id": "...", "tool_call_id": "..."}]`.
Call identifiers refer only to the current run. Each cited call must succeed in a strictly earlier assistant response than submit. The timestamp must also precede submission.
Missing, ambiguous, cross-run, unsuccessful, and future calls provide no support.
An unreviewed observation returns `cannot_assess`. Explicit reviewed contradictions return `no`.
An accepted observation returns `yes`. An omitted citation returns `missing`.
Absent evidence declarations leave scientific eligibility unresolved.

The grade separates phase correctness, process correctness, evidence support, workflow completion, operational status, and grading eligibility.
The answer preview route compares answer components without an executed trajectory. It remains ungraded and reports no workflow result or scalar.
A complete workflow requires an accepted combined answer and every declared supporting observation.
Flexible model criteria remain excluded. Method-routing calibration does not establish scientific-answer calibration.

The scalar contract is `appendix-e-proposal.v1`. It is not scientifically adopted.
Supported accepted decisions receive +1. Wrong confident answers and unsupported claims receive -1.
Unjustified abstentions and avoidable missing answers receive 0. Expert-accepted uncertainty receives +1.
The scalar is the mean of the two values. Scalar reward and complete workflow success remain separate.
The scalar requires two known decision values. Unknown support leaves an accepted positive claim unknown, while known wrong decisions retain -1.
Unknown scientific eligibility, infrastructure failure, mixed alternatives, and unadopted scientific rewards return null.
Avoidable actor omissions remain in run accounting. They do not become infrastructure failures.
Only keys with `reward_policy: "synthetic_fixture"` on explicitly synthetic fixture tasks can exercise the scalar.
Other keys use `unadopted`. Key acceptance and grade creation grant no data use and launch no job.

Receipts use `gixrd-grade-receipt.v1` in `gixrd/task-grades/<measurement>/<run_id>/<receipt_id>.json`.
The grader captures its source identity when its code loads. An original receipt must match the run's frozen contract.
The original uses `original.json`. Each receipt records the frozen contract, source bytes, evidence, hashes, and component grade.
New runs without an accepted key retain that original ungraded result after later key acceptance.
A later accepted key can grade only an explicit regrade or a new run.

Use `POST /task-runs/{run_id}/regrades/{receipt_id}` with `{}` for an explicit regrade.
The optional `timing` field carries cumulative owner review timing. The `original` receipt id is reserved.

## Not established

Software tests use the synthetic example, generated arrays and the public DG_E3b scan. They check custody, parsing and numerical behavior. They do not establish a phase identification, scientific accuracy, compatibility with a customer's GIXRD workflow, or any model capability. The agent route is tested with a test principal, and the local-model runner with a fake endpoint, not a model. No model run is recorded in this repository. Model runs on real measurements need separately approved data.

## Full analysis effort collection

The owner can collect reported effort at **Full analysis effort** on the GIXRD page.
Register an immutable proposed protocol before the first condition starts.
The protocol defines analysis scope, normal tools, general-assistant use, assisted tools, external work, compute measurement, and accepted quality.
Each assignment binds one measurement, exact task digest, reviewer, and ordered pair of conditions.
The protocol requires both assisted-first and unassisted-first assignments.
The server enforces the assigned order and permits one active measurement per reviewer.

The section shows **Baseline pending** before collection starts.
It shows **Baseline measurements in progress** after a condition starts.
Synthetic protocols carry a visible synthetic label.
Completed records retain reported active analysis, correction, external work, turnaround, compute evidence, and exact source hashes.
Correction time is part of full active analysis time.
Turnaround includes waits and is never a substitute for active work.

The server uses the latest cumulative checkpoint for each principal and review session.
It subtracts checkpoints captured at condition start.
Copies of timing on analysis actions and judgments add no effort.
Save the current checkpoint before collection starts and before completion.
The page saves this checkpoint through the existing review-session route.
Completed effort records freeze their checkpoints and totals.
Later checkpoints do not change a completed measurement.

Pause browser timing before external work.
Resume browser timing after external work.
External records require a tool, evidence, category, interval, and active seconds.
The server refuses overlapping external intervals and any overlap with a browser review-session interval.
This conservative check can refuse external work during an idle part of a long browser session.
Start a new browser session after that external work.
The page supports one external interval per completion.
The API supports multiple non-overlapping intervals.
Unknown compute values remain null.

The assigned reviewer records whole-result quality against the exact protocol, completion, result, and saved judgment evidence.
Quality decisions are unblinded self-assessments.
The measured reviewer sees the condition and decides quality.
An independent, blinded quality-review protocol remains a scientific decision before real collection.
Each revision retains its predecessor, and retraction removes the trial from accepted comparisons.
The immutable completion field `accepted_quality` records the state at completion and stays `pending`.
Use the summary trial's `quality_outcome` and `quality_history` for the current decision.

New quality decisions require the assigned reviewer's snapshot-bound `ReviewTiming`.
The page opens the completed analysis and starts a separate quality-review session.
Complete each active condition on that measurement before quality review.
The server refuses new quality decisions while the same reviewer has an incomplete condition on that measurement.
Exact retries return the saved decision without a new timing write.
After saving, canceling, closing the effort panel, or changing measurements, the page checkpoints quality timing and starts a generic session.
Each decision retains its cumulative timing in `quality_history[].record.request.timing`.
The existing `/{measurement}/review-session` route exposes the latest checkpoint for each session.
Count each reviewer and `review_id` once. Do not sum the cumulative copies on decisions.
Saved quality decisions identify sessions that analysis effort excludes.
The page does not restore those sessions for later analysis.
Quality-review timing does not change an immutable completion or its analysis duration.
Existing quality records without timing remain readable. Their missing effort remains unquantified.
The matched analysis comparison does not include later quality-review effort.
It does not establish total scientist effort saved.
Abandoned quality sessions without a saved decision remain unclassified overhead outside the matched comparison when no condition is active.
Damaged quality decision files stop effort starts and completions across protocols until their integrity is restored.

The server preserves all persisted completion records.
The server accepts no caller-supplied scientific-approval Boolean.
Each protocol reports matched pairs and excluded trials separately.
Owner readers receive the same denominators, while judgment routes retain each reader's own judgments.
Synthetic arithmetic stays inside its explicitly marked protocol item, and top-level synthetic savings remain null.
Reviewer qualification remains unestablished, and no public improvement claim is authorized.
Collection and read-only aggregation grant no evaluation, training, or job-launch permission.

All effort endpoints require the admin owner session or credential.
Label-mode owners, raters, agents, model judges, and services cannot use these endpoints.
The existing session, origin, and credential rules remain applicable.

| Method | Path under `/api/attempts/gixrd` | Result |
| --- | --- | --- |
| GET | `/effort` | Read protocols, trials, frozen completions, and pending claim conditions. |
| POST | `/effort/protocols/{protocol_id}` | Save an immutable proposed protocol. |
| POST | `/effort/protocols/{protocol_id}/{assignment_id}/{condition}/start` | Capture initial cumulative checkpoints. |
| POST | `/effort/protocols/{protocol_id}/{assignment_id}/{condition}/complete` | Freeze effort and evidence. |
| POST | `/effort/protocols/{protocol_id}/{assignment_id}/{condition}/quality` | Append the assigned reviewer's whole-result quality decision. |

Conditions are `assisted` and `unassisted`.
OpenAPI describes request fields from the same models that validate requests.
Identical retries return the saved record.
Use a new protocol identity to change a proposal or repeat a completed condition.
An optional native task-run reference must have an immutable original grade for the exact task.
The completion records native run and grade hashes and links to the existing task-run endpoint.
Human analysis ancestors must belong to the assigned reviewer inside the trial interval.
Assisted analysis can retain its original agent attempt and the reviewer's corrections within that interval.
Remote trace and checkpoint integration remains pending.

### Run an isolated synthetic demonstration

Create a temporary configuration from the repository root.
Use a free port if 18965 is occupied.
Keep this configuration separate from the owner's store.

```sh
P5_DEMO=$(mktemp -d /tmp/phaseeval-effort.XXXXXX)
mkdir -p "$P5_DEMO/dataset"
cat > "$P5_DEMO/launcher.toml" <<EOF
schema_version = "phaseeval-launcher.v1"
port = 18965
store = "$P5_DEMO/store"
dataset = "$P5_DEMO/dataset"
state_dir = "$P5_DEMO/state"
tokens = "generate"
bgmn = "none"
EOF
PYTHONPATH=src uv run --project launcher python -m phaseeval.launcher \
  --config "$P5_DEMO/launcher.toml" --open gixrd
```

The launcher opens the isolated browser with its normal local sign-in.
In another terminal, set `P5_DEMO` to the temporary directory from the first terminal.
Register the synthetic protocol.

```sh
PYTHONPATH=src uv run --project launcher python scripts/workbench/demo_gixrd_effort.py \
  --url http://127.0.0.1:18965 \
  --token-file "$P5_DEMO/state/session/owner.token" --stage pending
```

Open **Full analysis effort** and select **Refresh effort**.
Confirm **Baseline pending** and the synthetic label.
Run the same command with `--stage start`.
Refresh the section and confirm **Baseline measurements in progress**.
Pause browser timing before the next command if you opened the measurement.
Run the same command with `--stage complete`.
Refresh the section and open **Exact analysis**.
Confirm null savings in the command output.
The script creates artificial timing and synthetic analysis records only.
It collects no human baseline and starts no model, evaluation, or training job.
Stop the isolated launcher with Ctrl+C.
