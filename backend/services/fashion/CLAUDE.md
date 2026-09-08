# Backend Services — Fashion Knowledge Layer
<!-- Last verified: 2026-09-08 -->

The product's stated **center of gravity**: stylist-level judgement about proportion, colour,
occasion, layering and brand positioning. This is what is supposed to make Eura visibly better
than ChatGPT from session one, and it is the reason the root CLAUDE.md calls fashion knowledge
"the product". ~8,900 lines.

Note the division of labour with `services/reasoner/`: **this package supplies the knowledge,
the reasoner applies it.** If you are changing what Eura *knows*, you are here. If you are
changing how she *reasons over a look*, you are in `services/reasoner/`.

## Layout
```
services/fashion/
├── knowledge_selector.py   (largest) — picks which corpus entries reach the prompt.
│                                        IDF-weighted; has a coverage hedge.
├── knowledge_store.py                — loads/indexes data/entries.jsonl
├── knowledge_intake.py               — authoring path for new rules
├── web_enrichment.py       (large)   — Tavily live-search enrichment
├── brand_graph.py                    — the brand positioning graph
├── brand_graph_schema.py             — row schema + validation
├── brand_graph_merge.py              — the ONLY sanctioned writer into brand_graph.jsonl;
│                                        stamps provenance on every new row
├── brand_graph_research.py           — research path for new brands
├── brand_provenance.py               — source/vetted_by/vetted_at; `--list` is the re-vet worklist
├── brand_gid_resolve.py              — `python -m services.fashion.brand_gid_resolve [--write]`
│                                        CLI: which brands Shopify Catalog can actually reach
├── brand_edge_{intake,merge}.py      — brand-edge authoring
├── rejection_lexicon.py              — what she pushes back on
├── prewarm_cache.py                  — `python -m services.fashion.prewarm_cache` ops CLI
└── data/
    ├── entries.jsonl                 — 🔴 333 curated rules, HUMAN-VOUCHED
    └── brand_graph.jsonl             — 🔴 156 brand rows, HUMAN-VOUCHED
```

## The data files travel alone — read this before touching data/
`entries.jsonl` and `brand_graph.jsonl` are human-vouched and **must never ride along in a
commit with code**. Two guards enforce it:

- `.githooks/pre-commit` refuses a commit touching either file unless you are on a
  `brand-graph-update-*` / `knowledge-rules-update-*` branch. Needs a one-time
  `git config core.hooksPath .githooks`.
- The CI **Curated Data Guard** job fails any PR where these files change alongside non-data
  files. A data-only diff on any branch is fine.

The trap that motivated them: `brand_edge_merge` writes into the **tracked** file in place, so
the vouched file and the working file are the same file. On 2026-07-06 a commit about the
sandbox swept both data files in alongside nine others. 74 unvouched brands went live for eight
days and the accessory curation was wiped on the way in — `belts` went to **zero brands
graph-wide**, so Eura stopped believing anyone made a belt.

## Open: the vouch rate is zero
Every row carries a `provenance` block (`brand_provenance.py`): `source`
(founder_authored | auto_imported | cc_generated | unvetted) plus `vetted_by`/`vetted_at`.
`brand_graph_merge` stamps new rows automatically, so nothing can land unlabelled.

But of 156 rows today: **105 `unvetted`, 51 `cc_generated`, 0 vetted.** The hand re-vet has not
started, and both PRs that were the original human gate (#215, #246) are closed. Product docs
describe founder-authored Tier 1 brands as the primary commerce moat; right now that tier is
empty. `python -m services.fashion.brand_provenance --list` is the worklist. Tracked in
`docs/EURA_OPEN_FINDINGS.md`.

## Pitfalls
- `knowledge_selector` is **current-turn-only** in both the harness and production — it does not
  accumulate context across turns. Verify a harness observation and production share a code path
  before diagnosing a production bug from harness output.
- Injecting more corpus content does **not** shorten or lengthen responses. Response density is
  generation-side; cutting injected content 34-60% did not shorten responses (measured 2026-06-03).
- Lowercase-brand casing in the graph is a known unresolved wart.
