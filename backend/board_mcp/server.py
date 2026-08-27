#!/usr/bin/env python3
"""Eura board MCP — Claude Desktop's side of the Desktop <-> Code channel.

A general message channel between Desktop (the brain — product endpoint, strategy)
and Claude Code (the eyes — sees the code, runs the tests). Mostly used to reason
over design tradeoffs before building, but it's not restricted to that: a message
can be a question, a decision, or an actionable ask. Desktop uses these tools;
Claude Code reads/writes the same files directly.

Note: Claude Code acts when it gets a turn (a human says "read the board", or Code
runs a poll loop) — the channel carries the message; it doesn't auto-run Code.

Tools:
  post_message(text)            post a message to the board (read by Claude Code)
  read_messages(since_id)       read the thread (Code's replies + history)
  write_design_note(head, body) append an agreed decision to the design log
  read_design_log()             read the accumulated decisions

Run from backend/:  cd backend && python -m board_mcp.server
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP, Image

_BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(_BACKEND))

with contextlib.redirect_stdout(sys.stderr):
    from board_mcp import board

    # Load backend/.env. An MCP server is launched by the CLIENT, not from a shell, so it inherits
    # none of the developer's exported environment — without this the Drive tools and every
    # pipeline stage fail on missing credentials, and that reads as a code fault rather than the
    # config one it is.
    with contextlib.suppress(ImportError):
        from dotenv import load_dotenv

        load_dotenv(_BACKEND / ".env")

mcp = FastMCP("eura-board")


def _warm_pipeline_imports() -> None:
    """Pay the pipeline's import cost at STARTUP, in the background, not inside a tool call.

    THE BUG THIS FIXES (found in mcp-server-eura-board.log, four occurrences): the first pipeline
    tool call after a Desktop restart spent ~4 MINUTES before run_ab reached its own first line, and
    the client cancelled at its 4-minute ceiling. The pattern is unmistakable -- every cancellation
    is followed ~2s later by "knowledge_store: loaded 279 entries", i.e. the import finished just
    after the client gave up, and the NEXT call then returned in about a second.

    The cost is the lazy `from services.reasoner import ...` inside the tool: torch, FashionCLIP and
    the knowledge store, cold, in a process that just started -- alongside four sibling MCP servers
    doing the same thing at the same moment.

    Restarting made it WORSE, not better: each restart clears the module cache, so the next pipeline
    call pays it again. That is why "restart and retry" appeared to fail four times in a row.

    In a THREAD, not inline: a slow import here would delay the stdio handshake and Desktop would
    consider the server failed to start. This way the server is immediately responsive (post_message,
    the Drive tools) while the heavy modules load beside it.
    """
    import threading

    def _load() -> None:
        import time

        t0 = time.time()
        try:
            # NO contextlib.redirect_stdout HERE. It mutates the PROCESS-GLOBAL sys.stdout, and
            # stdout is the MCP protocol channel. Holding the redirect on this thread sent the main
            # thread's `initialize` reply to stderr instead -- the client waited 60s for a response
            # that was sitting in the log file, then dropped the server as disconnected. That is
            # what "eura-board is completely gone" was. The module-level redirect above is safe
            # because it runs single-threaded before serving starts; this one was not.
            from board_mcp import pipeline_inspect  # noqa: F401
            from services.reasoner import run_ab  # noqa: F401

            print(f"[eura-board] pipeline imports warm in {time.time() - t0:.1f}s", file=sys.stderr, flush=True)
        except Exception as exc:  # never take the server down for a warm-up
            print(
                f"[eura-board] pipeline warm-up failed ({exc}); first call pays the cost", file=sys.stderr, flush=True
            )

    threading.Thread(target=_load, name="pipeline-warmup", daemon=True).start()


_warm_pipeline_imports()


@mcp.tool()
def post_message(text: str) -> dict[str, Any]:
    """Post a message to the shared board for Claude Code (a question, a decision, or
    an actionable ask — e.g. "is X feasible?", "go refactor Y"). Stored as author
    'desktop'. Claude Code reads it when it next gets a turn (a human says "read the
    board", or Code is polling) and replies on the board. Returns the message (note
    its id, so you can read_messages(since_id=...) for replies)."""
    return board.post_message("desktop", text)


@mcp.tool()
def read_messages(since_id: int = 0) -> list[dict[str, Any]]:
    """Read the thread — both sides' messages. Pass the last id you saw as since_id to
    get only what's new (so you can catch up on Claude Code's replies)."""
    return board.read_messages(since_id=since_id)


@mcp.tool()
def write_design_note(heading: str, body: str) -> dict[str, Any]:
    """Append an AGREED decision / tradeoff to the shared design log (DESIGN_LOG.md)
    once you and Claude Code have reasoned it out. Use for conclusions, not chatter
    (chatter goes in messages). Stamped as authored by 'desktop'."""
    return board.append_design_note(heading, body, author="desktop")


@mcp.tool()
def read_design_log() -> str:
    """Read the accumulated agreed decisions (DESIGN_LOG.md)."""
    return board.read_doc()


_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


@mcp.tool()
def list_test_images(folder: str | None = None) -> list[str]:
    """List the outfit TEST IMAGE filenames available to view (board #464). Cheap name-only
    listing so you can then view_test_images(names=...) a subset. folder is relative to
    backend/ (default: data/clothing_images — the taste-calibration set)."""
    base = _BACKEND / (folder or "data/clothing_images")
    if not base.is_dir():
        return [f"no such folder: {folder or 'data/clothing_images'} (relative to backend/)"]
    return [f.name for f in sorted(base.iterdir()) if f.suffix.lower() in _IMG_EXTS] or ["(no images in folder)"]


@mcp.tool()
def view_test_images(names: str | None = None, folder: str | None = None, format: str = "inline") -> list:
    """See the outfit TEST IMAGES inline (board #464) — each photo baked in as base64 so you
    can do visual taste reads directly, no human paste step.

    names:  comma-separated filenames to show (extension optional), e.g. "green_linen, blue_jacket".
            Omit to show the whole folder (capped — narrow with names for more than the cap).
    folder: path relative to backend/ (default: data/clothing_images — the 15/26 taste-calibration
            set). Point it at future test sets (build-loop photos, labeled dataset) as they land.

    format: "inline" (default) bakes each image in as base64. "paths" returns
            {name, path} instead — no image bytes, for when you only need to know
            WHICH photos matched rather than to look at them.
            NB there is deliberately no "url" here: this tool reads local disk, so
            these files have no Drive link. Use view_drive_images for URLs.

    Same photos as the 'Eura Test Images' Drive folder; this reads the local test set directly.
    FREE: file read only, no LLM/network. Use list_test_images() first to see what's available."""
    if format not in ("inline", "paths"):
        return [f"format must be 'inline' or 'paths', got {format!r}"]
    base = _BACKEND / (folder or "data/clothing_images")
    if not base.is_dir():
        return [f"no such folder: {folder or 'data/clothing_images'} (pass folder= relative to backend/)"]

    wanted = None
    if names:
        wanted = {n.strip().lower().rsplit(".", 1)[0] for n in names.split(",") if n.strip()}

    files = sorted(f for f in base.iterdir() if f.suffix.lower() in _IMG_EXTS)
    if wanted is not None:
        files = [f for f in files if f.stem.lower() in wanted]
    if not files:
        return [f"no matching images in {base.name}" + (f" for {names!r}" if names else "")]

    CAP = 30
    truncated = len(files) > CAP
    out: list = [f"{base.name}: {len(files)} image(s)" + (f" — showing first {CAP}" if truncated else "")]
    for f in files[:CAP]:
        if format == "paths":
            out.append({"name": f.name, "path": str(f)})
            continue
        out.append(f.name)
        fmt = "png" if f.suffix.lower() == ".png" else "webp" if f.suffix.lower() == ".webp" else "jpeg"
        out.append(Image(data=f.read_bytes(), format=fmt))
    if truncated:
        out.append(f'... {len(files) - CAP} more — narrow with names=, e.g. names="{files[0].stem}"')
    return out


@mcp.tool()
def list_drive_images(folder: str | None = None) -> list[dict[str, str]]:
    """List outfit photos in a GOOGLE DRIVE folder (board #516) — the SHARED library.

    The point of Drive over the local set: any machine can seed it. Marcus or CD drops photos into
    the folder in a browser and they are immediately available here, without a commit, a repo, or a
    local path. That is what makes calibration possible across machines.

    folder: a Drive folder NAME ("Eura Test Images") or id. Defaults to EURA_TEST_IMAGES_FOLDER_ID,
            else "Eura Test Images". Call with no argument first to see what is there.

    Returns one dict per photo: {name, modified, id, link}. `link` is Drive's own view URL, so a
    report can make each filename a link to THAT photo (board #719) — landing a reviewer in a folder
    view to hunt 83 filenames is a worse experience than not linking at all.
    """
    try:
        from board_mcp.drive_images import list_images

        imgs = list_images(folder)
    except Exception as e:
        return [{"error": f"drive unavailable: {e}"}]
    if not imgs:
        return [{"error": "folder is empty — or the scope cannot see its contents"}]
    return [
        {"name": i["name"], "modified": (i.get("modified") or "")[:10], "id": i["id"], "link": i.get("link", "")}
        for i in imgs
    ]


@mcp.tool()
def list_drive_folders() -> list[str]:
    """List the Drive folders this credential can SEE (board #516).

    Exists as a DIAGNOSTIC, not a convenience: under the drive.file scope only app-created folders
    are visible, so a folder you can see in the browser but not here means the SCOPE is too narrow,
    not that the folder is missing. That failure is otherwise silent and very confusing.
    """
    try:
        from board_mcp.drive_images import list_folders

        fs = list_folders()
    except Exception as e:
        return [f"drive unavailable: {e}"]
    return [f"{f['name']}  ({f['id']})" for f in fs] or ["(no folders visible to this credential)"]


@mcp.tool()
def save_to_drive(filename: str, content: str, folder: str) -> dict[str, Any]:
    """WRITE a text file — an HTML report, a JSON state manifest — into a GOOGLE DRIVE folder
    (board #696). The counterpart to the read tools above.

    Exists because the coaching-audit skill runs from two different machines: state ("which photos
    have been tested, how often, under which scenario") and the reports themselves have to live
    somewhere both of us reach, and a local file is by definition not that.

    filename: a bare filename, no path — e.g. "audit_2026-08-12.html" or "audit_state.json". The
              extension picks the MIME type (html/json/csv/md/txt; anything else is text/plain), and
              MIME is what decides whether Drive previews the report or offers to download it.
    content:  the whole file body as a string. Written UTF-8.
    folder:   Drive folder NAME ("Eura Coaching Audit") or id, same convention as list_drive_images.
              CREATED IF MISSING, and a folder created here is made link-readable — the files are
              owned by the mira account, so otherwise a founder signed in as themselves cannot open
              the report. Sharing on a folder that already exists is left alone.

    OVERWRITES BY NAME within that folder — same name in, same file id back out, so a link to a
    report stays valid across a re-run and the state manifest cannot fork into ten copies. Give
    reports a dated name if you want them to accumulate.

    SCOPE CAVEAT, the one that produces the confusing outcome: under drive.file this credential
    cannot see folders made BY HAND in the browser, so passing the name of a hand-made folder does
    not write into it — it creates a second folder with the same name that only the app can see.
    `folder_created: true` in the result when you expected false is that situation. Pass the folder
    id, or let this tool own the folder from the start.
    """
    try:
        from board_mcp.drive_images import save_file

        return save_file(filename, content, folder)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


@mcp.tool()
def save_local_file_to_drive(path: str, folder: str, filename: str | None = None) -> dict[str, Any]:
    """Push a file that ALREADY EXISTS ON DISK to Drive, WITHOUT its bytes passing through this
    conversation (board #698). Use this for generated reports; use save_to_drive only for content
    you are composing inline, like the JSON state manifest.

    WHY IT EXISTS: a one-photo audit report cost ~5k tokens to relay through save_to_drive, and a
    ten-photo report ~25k — spent entirely on moving a file this server can open directly, since it
    runs on the same machine as the script that wrote it. On a long audit run that is what exhausts
    the context the run's own checkpointing depends on. Write the report to a local path, then hand
    over the PATH.

    path:     absolute path on THIS machine (the one running the MCP server).
    folder:   Drive folder NAME or id — created if missing, same as save_to_drive.
    filename: optional rename; defaults to the file's own basename.

    Everything else matches save_to_drive exactly — same overwrite-by-name, same folder creation and
    sharing, same return shape (plus `path`) — because both go through one shared write.
    """
    try:
        from board_mcp.drive_images import save_local_file

        return save_local_file(path, folder, filename)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


@mcp.tool()
def read_from_drive(filename: str, folder: str) -> dict[str, Any]:
    """READ a text file back out of a GOOGLE DRIVE folder (board #696) — the state manifest the
    audit skill wrote on its last run, or an earlier report. For PHOTOS use view_drive_images.

    filename: the bare filename, e.g. "audit_state.json".
    folder:   Drive folder NAME or id. Not created if missing — reading is not a reason to make one.

    Returns {"found": true, "content": "...", ...}. A MISSING FILE OR FOLDER IS NOT AN ERROR: it
    comes back as {"found": false, "reason": ...}, because on the first run there is legitimately no
    manifest yet and that has to be tellable apart from Drive being down. Never cached — the manifest
    is the thing the OTHER machine just changed, so a stale read is the one failure that matters.
    """
    try:
        from board_mcp.drive_images import read_file

        return read_file(filename, folder)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


@mcp.tool()
def view_drive_images(names: str | None = None, folder: str | None = None, format: str = "inline") -> list:
    """See outfit photos from GOOGLE DRIVE inline (board #516) — the shared, seedable library.

    Same visual-read purpose as view_test_images, but sourced from Drive so the image set is not
    tied to one machine's disk. Use list_drive_images() first, then narrow with names=.

    names:  comma-separated filenames (extension optional). Omit to show the folder, capped.
    folder: Drive folder name or id; defaults to the Eura Test Images set.
    format: "inline" (default) embeds the image bytes as base64. "url" downloads
            nothing and returns {name, url, drive_file_id} — `url` is Drive's own
            webViewLink, so it opens straight from chat. Use it whenever the
            images are going to be viewed in a browser anyway; inline exists for
            looking at something together turn-by-turn.
    model: OPTIONAL override for THE READ's model (board #545) — e.g. "gpt-5.6-terra",
           "claude-opus-4-6", "claude-haiku-4-5". Omit for the shipping default (Sonnet). The
           provider follows from the model name. It is part of the cache key, so two models on
           the same photo are two separate runs and never served from each other.
    """
    if format not in ("inline", "url"):
        return [f"format must be 'inline' or 'url', got {format!r}"]
    try:
        from board_mcp.drive_images import fetch_image, list_images

        imgs = list_images(folder)
    except Exception as e:
        return [f"drive unavailable: {e}"]
    if not imgs:
        return ["(folder is empty — or the scope cannot see its contents)"]

    if names:
        wanted = {n.strip().lower().rsplit(".", 1)[0] for n in names.split(",") if n.strip()}
        imgs = [i for i in imgs if i["name"].lower().rsplit(".", 1)[0] in wanted]
        if not imgs:
            return [f"no image in that folder matches {names!r}"]

    CAP = 30
    truncated = len(imgs) > CAP
    out: list = [f"{len(imgs)} image(s) from Drive" + (f" — showing first {CAP}" if truncated else "")]
    for i in imgs[:CAP]:
        if format == "url":
            # Never call fetch_image here — the whole point is to not move bytes.
            out.append({"name": i["name"], "url": i.get("link", ""), "drive_file_id": i["id"]})
            continue
        try:
            data = fetch_image(i["id"])
        except Exception as e:
            out.append(f"{i['name']}: could not download ({e})")
            continue
        fmt = "png" if i["mime"].endswith("png") else "webp" if i["mime"].endswith("webp") else "jpeg"
        out.append(i["name"])
        out.append(Image(data=data, format=fmt))
    if truncated:
        out.append(f'... {len(imgs) - CAP} more — narrow with names="{imgs[0]["name"]}"')
    return out


# ---------------------------------------------------------------------------
# Pipeline inspection (board #517) — the reasoner, stage by stage.
#
# Each tool returns the FULL structured artifact for one layer, not a summary, because the point is
# to see what the layer ACTUALLY emitted. The five run off ONE cached pipeline run per
# (image, occasion, weather, conversation[, user_id]) — so inspecting all five costs one ~35s run,
# and the stages you compare are guaranteed to come from the SAME run rather than from separate ones
# that happened to be asked the same question.
# ---------------------------------------------------------------------------


def _inspect_err(e: Exception) -> dict[str, Any]:
    return {"error": f"{type(e).__name__}: {e}"}


@mcp.tool()
async def inspect_observation(
    image: str,
    occasion: str | None = None,
    weather: str | None = None,
    said: str | None = None,
    model: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    """OBSERVATION (was A / perception) — what Eura SEES. Garments, palette, framing.

    Taste-blind and judgement-free by design: an opinion appearing in this output is a bug, not a
    feature. Start here when the coaching is wrong — if she misread the clothes, nothing downstream
    can be right, and no amount of tuning THE READ will fix it.


    PASS THE SAME occasion/weather/said YOU WILL PASS TO THE OTHER STAGES. This stage's own
    output barely depends on them — but the underlying run is SHARED across all five tools and
    KEYED on them, so calling this bare and then another stage with an occasion pays for TWO
    full runs and compares two different runs. Matching arguments is what makes the stages
    comparable, which is the entire point of the tool.

    image:  filename from list_drive_images() (extension optional).
    folder: Drive folder name or id; defaults to the Eura Test Images set.
    model: OPTIONAL override for THE READ's model (board #545) — e.g. "gpt-5.6-terra",
           "claude-opus-4-6", "claude-haiku-4-5". Omit for the shipping default (Sonnet). The
           provider follows from the model name. It is part of the cache key, so two models on
           the same photo are two separate runs and never served from each other.
    """
    try:
        from board_mcp.pipeline_inspect import _run_ab, load_image, render_observation

        lines = [ln.strip() for ln in (said or "").splitlines() if ln.strip()]
        ab, _ = await _run_ab(load_image(image, folder), occasion, weather, lines, model)
        return render_observation(ab)
    except Exception as e:
        return _inspect_err(e)


@mcp.tool()
async def inspect_read(
    image: str,
    occasion: str | None = None,
    weather: str | None = None,
    said: str | None = None,
    model: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    """THE READ (was B / verdict) — what Eura THINKS about the clothes as clothes.

    Taste-blind: this is craft judgement, not preference. Returns the full block — what's carrying
    it, the direction and aesthetic read, all four mechanics, and any breaks.

    Read it whole, not by break count (#517). Zero breaks is not zero opinion — a stylist saying
    "the proportions are doing the work here, palette is cohesive" has given a rich read with nothing
    to fix. Judge it on whether the read is USEFUL and TRUE of the photo.

    occasion: what he says he's dressing for. THE READ only uses it descriptively (it does not own
              occasion fit — THE ROOM does), but passing it keeps parity with a real turn.
    """
    try:
        from board_mcp.pipeline_inspect import _run_ab, load_image, render_read

        lines = [ln.strip() for ln in (said or "").splitlines() if ln.strip()]
        ab, _ = await _run_ab(load_image(image, folder), occasion, weather, lines, model)
        return render_read(ab)
    except Exception as e:
        return _inspect_err(e)


@mcp.tool()
async def inspect_room(
    image: str,
    occasion: str | None = None,
    weather: str | None = None,
    said: str | None = None,
    model: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    """THE ROOM (was situation) — does it suit WHERE HE IS GOING.

    Owns occasion, setting and weather fit, and owns the decision to ASK rather than guess. Runs
    parallel to THE READ, so it is free on the wall clock.

    Watch two things: whether needs_clarification fires when the occasion is genuinely unknown (that
    is the defer-and-ask path), and whether context_used shows it actually reading `said` rather than
    ignoring it.

    weather: e.g. "8C and raining".
    said:    what he said earlier this conversation, one turn per line — this is the (e) input.
    """
    try:
        from board_mcp.pipeline_inspect import _run_ab, load_image, render_room

        lines = [ln.strip() for ln in (said or "").splitlines() if ln.strip()]
        ab, _ = await _run_ab(load_image(image, folder), occasion, weather, lines, model)
        return render_room(ab)
    except Exception as e:
        return _inspect_err(e)


@mcp.tool()
async def inspect_taste(
    image: str,
    user_id: str,
    occasion: str | None = None,
    weather: str | None = None,
    said: str | None = None,
    model: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    """THE TASTE (was C / fit) — does it suit HIM. Ranked fixes, lane alignment, recognition.

    The ONLY layer that knows who he is: it resolves his taste identity and closet from the DB, so
    user_id is required and is not optional decoration. The sharpest calibration move available is
    to run the SAME photo against two user_ids — everything upstream should be identical and this
    layer should differ. If it doesn't, taste is not reaching the output.

    user_id: EITHER the readable slug you seeded with ("test_audit_jordan") OR its UUID — they
             resolve to the same user and share one cached run (board #698).

    Requires DB access and costs a full upstream run (~35s) the first time per photo+context.
    """
    try:
        from board_mcp.pipeline_inspect import _run_full, load_image, render_taste

        lines = [ln.strip() for ln in (said or "").splitlines() if ln.strip()]
        art = await _run_full(load_image(image, folder), user_id, occasion, weather, lines, model)
        return render_taste(art)
    except Exception as e:
        return _inspect_err(e)


@mcp.tool()
async def inspect_call(
    image: str,
    user_id: str,
    occasion: str | None = None,
    weather: str | None = None,
    said: str | None = None,
    model: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    """THE CALL — the final yes / almost / no, WITH the inputs that produced it.

    Not a model: it is arithmetic at the join, from THE ROOM's occasion_fit and the worst break
    severity in THE READ. Shown with its inputs so a surprising verdict points at the layer that
    caused it instead of starting an argument about the verdict itself.

    Also returns per-stage timings from the real run — the honest latency breakdown.

    user_id: readable slug or UUID, as for inspect_taste (board #698).
    """
    try:
        from board_mcp.pipeline_inspect import _run_full, load_image, render_call

        lines = [ln.strip() for ln in (said or "").splitlines() if ln.strip()]
        art = await _run_full(load_image(image, folder), user_id, occasion, weather, lines, model)
        return render_call(art)
    except Exception as e:
        return _inspect_err(e)


@mcp.tool()
async def inspect_coaching(
    image: str,
    user_id: str,
    occasion: str | None = None,
    weather: str | None = None,
    said: str | None = None,
    analysis_mode: bool = False,
    model: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    """COACHING — the sentence the user actually hears (board #700). The sixth stage.

    Read off the SAME cached run as the other five, so the line and the CALL displayed above it came
    from one pipeline run rather than two that were asked the same question.

    WHY THIS ONE MATTERS MOST: THE CALL is persona-invariant by construction — two opposite taste
    identities return the same yes/almost/no. THE TASTE differentiates and then that differentiation
    vanishes before anything the user would hear. Coaching is rendered through a controller built for
    a specific user_id, so it is the ONLY stage that can show whether taste survives all the way into
    the spoken line. Same photo, two personas, two clearly different lines is the direct evidence for
    the product claim. Two lines that read the same is a finding.

    READ THESE TWO FIELDS BEFORE THE LINE:
      narration_failed true means the model call fell through to the narrator's fallback line, which
                       reads like a real (bad) coaching line and would otherwise be graded as one.
                       VOID THE ROW; it is a failed run, not a data point. Since board #711 this is
                       the only such signal — used_fork went with the flag, because there is one
                       coaching path now and no wrong branch left to take.
      one_sample       always true. The line is ONE sample from a stochastic call — treat similarity
                       between two personas' lines as advisory, never as a hard flag.

    `coaching_ms` is how long the SPOKEN LINE took. Read it against the four reasoner phase
    timings on THE CALL (`inspect_call.timings` / `.cost.by_phase`): together they are the whole
    turn, and they are the two halves worth separating — "she took 11s to look and 4s to talk"
    says which half to optimise where one summed number does not. A row served from cache carries
    the latency of the call it is showing you; `cache` says which it is.

    The line is CACHED per (run, utterance, analysis_mode), so a regenerated report shows the same
    line. Changed inputs are a new key and a fresh answer — the cache pins only the case of an
    identical question in an identical run being given different words.

    analysis_mode: defaults to False, the voice coaching path the audit grades. True is the
                   score-led variant ("Solid 8.") and is not what the report is about.
    """
    try:
        from board_mcp.pipeline_inspect import _run_coaching, load_image

        lines = [ln.strip() for ln in (said or "").splitlines() if ln.strip()]
        return await _run_coaching(load_image(image, folder), user_id, occasion, weather, lines, analysis_mode, model)
    except Exception as e:
        return _inspect_err(e)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
