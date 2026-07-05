"""services/sim — the full-loop simulation/eval harness (board #283, plan SIM_HARNESS_PLAN.md).

One harness that runs the ENTIRE Eura loop against synthetic men-first users:
persona -> source garment images -> REAL internal-closet capture (source='seen') ->
graded coaching conversation (does she reference what she SAW at the right tier?) ->
blended feed on demand -> grade every stage.

~80% reuse: the mart harness (personas / feed_blend / graders / frozen), the closet ingest
path (extract_seen_items / persist / closet_ingest.ingest_frame), and the eura-profile-injection
MCP (profiles / controller pool / send_message). Everything new here is thin, injectable glue so
Steps 1-6 build and unit-test OFFLINE (keyless, fakes); only the live smoke needs real CV + DB.
"""
