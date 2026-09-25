# Standards library

Rule values live in YAML **profiles**. A profile can `extend` another one and override individual rules by
`parameter`. Checks look up rules by parameter (e.g. `min_cover_m.road`). Whatever rule they used goes into the
finding, so the report shows the document, the clause and whether the value has been verified.

```
base-vic-stormwater (abstract)     generic Victorian practice, all values unverified
├── vic-council-idm                council drainage – Infrastructure Design Manual
├── melbourne-water                Melbourne Water regional drainage assets
└── private-as3500                 on-lot drainage – AS/NZS 3500.3
```

**Siris Engineering Archive.** When `SIRIS_ARCHIVE_BASE_URL` and `SIRIS_ARCHIVE_API_KEY` are set, profiles come from
the Archive API (`/api/external/standards[/{slug}]`, `X-API-Key` header). They are fetched live on every review, and so
is each profile's `extends` chain. The JSON has the same fields as the YAML below; the Archive's `id` is the slug.
Local YAML stays available: it is the whole library when the Archive isn't configured, and the fallback when it can't
serve a profile. Every loaded profile records whether it came from `archive`, `local` or `mixed` sources, and the
report shows this.

Built-in profiles are in `src/siris/standards/library/profiles/`. Your own go in `./standards/` (mounted at
`/standards`, pointed to by `SIRIS_STANDARDS_DIR`). A file there with the same id as a built-in profile replaces it.

## Rule format

```yaml
- id: MYCOUNCIL-COVER-ROAD          # unique, shown in reports
  parameter: min_cover_m.road       # what the checks look up
  value: 0.60
  title: Minimum cover in road reserve
  document: Example Council Engineering Design Guidelines v3 (2024)
  clause: "7.4.2"
  verified: true                    # you have checked value + clause against the document
  note: Measured below subgrade under pavements.
```

## Verifying the library (recommended first job)

The shipped values are typical starting points from general practice. They are **not** transcribed from the standards.
To make the tool trustworthy for your work:

1. Copy `standards/example-my-council.yaml` for each authority you design for, for example `standards/city-of-x.yaml`.
2. Work through the parameters in `base-vic-stormwater.yaml`. For each one, find the requirement in the current
   document, then add an override with the real `value`, `document` (with edition), `clause` and `verified: true`.
3. Where a requirement doesn't apply to that authority, override it with a value that disables it (for example
   `min_velocity_ms: 0`) and explain why in `note`.
4. Re-run a review. Findings that use your verified rules show high confidence and no "rule unverified" badge.

Keep your verified profiles in version control (this folder is part of the repo) so they build up into a reusable library.

## Parameters used by V1 checks

| Parameter | Used by |
|---|---|
| `min_cover_m.road` / `.nature_strip` / `.easement` / `.open_space` | `standards.cover` (pipe location from the Design model tab) |
| `pipe_od_mm.<MATERIAL>` (map DN→OD) | cover calculation; materials without a table use DN × 1.1 |
| `min_diameter_mm` | `standards.min_diameter`, downsizing suggestions |
| `min_grade_pct`, `max_grade_pct` | `standards.grade_limits` |
| `max_pipe_length_m` | `standards.pipe_length` |
| `max_structure_depth_m` | `civil.structure_depth` |
| `obvert_match_required` | `civil.structure_drop` |
| `min_velocity_ms`, `max_velocity_ms` | `hydraulic.velocity` |
| `max_capacity_utilisation` | `hydraulic.capacity` |
| `manning_n` (map material→n) | hydraulics |
| `tolerance.level_m` / `.grade_pct` / `.length_m` / `.depth_m` | consistency and arithmetic checks |
| `optimisation.excess_cover_m`, `optimisation.low_utilisation` | optimisation suggestions |

## Longer term: a standards RAG

The AI "standards" reviewer currently sees the profile's rule list. If you have text you're licensed to use (for example
council design manuals and your own design notes), the next step is to index it (see [roadmap](roadmap.md)) so the
reviewer can cite the actual passage. Each chunk would carry the same `document` / `clause` metadata the rules use.
