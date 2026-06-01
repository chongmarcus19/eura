#!/usr/bin/env python3
"""Stage A — observation extraction for the Eura style-rule pipeline.

Per run:  discover (bridge) -> download (+hash) -> gate+extract (vision) -> validate -> write JSONL

Outputs (append-only, in the run's --out dir):
  observations.jsonl   admitted on-body outfit observations (v0.3 schema)
  drops.jsonl          versioned drop log: {item_id, image_content_hash, gate_decision,
                       gate_version, prompt_version, query, reason}

Vision backend:
  - ANTHROPIC_API_KEY set  -> calls Claude vision directly (one call per pin).
  - no key                 -> stages a manual batch (to_extract/<id>.json + the image), which a
                              vision model (incl. Claude Code) fills in; re-run with --ingest to
                              validate + write them. Same loop, just a human/agent in the seam.

Usage:
  python stage_a.py discover  --config config.json          # bridge -> download -> stage batch
  python stage_a.py extract   --config config.json          # API backend (needs key)
  python stage_a.py ingest    --config config.json          # read filled to_extract/*.json -> jsonl
"""
import os, sys, json, time, hashlib, argparse, pathlib, datetime, urllib.request

BRIDGE = "http://127.0.0.1:10086/command"
SCHEMA_VERSION = "0.3"
GATE_VERSION = "ga-0.3"                       # bump when the gate logic in the prompt changes
HERE = pathlib.Path(__file__).resolve().parent

ADMITTED_IMAGE_TYPE = "outfit_on_body"
DROP_EXCLUDED_PROVENANCE = {"illustration"}  # likely_synthetic is admitted but flagged for Stage B


# ---------------- bridge ----------------

def bridge(action, args=None, session="s1", timeout=60):
    body = json.dumps({"action": action, "args": args or {}, "session": session}).encode()
    req = urllib.request.Request(BRIDGE, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


COLLECT_JS = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  for (let i = 0; i < %d; i++) { window.scrollBy(0, document.body.scrollHeight); await sleep(1400); }
  const out = []; const seen = new Set();
  document.querySelectorAll('a[href*="/pin/"]').forEach(a => {
    const m = a.getAttribute('href').match(/\/pin\/(\d+)/);
    if (!m || seen.has(m[1])) return;
    let card = a;
    for (let i = 0; i < 6 && card.parentElement; i++) card = card.parentElement;
    const img = card.querySelector('img[src*="pinimg.com"]:not([src*="/60x60/"]):not([src*="/30x30/"])');
    if (!img) return;
    seen.add(m[1]);
    out.push({ pin: m[1], href: a.href, img: img.src, alt: (img.alt || '').slice(0, 240) || null });
  });
  return JSON.stringify(out);
})()
"""


def _count_pins(sess):
    js = r'''(() => document.querySelectorAll('a[href*="/pin/"]').length)()'''
    try:
        r = bridge("evaluate", {"code": js}, session=sess, timeout=30)
        return int(r["data"]["value"]) if r.get("ok") else 0
    except Exception:
        return 0


def discover_pins(cfg):
    """Navigate the query/board, wait for the grid to hydrate, scroll, collect pin refs."""
    if cfg.get("board_url"):
        url = cfg["board_url"]
    else:
        import urllib.parse
        url = "https://www.pinterest.com/search/pins/?q=" + urllib.parse.quote(cfg["query"])
    sess = cfg.get("session", "s1")
    min_grid = int(cfg.get("min_grid", 10))
    got = 0
    for attempt in range(int(cfg.get("nav_retries", 3))):
        bridge("navigate", {"url": url, "newTab": attempt == 0}, session=sess)
        deadline = time.time() + 25                       # wait for the grid to hydrate
        while time.time() < deadline:
            got = _count_pins(sess)
            if got >= min_grid:
                break
            time.sleep(2)
        if got >= min_grid:
            break
        print(f"  grid sparse ({got} pins, attempt {attempt+1}/{cfg.get('nav_retries',3)}) — likely throttled; retrying after pause")
        time.sleep(8)
    scrolls = int(cfg.get("scrolls", 6))
    resp = bridge("evaluate", {"code": COLLECT_JS % scrolls}, session=sess, timeout=120)
    pins = json.loads(resp["data"]["value"])
    limit = cfg.get("limit")
    return pins[:limit] if limit else pins


# ---------------- download ----------------

def upscale(img_url, size="736x"):
    # i.pinimg.com/236x/ab/.. -> i.pinimg.com/736x/ab/..
    for s in ("/236x/", "/474x/", "/564x/", "/60x60/"):
        if s in img_url:
            return img_url.replace(s, "/%s/" % size)
    return img_url


def download(img_url, dest_dir):
    url = upscale(img_url)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    h = hashlib.sha256(data).hexdigest()
    path = dest_dir / (h[:16] + ".jpg")
    path.write_bytes(data)
    return path, h


# ---------------- versioning ----------------

def prompt_version():
    p = (HERE / "extraction_prompt.md").read_bytes()
    return "sha256:" + hashlib.sha256(p).hexdigest()[:12]


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def load_vocab():
    return json.loads((HERE / "aesthetic_vocab.json").read_text())["aesthetics"]


# ---------------- validate ----------------

REQUIRED_ADMIT = ["image_type", "image_provenance", "subject_count", "matches_target",
                  "garments", "proportion", "color_palette", "aesthetic_tags",
                  "extraction_confidence"]


def validate_observation(obs, vocab):
    """Return (ok, reason). Enforces the v0.3 contract."""
    for k in REQUIRED_ADMIT:
        if k not in obs:
            return False, f"missing field: {k}"
    if obs["image_type"] != ADMITTED_IMAGE_TYPE:
        return False, f"not admitted image_type: {obs['image_type']}"
    if obs.get("subject_count") != 1:
        return False, f"subject_count != 1 ({obs.get('subject_count')})"
    if not isinstance(obs.get("garments"), list) or not obs["garments"]:
        return False, "garments empty"
    bad = [t for t in obs.get("aesthetic_tags", []) if t not in vocab]
    if bad:
        return False, f"aesthetic_tags off-vocab: {bad}"
    if obs.get("extraction_confidence") not in ("high", "med", "low"):
        return False, "bad extraction_confidence"
    return True, "ok"


# ---------------- record assembly ----------------

def make_source(pin, image_hash, cfg):
    return {
        "platform": "pinterest",
        "discovery_mode": "board" if cfg.get("board_url") else "search",
        "query": cfg.get("query") or cfg.get("board_url"),
        "board_id": cfg.get("board_id"),
        "source_authority": "mined_default",
        "target_conditions": cfg.get("target_conditions", {}),
        "item_id": pin["pin"],
        "item_url": pin["href"],
        "image_url": pin["img"],
        "image_content_hash": "sha256:" + image_hash,   # integrity/dedup only (bytes not kept)
        "captured_at": now_iso(),
    }


def uuid_from(item_id, image_hash):
    return hashlib.sha256((item_id + image_hash).encode()).hexdigest()[:32]


def admit_record(pin, extraction, image_hash, cfg):
    rec = {
        "observation_id": uuid_from(pin["pin"], image_hash),
        "schema_version": SCHEMA_VERSION,
        "prompt_version": prompt_version(),
        "gate_version": GATE_VERSION,
        "source": make_source(pin, image_hash, cfg),
    }
    for k in ("image_type", "image_provenance", "subject_count", "matches_target",
              "garments", "layering", "silhouette", "proportion", "color_palette",
              "footwear_summary", "occasion_signals", "aesthetic_tags", "aesthetic_confirmed",
              "raw_caption", "extractor_notes", "extraction_confidence"):
        rec[k] = extraction.get(k)
    return rec


def drop_record(pin, gate, image_hash, cfg, reason):
    return {
        "item_id": pin["pin"],
        "image_content_hash": "sha256:" + image_hash,
        "gate_decision": gate,
        "image_type": gate.get("image_type") if isinstance(gate, dict) else None,
        "gate_version": GATE_VERSION,
        "prompt_version": prompt_version(),
        "query": cfg.get("query") or cfg.get("board_url"),
        "reason": reason,
        "captured_at": now_iso(),
    }


# ---------------- vision backends ----------------

def build_prompt(caption, target_conditions, vocab):
    tmpl = (HERE / "extraction_prompt.md").read_text()
    return (tmpl.replace("{VOCAB}", json.dumps(vocab))
                .replace("{CAPTION}", json.dumps(caption))
                .replace("{TARGET_CONDITIONS}", json.dumps(target_conditions)))


def extract_via_api(image_path, prompt, model):
    import anthropic, base64
    client = anthropic.Anthropic()
    b64 = base64.b64encode(image_path.read_bytes()).decode()
    msg = client.messages.create(
        model=model, max_tokens=1500,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
            {"type": "text", "text": prompt},
        ]}],
    )
    text = msg.content[0].text.strip()
    if text.startswith("```"):
        text = text.split("```")[1].lstrip("json").strip()
    return json.loads(text)


# ---------------- commands ----------------

def cmd_discover(cfg, out):
    """Discover + download + stage a manual batch (no API key needed)."""
    imgs = out / "images"; todo = out / "to_extract"
    imgs.mkdir(parents=True, exist_ok=True); todo.mkdir(parents=True, exist_ok=True)
    vocab = load_vocab()
    pins = discover_pins(cfg)
    print(f"discovered {len(pins)} pins")
    manifest = []
    for i, pin in enumerate(pins):
        try:
            path, h = download(pin["img"], imgs)
        except Exception as e:
            print(f"  [{i}] download failed {pin['pin']}: {e}"); continue
        task = {
            "pin": pin, "image_path": str(path), "image_content_hash": h,
            "caption": pin.get("alt"), "target_conditions": cfg.get("target_conditions", {}),
            "prompt": build_prompt(pin.get("alt"), cfg.get("target_conditions", {}), vocab),
            "_fill_with": "the JSON object the prompt asks for (decision admit/drop ...)",
            "extraction": None,
        }
        (todo / f"{pin['pin']}.json").write_text(json.dumps(task, indent=2))
        manifest.append({"pin": pin["pin"], "image": str(path), "hash": h})
        print(f"  [{i}] staged {pin['pin']}  ({path.name})")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(f"\nStaged {len(manifest)} tasks in {todo}")
    print("Fill each task's 'extraction' field (run the prompt through a vision model), then:")
    print(f"  python {pathlib.Path(__file__).name} ingest --config <cfg>")


def cmd_extract(cfg, out):
    """API backend: fill + write in one shot (needs ANTHROPIC_API_KEY)."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY not set — use `discover` then `ingest`, or set a key.")
    vocab = load_vocab(); model = cfg.get("model", "claude-sonnet-4-6")
    imgs = out / "images"; imgs.mkdir(parents=True, exist_ok=True)
    pins = discover_pins(cfg)
    print(f"discovered {len(pins)} pins; extracting via {model}")
    for i, pin in enumerate(pins):
        try:
            path, h = download(pin["img"], imgs)
            ext = extract_via_api(path, build_prompt(pin.get("alt"), cfg.get("target_conditions", {}), vocab), model)
        except Exception as e:
            print(f"  [{i}] {pin['pin']} error: {e}"); continue
        _commit(pin, ext, h, cfg, out)


def cmd_ingest(cfg, out):
    """Read filled to_extract/*.json -> validate -> write jsonl."""
    todo = out / "to_extract"
    files = sorted(todo.glob("*.json"))
    print(f"ingesting {len(files)} tasks")
    n_admit = n_drop = n_skip = 0
    for f in files:
        task = json.loads(f.read_text())
        ext = task.get("extraction")
        if ext is None:
            n_skip += 1; continue
        a, d = _commit(task["pin"], ext, task["image_content_hash"], cfg, out)
        n_admit += a; n_drop += d
    print(f"admitted {n_admit}, dropped {n_drop}, unfilled {n_skip}")


def _commit(pin, ext, image_hash, cfg, out):
    """Validate one extraction and append to observations/drops. Returns (admits, drops)."""
    vocab = load_vocab()
    obs_f = out / "observations.jsonl"; drop_f = out / "drops.jsonl"
    if ext.get("decision") == "drop" or ext.get("image_type") != ADMITTED_IMAGE_TYPE:
        _append(drop_f, drop_record(pin, ext, image_hash, cfg, ext.get("reason", "gated")))
        print(f"  drop {pin['pin']}: {ext.get('image_type')} / {ext.get('reason')}")
        return 0, 1
    ok, reason = validate_observation(ext, vocab)
    if not ok:
        _append(drop_f, drop_record(pin, ext, image_hash, cfg, "schema_invalid: " + reason))
        print(f"  drop {pin['pin']}: schema_invalid: {reason}")
        return 0, 1
    _append(obs_f, admit_record(pin, ext, image_hash, cfg))
    print(f"  admit {pin['pin']}: {ext.get('aesthetic_tags')} | {ext.get('proportion')}")
    return 1, 0


def _append(path, obj):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


# ---------------- main ----------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["discover", "extract", "ingest"])
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = json.loads(pathlib.Path(args.config).read_text())
    out = pathlib.Path(cfg.get("out", "runs/" + cfg.get("run_name", "run")))
    out.mkdir(parents=True, exist_ok=True)
    {"discover": cmd_discover, "extract": cmd_extract, "ingest": cmd_ingest}[args.cmd](cfg, out)


if __name__ == "__main__":
    main()
