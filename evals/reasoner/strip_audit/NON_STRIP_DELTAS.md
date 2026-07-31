# Non-strip delta register (board #415 §3)

The fork is `prod − styling_knowledge (+ later strips) + a live verdict`. But it is accumulating
fork-vs-prod differences that are NOT the strip — narrator fixes and the like. A parity comparison
would then show the fork winning partly for reasons unrelated to the strip, which is the same error
class as reading a canned verdict as slice-1 evidence: **the strip taking credit it did not earn.**

Every fork-vs-prod difference that is NOT the strip gets one line here. **Rule for reading it later:
a fork win attributable to a register entry is NOT strip evidence.** The merge criterion (#409 §5) is
a parity comparison, so it must be adjusted for these before it means what it claims.

| # | what it is | commit(s) | independently applicable to prod? |
| - | ---------- | --------- | --------------------------------- |
| 1 | The fork rating narrator instructs **no reaction question** on any path. On a fix (almost/no) it is level + fix; on agree (yes) it is level + name-what's-carrying-it. Prod's rating narrator still instructs "one reason, one short reaction question" (`rating_handlers` ~:719) and violates the diagnosis+fix+question ban across the rating narrator GENERALLY — measured prod-question-rate: almost path 1/4→2/4, **YES path 4/4** (board #417 §5), so broader and higher than first recorded. | `30e109b1` (removed from fix path, relocated to yes) → `73de920e` (removed from ALL paths, no ban, per #415 §2) | **YES** — a narrator prompt change directly applicable to prod's ~:719. This is the #417 §5 prod defect (broader than #415 §4 said), Marcus's lane. So any fork-vs-prod win on question-compliance is NOT strip evidence. |
| 2 | **No invented fix on a clean-YES.** On the 80s_fit clean read (breaks==[], board #430), the fork gives level + names-what's-carrying-it and STOPS; prod ("Solid 8… just swap the shoes… cleaner shoes and you're there") invents a footwear fix the verdict does not contain, because prod's `score_result` always carries a `fix.suggestion`. | (harness-observed, no fork commit — it is a property of sourcing from a breaks==[] verdict vs from `score_result`) | **PARTIAL** — the fork's restraint comes from the *verdict source* (empty breaks), not from the styling_knowledge strip. So any fork-vs-prod win on "didn't invent a fix" is a verdict-source effect, **NOT strip evidence**. Prod could get the same only by sourcing fixes from the verdict, which is the fork's whole architecture. |
