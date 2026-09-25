# Architecture

## Pipeline (`engine.run_review`)

1. **Read PDFs** (`extraction/pdf.py`): PyMuPDF text lines with bounding boxes, font size and orientation (long-section
   band values are often rotated 90°).
2. **Sheets** (`extraction/sheet.py`): drawing number and revision from the title block, title, sheet type
   (plan / long_section / details / notes), and detail and sheet references.
3. **Long sections** (`extraction/longsection.py`): finds the band table (labels such as CHAINAGE, INVERT LEVEL, FINISHED
   SURFACE LEVEL, PIPE DETAILS, GRADE, LENGTH) and clusters it into one table per long section. It uses the x position
   of each structure label as that structure's station. Point values (levels, chainage, depth) go to the nearest station
   and segment values (pipe, grade, length) to the gap between stations. Flow direction comes from the inverts. At a
   structure with two inverts, the value on the upstream side is taken as the incoming one.
4. **Plans** (`extraction/plan.py`): structure label groups (`SWP4 / SL 102.50 / IL 101.20`, `MH-04 FSL … IL …`, `IL IN` /
   `IL OUT`) and pipe labels (`DN375 RCP CL2 @ 0.50%`). If the set has long sections, pipe labels snap onto those pipe
   runs by position. For a plan-only set, runs are inferred from the structures the label sits between.
5. **Design model** (`extraction/builder.py`): every reading becomes an `Observation(attr, value, evidence)` on its
   structure or pipe. `resolve()` sets each attribute from the most trusted source (manual > long section > plan >
   vision). All readings are kept for the consistency checks.
6. **Vision extraction** (`llm/vision.py`, optional; automatic for scanned sheets): the LLM transcribes structures and pipes
   into a strict schema. The results are stored as `vision` observations and never silently override text-extracted values.
7. **Deterministic checks** (`checks/`): see [checks.md](checks.md).
8. **AI reviewers** (`llm/reviewers.py`): three specialists (drawing, constructability, standards) share one context:
   the design model, deterministic findings, sheet text, the standards profile, your context notes, and sheet images
   (an overview plus 2×2 zoomed tiles so small text is legible). That context sits before a prompt-cache breakpoint.
   The first specialist writes the cache and the other two run in parallel and read it. Each AI finding has to quote
   drawing text, and the quote is located on the sheet so the UI can highlight it. A senior reviewer writes the summary
   and removes duplicates.
9. **Finalise** (`checks/__init__.py`): sort by severity, number the findings, fingerprint them, and apply your saved
   dispositions (a fingerprint is `check|subject|title`, so dismissals survive re-runs).

## The design model

```
Project
├── sheets[]            number, title, revision, kind, text, detail_refs, sheet_refs
├── network
│   ├── structures{}    id (normalised: "SWP-04" → "SWP4"), kind, status, surface_level, invert_in/out, depth, chainage
│   │                   observations[]: (attr, value, evidence{file, page, sheet, bbox, text, source})
│   └── pipes[]         from_id → to_id, DN, material, class, grade (stated) + calc_grade, length, US/DS invert,
│                       design flow, location, line, observations[]
└── extraction_warnings[]
```

You can download the model as JSON, correct it, and upload it again. The checks then run on your corrected model
(`manual_model.json`) instead of re-extracting.

## LLM providers (`llm/provider.py`)

A single `generate(system, parts, schema) -> pydantic model` interface:

- **Anthropic**: official SDK, streaming, adaptive thinking, `output_config.effort`, structured outputs
  (`output_config.format` with a strict JSON schema generated from the pydantic model), prompt caching, and the
  server-side refusal fallback (`fallbacks: "default"`) on models that support it.
- **Ollama**: `/api/chat` with `format` set to the same JSON schema and images attached. Everything stays on the server.

## Storage

Files only, under `SIRIS_DATA_DIR/reviews/<id>/`: `review.json`, `files/NN_<name>.pdf`, and an optional
`manual_model.json`. Back it up like any other folder.

## Web

FastAPI (`api.py`) serves the JSON API and a no-build vanilla-JS UI (`web/static/`). Reviews run in a single background
worker thread, one at a time. The UI polls while a review runs. Optional HTTP basic auth is set via env vars.
