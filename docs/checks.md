# Checks (V1 – stormwater)

Every check is a plain function in `src/siris/checks/` registered with `@check("category.name")`. A check reads only the
design model and the standards profile, and each finding it returns carries its evidence (sheet, page, box, text), the
values it used, the calculation, the rule (document, clause, verified), and a recommended action.

Finding IDs are prefixed by category: `DR` drafting, `AR` arithmetic, `CV` civil, `ST` standards, `HY` hydraulic,
`OPT` optimisation, `AI` AI reviewers.

## Drawing consistency – “dumb mistakes” (`consistency.py`)

| Check | Finds | Severity |
|---|---|---|
| `drafting.level_mismatch` | Same structure's surface or outlet invert shown differently on two sheets (e.g. plan vs long section) | major ≥ 50 mm, else check |
| `drafting.pipe_mismatch` | Same pipe's DN / material / class / grade labelled differently on two sheets | major for DN/class |
| `drafting.duplicate_id` | Structure number labelled more than once on one plan | major |
| `drafting.missing_data` | Proposed structure without levels, pipe without DN/material/grade | info |
| `drafting.plan_vs_longsection` | Structure on the long section but not the plan (or vice versa) | check |
| `drafting.references` | "SEE DETAIL 3" where no detail 3 exists; detail/sheet references to drawings not in the set | check / info |
| `drafting.title_block` | Drawing number used twice; revision not readable | check / info |
| `drafting.connectivity` | Loops, structures with two outlets, orphan structures | major / check / info |

## Arithmetic (`geometry.py`)

| Check | Finds |
|---|---|
| `arithmetic.grade` | Stated grade ≠ (US IL − DS IL) / length |
| `arithmetic.length` | Stated length ≠ chainage difference |
| `arithmetic.depth` | Stated depth ≠ surface − invert |

## Civil / geometry (`geometry.py`)

| Check | Finds |
|---|---|
| `civil.flow_direction` | Adverse or zero grade (critical) |
| `civil.diameter_reduction` | Pipe size reduces downstream |
| `civil.structure_drop` | Outlet invert above inlet invert (critical); outlet obvert above inlet obvert where the pipe size increases |
| `civil.structure_depth` | Structure deeper than `max_structure_depth_m` |

## Standards (`geometry.py`)

| Check | Rule parameter(s) |
|---|---|
| `standards.cover` | `min_cover_m.<location>`, `pipe_od_mm.<material>`. Cover = SL − (IL + DN + wall) at each end (not at headwalls/endwalls), and at every finished-surface level printed on the long section between the structures (invert interpolated between the end inverts; one finding per pipe at the worst point) |
| `standards.min_diameter` | `min_diameter_mm` |
| `standards.grade_limits` | `min_grade_pct`, `max_grade_pct` |
| `standards.pipe_length` | `max_pipe_length_m` |
| `standards.pipe_class` | `pipe_class.rcp_min_class` (bands of [min cover, max cover, minimum class] per location, `default` for the rest). Reinforced concrete pipes only: the governing cover (ends and long-section surface points) sets the minimum class. Class below it → major; no class shown → info; cover beyond the table → check (specific design). A screening table, not the AS/NZS 3725 load calculation |

## Hydraulics (`hydraulic.py`)

| Check | Notes |
|---|---|
| `hydraulic.velocity` | Full-bore Manning velocity vs `min_velocity_ms` / `max_velocity_ms` |
| `hydraulic.capacity` | Needs a design flow (from the long section, e.g. `Q=120 L/s`, or entered in the Design model tab). Over capacity → major/critical; utilisation below `optimisation.low_utilisation` → suggests the smallest standard DN that works and is not smaller than any upstream pipe |
| `hydraulic.hgl` | Screening HGL by the standard backwater method from each outfall (tailwater = outlet obvert or `hgl.tailwater`), full-pipe Manning friction, pit losses k·V²/2g (`hgl.pit_loss_k`: head / through / junction). Water level above surface → critical; freeboard below `hgl.min_freeboard_m` → major. Needs design flows down to the outfall; the computed HGL shows in the Design model tab |
| `optimisation.excess_depth` | Head-of-line pipe with more than `optimisation.excess_cover_m` above minimum cover |

## Adding a check

```python
# src/siris/checks/geometry.py (or a new module imported in checks/__init__.py)
@check("standards.my_rule")
def my_rule(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("my_parameter")          # from the YAML profile
    out = []
    for p in ctx.net.pipes:
        ...
        out.append(Finding(check="standards.my_rule", category="standards", severity=Severity.check,
                           title=..., subject=subject_pipe(p, ctx.net), summary=...,
                           evidence=pipe_evidence(p, "diameter_mm"), calculation=..., requirement=rule.requirement(),
                           action=...))
    return out
```

Add the parameter to `base-vic-stormwater.yaml`. Add a planted error to `src/siris/sample.py` and an assertion to
`tests/test_review_sample.py`.
