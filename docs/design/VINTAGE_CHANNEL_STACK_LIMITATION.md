# Why `channel_condition: vintage` unblocks nothing

**Ruling: option C. Recorded 2026-09-04 by CD, on the board (id 12).**

**This is a STACK LIMITATION, not a product choice.** It is written down because the
distinction decays fast, and the next person to find `vintage_unblocks` returning an empty set
will otherwise reopen it as a product debate we did not have.

## The question

`finn` ("nothing pristine") and `nina` ("secondhand and vintage finds, less brand-new stuff")
can only be satisfied from sources the source-quality stage blocks. The genuinely correct items
in their 2026-09-04 runs are precisely the blocked ones — `Carhartt | 90s Carhartt Carpenter
Pants ... 34 x 30, $65`, `Mint Market | Vintage 80s A Line Brown Leather Midi Skirt`. And this
is not a synthetic-persona problem: interview #4 (Ben) thrifts exclusively.

Three options were put to the founders:

| | |
|---|---|
| **A** | unblock **curated resale** only (Grailed, The RealReal, StockX, GOAT) |
| **B** | unblock **junk resale** too (eBay, Poshmark, Depop, Vinted), scoped to a vintage intent |
| **C** | accept the segment is unservable pre-TestFlight; report the intent as **unservable** |

## The ruling, and its actual reason

**C — and A and B are not viable regardless of preference.** SerpAPI and Shopify do not carry
secondhand retailer inventory. Depop, Poshmark and Grailed inventory is not in the sources we
query, so unblocking those tiers gives the sourcer permission to return something it cannot
find. A and B are not worse product decisions than C; they are instructions with nothing behind
them.

## What that means for the code

`vintage_unblocks(mode)` in `services/mart/tier_floor.py` **stays**, and stays exactly as it
is. It is infrastructure for the day affiliate networks come online, at which point this is a
config change and not a rebuild. `EURA_MART_VINTAGE_UNBLOCK` defaults to `"none"`, an unknown
value falls back to `"none"` loudly, and the three options remain one value apart.

What must NOT happen is the mechanism being deleted as dead code. It is not dead; it is early.

## What is still true regardless of the ruling

A newly manufactured good calling itself "vintage" in its title does not satisfy a vintage
intent. `vintage_title_only` enforces that independently, and it applies under A, B and C
alike — nina's typed feed returned `VINTAGE *PRISTINE* 1960's Women's Off-White Slip` alongside
new stock, and a marketing adjective is the cheapest possible way to look like the segment is
served while it is not.

## The honest cost

finn and nina report their intent as **unservable** rather than being silently substituted with
new goods. That is worse than serving them and strictly better than today, where the feed
quietly hands them the opposite of what they asked for and reports a clean scorecard.
