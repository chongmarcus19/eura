# Archive — superseded consensus / rule-mining docs

**Do NOT build from anything in this folder.** These are kept only as *why*-provenance (the reasoning
that led to the current design). The spec of record is:

> `EURA_CONSENSUS_WHAT_LAYER_v2_buildspec.md` (repo root) — currently **v2.1**.

Lineage, oldest → newest:

| file | what it was | superseded by |
|---|---|---|
| `style_rule_pipeline_v0_spec.md` | original Stage A/B driver-&-rule-induction umbrella spec | the marginals reframe (drivers cut) |
| `rule_mining_plan.md` | v2 item-granularity value-test plan | the consensus WHAT-layer specs |
| `altitude_discussion.md` | strategic debate (item granularity, external review) | resolved |
| `compatibility_graph_discussion.md` | proposal to store an item-compatibility graph | v2 **rejects** it — depth-1 marginals, no learned edges |
| `eura_consensus_mining_and_representation_v0_spec.md` | v0 consensus spec (contrast/driver mining) | v1 → v2; its **Decision Log D1–D7** is the surviving "why" |
| `EURA_CONSENSUS_WHAT_LAYER_v1_buildspec.md` | v1 (marginals, but per-cell-query labeling) | v2 (mine-wide / assign-by-extraction; the diff is in v2's Appendix) |

Still-active companions (NOT archived, in the parent `docs/`): `contrast_run_001_findings.md` (the
empirical memo + the audit table used as validation ground truth), `aesthetic_extraction_validation_001.md`
(the assign-by-extraction validation), `observation_schema_v0.3.md` (Stage A contract),
`mcp_transcript_testing_plan.md` (coaching-baseline track).
