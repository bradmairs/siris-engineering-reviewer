# Siris Engineering Reviewer

A self-hosted **pre-review assistant** for civil/water engineering design drawings in Victoria, Australia.

Upload a drawing set (PDF) and it will:

1. **Extract a design model** from the drawings: structures, pipes, levels, grades, lengths, flows, sheet references.
2. **Run deterministic engineering checks** against a standards profile (cover, grades, velocity, capacity, pit spacing,
   level consistency between sheets, arithmetic, and so on).
3. **Run AI reviewers** for the fuzzy things an experienced checker notices (drafting, constructability, authority
   requirements). Each AI finding must quote the text on the drawing it relies on.
4. Give you a **findings list with severities**, a “why?” trail for every finding (drawing evidence → extracted values →
   calculation → requirement → reasoning → action), a **marked-up PDF**, and a standalone **HTML report**.

It is built to catch mistakes and suggest improvements *before* the drawings go to a colleague for formal review. It does
not replace that review.

> **V1 scope: stormwater drainage** (plan + long sections). Water supply, sewer, road/drainage interfaces and earthworks
> are on the [roadmap](docs/roadmap.md).

![Findings view](docs/img/findings.png)

---

## Quick start (Docker)

```bash
git clone https://github.com/bradmairs/siris-engineering-reviewer.git
cd siris-engineering-reviewer
cp .env.example .env          # add your ANTHROPIC_API_KEY, or set SIRIS_LLM_PROVIDER=none / ollama
docker compose up -d --build
```

Open `http://<your-server>:8080`. Reviews and uploaded drawings are stored in `./data`.

To try it without your own drawings, generate the sample set (a plan and long sections with deliberate errors) and
upload the two PDFs:

```bash
docker compose exec siris siris demo --out /data/sample     # files appear in ./data/sample
```

Running on a LAN server? Set `SIRIS_AUTH_USER` / `SIRIS_AUTH_PASSWORD` in `.env` to put a login in front of it, and put it
behind your usual reverse proxy for HTTPS if you reach it from outside.

### Without Docker

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
siris demo --out sample
siris review sample/*.pdf --name "Sample estate" --no-ai     # writes siris-review/report.html + marked-up.pdf
siris serve                                                  # web UI on :8080
pytest                                                       # test suite
```

---

## Using it

1. **New review:** name it, pick the standards profile, drop in the PDFs (plan, long sections, details, notes…), and
   optionally add context (for example, “SWP7–SWP9 are in a VicRoads road reserve”).
2. **Findings:** filter by severity. Click a finding to see the full reasoning and jump to the highlighted spot on the drawing.
   - **Accept** means you'll fix it. **Dismiss** asks you why, and remembers your reason when you re-run.
   - **Add context & re-run** records your context (for example, “this crossing is under a road authority permit, VicRoads
     cover applies”). The AI reviewers take it into account on the next run.
3. **Design model:** shows what was read from the drawings. Set each pipe's location (road / nature strip / easement /
   open space), which decides the cover rule, and its design flow, which turns on the capacity checks. If extraction got
   something wrong, download the model JSON, correct it and upload it. The checks then run on your corrected model.
4. **Next revision:** when you issue the next revision, start a new review and pick the earlier one under *Compare with
   an earlier review*. The *Changes* tab then lists:
   - findings that have been resolved, are new, or are still open;
   - design values that changed;
   - revision letters that changed.

   Your accept/dismiss decisions carry over, so you don't dismiss the same thing twice. To try it, generate the sample
   twice with `siris demo --out rev-b` and `siris demo --out rev-c --revision C`. Rev C has three of the errors fixed.
5. **Outputs:** the *Report* is a standalone HTML file you can keep with the project. The *Marked-up PDF* has every open
   finding boxed on the drawings, with a note attached. From the command line, `siris review ... --compare
   old/review.json` does the same comparison.

### Severity levels

| Level | Meaning |
|---|---|
| 🔴 Critical | Potential safety / compliance / design issue |
| 🟠 Major | Requires engineering review |
| 🟡 Check | Something looks unusual (not necessarily wrong) |
| 🔵 Optimisation | Possible improvement |
| ⚪ Information | Missing or ambiguous information |

---

## How it works

```
 PDFs ──► text + positions (PyMuPDF) ──► sheet classifier / title block / references
                     │
                     ├─► plan parser ──────────┐
                     ├─► long-section parser ──┼─► Design model (structures, pipes, every reading kept with its evidence)
 (scanned / optional)└─► vision extraction ────┘                 │
                                                                 ├─► deterministic checks ◄── standards profile (YAML)
                                                                 └─► AI reviewers (drawing / constructability / standards)
                                                                                  │
                                                                                  ▼
                                                                         senior reviewer summary
                                                                                  │
                                                   findings (+ dispositions) ─► web UI · HTML report · marked-up PDF
```

Key design decisions:

- **A design model between the PDF and the checks.** Checks work on engineering objects, not text or pixels. Every value
  keeps each reading of it (plan, long section, vision) along with the sheet, page, bounding box and source text. That is
  how discrepancies between sheets get detected and how each finding points back to the drawing.
- **Deterministic first, AI second.** Arithmetic and rule checks are plain Python with the calculation shown. The LLM
  handles judgement calls and is given the deterministic findings so it doesn't repeat them.
- **Every rule has a source.** Rule values live in YAML profiles with a document, clause and `verified` flag. Findings
  carry the rule through to the report, and unverified rules are labelled as such.

More detail: [docs/architecture.md](docs/architecture.md) · [docs/checks.md](docs/checks.md) ·
[docs/standards-library.md](docs/standards-library.md)

---

## ⚠️ Standards values must be verified

The built-in profiles (`vic-council-idm`, `melbourne-water`, `private-as3500`) contain **typical starting values from
general practice**. They were **not** transcribed from the source documents, and every rule ships as `verified: false`
with `clause: TBC`. Australian Standards and authority manuals are copyrighted and change between editions. Before you rely
on a check, confirm the value and clause against your licensed or current copy and record it in a profile of your own. See
[docs/standards-library.md](docs/standards-library.md). The report marks every finding that relies on an unverified value.

## Standards from the Siris Engineering Archive

When the [Siris Engineering Archive](https://github.com/bradmairs/Engineering-Archive) is configured, standards
profiles are fetched live from it on every review, including the parents a profile `extends`:

```
SIRIS_ARCHIVE_BASE_URL=http://192.168.0.100:<archive-port>
SIRIS_ARCHIVE_API_KEY=<read-scoped key from the Archive's Integrations page>   # same pattern as SirisAI
```

- It uses `GET /api/external/standards` to list profiles and `GET /api/external/standards/{slug}` to fetch one. Both
  send the `X-API-Key` header.
- Archive profiles appear in the profile list alongside the bundled ones, with "(Archive)" after their name.
- **Fallback:** if these settings are unset, only the bundled and `./standards` YAML profiles are used, exactly as
  before. If they are set but the Archive is unreachable, or doesn't have a profile that exists locally, the local copy
  is used. The review status line and the report then say that bundled values were used.

## AI provider, privacy and cost

- `SIRIS_LLM_PROVIDER=anthropic` (default) uses Claude through the Anthropic API (`claude-opus-5` by default, with
  adaptive thinking, structured outputs and prompt caching of the shared drawing context). **Drawing images and text are
  sent to the API.** Check that this is acceptable for your employer and client before uploading project drawings.
- `SIRIS_LLM_PROVIDER=ollama` keeps everything on your server. Uncomment the `ollama` service in `docker-compose.yml`
  (or point `SIRIS_OLLAMA_URL` at an existing Ollama) and use a vision-capable model. The default is `qwen3.5:9b`,
  which fits a 12 GB GPU. Quality depends heavily on the model.
- `SIRIS_LLM_PROVIDER=none` (or untick *AI review*) runs only the deterministic checks.

**Review modes (`SIRIS_AI_MODE`).**
- `full` makes 4 model calls (3 specialists + senior reviewer) and sends each sheet as an overview plus 4 zoomed tiles.
- `fast` makes 1 combined call that also writes the summary, and sends one image per sheet. It does several times less
  work.
- `auto` (the default) uses fast mode for Ollama and full mode for the Anthropic API.

Vision extraction adds 1 call per sheet when it runs.

**Tuning Ollama on a consumer GPU.**
- Thinking is turned off (`SIRIS_OLLAMA_THINK=false`), because Qwen3-family models otherwise write long reasoning before
  every answer.
- Calls run one after another, since a single GPU gains nothing from running them in parallel.
- The context window is 16k (`SIRIS_OLLAMA_NUM_CTX`), so a ~10B model plus its KV cache fits in 12 GB.
- Run `ollama ps` during a review to confirm the model shows "100% GPU".

**Timings.** The review status line lists every AI call with its duration and token counts. Use it to see where the time
goes.

**Cost (Anthropic).** Cost scales with the number of sheet images (`SIRIS_AI_MAX_IMAGES`) and the effort level
(`SIRIS_ANTHROPIC_EFFORT`). Check your usage dashboard after the first few reviews.

## Limitations (V1)

- Extraction is built for **vector PDFs** exported from CAD (12d / Civil 3D style labels and long-section band tables).
  Scanned sheets go through vision extraction, which is less reliable. Always glance at the *Design model* tab.
- Pipe labels on plans are matched to pipe runs by position. When a set has long sections, those define the runs and plan
  labels are snapped onto them.
- Cover between structures is only checked where the long section prints finished-surface levels between them. The
  invert there is interpolated linearly between the structure inverts.
- Capacity is **full-bore Manning**, and the HGL is a **screening** backwater calculation with simple pit-loss
  coefficients. Neither replaces the project's own HGL analysis.
- The pipe class check compares concrete pipe class with a simple class-by-cover table in the profile. It does not do the
  AS/NZS 3725 load calculation, and flexible pipe stiffness (SN) isn't checked yet.
- Checks only know about the drawings you upload. References to sheets that weren't uploaded are reported as information.

## Project layout

```
src/siris/
  extraction/      pdf.py (text+positions), sheet.py, plan.py, longsection.py, builder.py (design model)
  checks/          consistency.py (dumb mistakes), geometry.py (arithmetic/civil/standards), hydraulic.py
  standards/       library.py + library/profiles/*.yaml
  llm/             provider.py (Anthropic / Ollama), reviewers.py (AI reviewers), vision.py
  report/          html.py + templates, markup.py (annotated PDF)
  api.py           FastAPI app          web/static/   UI (no build step)
  engine.py        pipeline             store.py      file-based storage (./data)
  cli.py           `siris review|demo|profiles|serve`
  sample.py        synthetic drawing set with planted errors (used by tests and `siris demo`)
standards/         your own / verified profiles (mounted into the container)
```
