# Corrected SOILIE-3D research run

The research runtime uses the full exact 864-frame annotation corpus and independent RGB draws with replacement. The canonical pixel CSV contains 159,758,540 annotated pixels over 87 raw categories.

- Canonical palette SHA-256: `756650021b92d1059dd88743aec013f90c69ae028bfd9f093102b7179feed276`
- Exact packed representation SHA-256: `6b9daa586881c274c3cd3771e3dc3e7e21e64344bf6b0bc29e8e6a041e591a8f` (17,395,461 bytes).
- Source annotation manifest SHA-256: `d07f51c3eb0708323abddb32dca0586bf3e8ce4ccb8d4e1d09d5782e01d8c5b5`.
- Complete frozen 10,000-request plan: `1b0c5273ef04f0debd46239c6513eb75fefada9b807d9ef614270b7eb7cfaea1`; corresponding inventory map `33a66b0c8fc396fac63af727443ad85bd89972fe5ee84c112f88021fc543b1b6`. The matched 385 rooms are scheduled first; the remaining bank retains the same 5,000 bedroom / 5,000 living-room quotas.
- Separate native doorway comparison: 240 Infinigen matched pairs, with original generator-derived positions required. Corrected generation of the 13 cases with unavailable original positions uses the pinned Infinigen commit and the predeclared inventory signature; frozen replacement plan SHA-256 `092074c11d51ee6c966fdf2121bc0758bcf4a52c58805871a5f3f09b15de7d72`. No judgement result or layout-quality metric selects a replacement. The primary three-way room comparison does not receive the doorway overlay.

The palette, verified source receipt and eligibility records are preserved under content-addressed private research storage. Do not use legacy colour data for this run. The research controllers retain exact provenance, native placement captures and explicit failures. This source-only commit is not a production deployment: the historical AWS hydration path must not deploy an incomplete or stale research palette.
