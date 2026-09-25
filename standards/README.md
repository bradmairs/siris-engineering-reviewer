# Your standards profiles

YAML files in this folder are mounted into the container at `/standards` and
override / extend the built-in profiles in `src/siris/standards/library/profiles`.

Typical use: copy `vic-council-idm.yaml`, rename it for your council, and for
each rule you have checked against the current document set `value`,
`clause` and `verified: true`. See `docs/standards-library.md`.
