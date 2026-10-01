# Roadmap

## V1: stormwater drainage (this release)
- [x] PDF → design model (plan labels, 12d/Civil 3D-style long-section band tables, title blocks, references)
- [x] ~20 deterministic checks (consistency, arithmetic, cover, grades, spacing, velocity, capacity, drops/obverts, optimisation)
- [x] Standards profiles with source / clause / verified per rule
- [x] AI specialists and senior reviewer, with evidence located on the drawing
- [x] Vision extraction for scanned sheets
- [x] Web UI with drawing highlight, dispositions, context notes, corrected-model upload, HTML report, marked-up PDF
- [x] Docker / docker-compose, optional Ollama

## Next (V1.x): make it trustworthy on real drawings
- [ ] Test on your own real drawing sets. Each labelling convention the parsers miss becomes a pattern plus a test
      (the extraction heuristics are the part most likely to need tuning)
- [ ] Verify and complete the standards profiles for the authorities you design for
- [ ] Read pit schedules and drainage calculation tables (design flows, pit types) from the PDF
- [ ] Read the vector linework on the plan to get true pit positions, pipe geometry and service crossings
      (lets the plan-only pipe association and crossing checks stop relying on label positions)
- [x] Surface levels along the pipe (from the long-section surface band) so cover is checked between structures too
- [x] HGL / freeboard screening check (standard loss-coefficient method); Missouri-chart pit losses still to do
- [x] Pipe class vs cover screening check (concrete pipes; class-by-cover table in the profile, to be replaced with your design charts). Flexible pipe stiffness (SN) still to do
- [x] Previous-review comparison: "what changed since rev A, and were the findings fixed?"

## V2: water supply
- Mains sizes, classes, cover, valves/hydrants spacing, thrust blocks, separation from sewer/stormwater
  (water authority standards: YVW / SEW / GWW / regional authorities; WSAA codes)

## V3: sewer
- Grades by DN, MH spacing, drops, property connections, depth, separation (WSAA sewerage code + authority supplements)

## V4: road/drainage interfaces · V5: earthworks · V6: general civil

## Long term
- **Standards RAG:** index licensed documents and your design notes, keeping clause metadata, so the AI reviewers can
  quote the actual requirement
- **Engineering Archive integration:** past projects, drawings, calculations and review comments as context, e.g.
  "compare with how we did the SWP spacing on project X"
- **Learning from dispositions:** findings you often dismiss (with reasons) become profile tweaks or context notes
