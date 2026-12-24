# Reconciling sampled anchor distances

Each independently sampled ordered relation contains metric distances AB, AC
and AO and three angular observations. When multiple relations share A and B,
their sampled AB distances are averaged to establish the common anchor
baseline. AC and AO retain their sampled metric distances, and all three
angles retain their sampled values. After canonical reconstruction, rotation
about the common AB axis preserves each relation's reconstructed lengths
while aligning the camera's radial direction. Camera position residuals that
rotation alone cannot remove are not silently erased.

A whole-relation similarity transform is a plausible alternative: multiply AC
and AO by mean(AB)/sampled(AB). This preserves all angles and distance ratios
but assumes a proportional common scale. Similarity transformations are
standard in geometric shape alignment (Umeyama, 1991,
https://doi.org/10.1109/34.88573). However, their mathematical shape invariance
is not evidence that independent observations of metric room distances should
co-scale.

## Source-only sensitivity analysis

The checked-in source table contains 661,638 ordered observations. The audit
retains the 593,262 rows in 3,435 ordered category triplets with at least 20
observations; 805 ordered anchor-category pairs are represented. This threshold
applies only to the descriptive audit, **not to model sampling**, which
continues to use every available valid observation. On log distances, within
each exact category triplet, compare predicting a target observation from a
different independently drawn source observation with the target AB given.
For exponent beta, the prediction is source distance times
(target AB / source AB)^beta. Expected squared log error for two independent
draws within that category triple is twice the within-triple variance of
log(distance) minus beta times log(AB). Fixed exponents 0 and 1 represent
absolute and proportional normalization, respectively. For the partial
alternative, fit a single slope for each distance using four folds and
evaluate on the held-out ordered anchor-category pairs; all rows for an anchor
pair stay in the same fold. The data do not identify independent rooms in this
table, so this is a category-held-out source sensitivity, not an independent
scene-generalization or human-perception test.

| Method | AC log RMSE | AO log RMSE |
|---|---:|---:|
| Absolute (beta=0) | 0.68965 | 0.47629 |
| Proportional (beta=1) | 0.90455 | 0.78624 |
| Held-out fitted partial | 0.68308 | 0.47281 |

The fitted exponents were small (AC 0.128–0.150; AO 0.079–0.103). Full
proportional adjustment increased log RMSE by about 31% for AC and 65% for AO.
Partial adjustment reduced squared error by only 1.9% and 1.5%, respectively,
relative to the unscaled distances. The fixed metric rule is therefore
retained as a parsimonious design choice with substantially better metric
prediction than full similarity scaling. It does not claim exact shape
invariance; changing AB can change relations to B, and the final correction
and camera residuals remain explicit. Independent object sizes remain
independently sampled as before. The audit does not use any study judgment or
post-generation outcome to choose a method.

Reproduce: `python scripts/audit_anchor_distance_reconciliation.py --source data/triplets.csv`.
