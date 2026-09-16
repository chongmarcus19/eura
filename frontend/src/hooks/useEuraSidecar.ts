/**
 * useEuraSidecar — Data channel hook (replaces LiveKit data channel)
 *
 * Connects to the WebSocket sidecar on our backend for all non-voice data:
 * outfit cards, shop products, reference cards, camera invocation frames, etc.
 *
 * Voice flows through Hume EVI (useHumeEVI).
 * Data flows through this WebSocket (useEuraSidecar).
 */

import { useState, useCallback, useEffect, useRef } from "react";
import { ensureValidToken } from "../services/api/auth.service";
import { API_BASE_URL } from "../services/api/config";
import { getVoiceTicket } from "../services/api/voice.service";
import type { LookBoard, ShopProduct, ReferenceCard } from "../services/api/types";
import { parseLookBoardMessage } from "./lookBoardMessage";

// Types shared with other components (previously exported from useLiveKit)
export interface OutfitItem {
  item_id: string;
  category: string;
  color: string;
  display_name: string;
  description: string;
  image: string; // base64 JPEG
}

/**
 * One product from a shop turn — what Eura is naming out loud right now.
 *
 * Not an OutfitItem, and deliberately not carried on the outfit_item message: an outfit item is
 * something the user is understood to own (item_id, layer/category, a base64 crop of the real
 * garment); a product is something they could buy (price, merchant, a URL to open). No field is
 * shared but the image, and even that differs — base64 there, a remote URL here.
 *
 * Every field is a string and may be empty: the backend whitelists these off the Mart engine's
 * result and empties are normal (a resale listing with no brand, a pick with no thumbnail).
 *
 * THE TYPE MOVED to services/api/types.ts when the text door started sending the same payload —
 * it is the backend's card contract now, not this hook's private shape. Re-exported here so the
 * existing importers (LiveScreen, ShopProductStrip) are unaffected.
 */
export type { LookBoard, LookBoardSlot, ShopProduct, ReferenceCard } from "../services/api/types";

export interface OutfitGroup {
  label: string;
  items: OutfitItem[];
  score: number;
  reasoning: string;
  isComplete: boolean;
}

/**
 * Outcome of handing Eura an invocation frame.
 * - "ready"        — backend finished its camera read; the next coaching turn will see the outfit.
 * - "timeout"      — no ack in time; caller should speak anyway rather than leave the user hanging.
 * - "superseded"   — a newer invocation replaced this one.
 * - "not_connected"— sidecar socket wasn't open; the frame never left the phone.
 */
/** A shop search that is still running. `beat` is Eura's authored progress copy from the
 *  backend's bank — the phone speaks her words, it does not write them. */
export interface ShopPending {
  query: string;
  beat: string;
  at: number;
}

/** One line for the phone to speak on her behalf, stamped so a stale one is never re-spoken. */
export interface SpokenBeat {
  beat: string;
  at: number;
}

export type InvocationAck = "ready" | "timeout" | "superseded" | "not_connected";

/** What the phone knows about the camera and Eura can't see for herself. */
export interface CameraFeedback {
  /** Can the camera be opened at all? False once permission is denied — she stops offering. */
  available?: boolean;
  /** The user turned down a look. Includes the SILENT no: opening the camera and closing it. */
  declined?: boolean;
  /**
   * Is the camera on screen RIGHT NOW? Only the phone knows, so only the phone can say — and
   * without it the backend is blind to its own effect: it pushes an invoke, never learns whether a
   * camera appeared, and pushes another into an already-open one. (Hume splits one utterance into
   * two turns, so she really does ask twice.)
   */
  open?: boolean;
}

interface UseEuraSidecarOptions {
  /** Eura asked to look. The camera should open — she opens it, the user still works the shutter. */
  onCameraInvoke?: () => void;
}

interface UseEuraSidecarReturn {
  // Connection
  isConnected: boolean;
  isAgentReady: boolean;
  connectSidecar: (sessionId: string) => void;
  disconnectSidecar: () => void;

  // Outfit data (backend → frontend)
  currentOutfit: OutfitItem[] | null;
  isOutfitLoading: boolean;
  outfitLoadingTimedOut: boolean;
  dismissOutfit: () => void;

  // Multi-outfit support
  outfitGroups: OutfitGroup[] | null;
  activeOutfitIndex: number;
  setActiveOutfitIndex: (index: number) => void;
  isMultiOutfit: boolean;

  // Shop products (backend → frontend). Null until a shop turn actually pushes picks — there is
  // no loading state by design: the products arrive complete in one message or not at all, so
  // "she found nothing" and "commerce is switched off" both render as no cards rather than an
  // empty container or a spinner with nothing coming.
  shopProducts: ShopProduct[] | null;
  /** The same strip with retailer links resolved. Separate state so it patches, not duplicates. */
  shopProductsResolved: ShopProduct[] | null;
  /** The search behind `shopProducts` ("Uniqlo shirts"), for the strip header. Null pre-label. */
  shopProductsLabel: string | null;
  /** A search is running and she has already said her bridge line. Null once it terminates. */
  shopPending: ShopPending | null;
  /** Set when the backend says this turn is substantive enough to cover the wait. */
  thinkingAck: { intent: string; turnId: string; at: number; audible: boolean } | null;
  /** One authored line to speak when the cards land, so the payoff is not silent. */
  shopDoneBeat: SpokenBeat | null;
  dismissShopProducts: () => void;

  // The coaching turn's reference cards — the pieces she NAMED, not shop picks. A list because
  // an outfit reply names three or four, and ORDERED head-to-toe with alternatives for one slot
  // adjacent ("jeans" next to "chinos"). Render in the order received; do not re-sort.
  referenceCards: ReferenceCard[] | null;
  dismissReferenceCards: () => void;

  // One complete deterministic composition. There is no partial/loading state.
  lookBoard: LookBoard | null;
  dismissLookBoard: () => void;

  // Visualization

  // Frontend → backend commands
  sendMicMuted: (muted: boolean) => void;
  sendAddToCloset: (imageBytes: Uint8Array) => void;
  /** Report what only the phone knows: camera permission, and a declined look. */
  sendCameraFeedback: (feedback: CameraFeedback) => void;
  /** Leave transient visual-processing mode after a library/history photo. */
  settlePhotoContext: () => void;
  /**
   * Explicit camera invocation: hand Eura a photo she was invited to look at.
   * Sends the frame (0x03) and resolves once the backend acks that its camera read landed, so the
   * caller can wait before prompting her to speak — otherwise she'd answer about a photo she hasn't
   * finished looking at. Always resolves (see InvocationAck); never rejects.
   */
  sendInvocationFrame: (imageBytes: Uint8Array) => Promise<InvocationAck>;
}

// Derive sidecar WebSocket URL from API base URL.
// Voice ticket is the preferred credential (F2); JWT kept as fallback during rollout.
async function getSidecarUrl(sessionId: string): Promise<string> {
  const base = API_BASE_URL.replace(/^http/, "ws");
  const token = await ensureValidToken();
  let url = `${base}/ws/${sessionId}`;
  const params: string[] = [];
  const ticket = getVoiceTicket();
  if (ticket) params.push(`voice_ticket=${encodeURIComponent(ticket)}`);
  if (token) params.push(`token=${encodeURIComponent(token)}`);
  if (params.length) url += `?${params.join("&")}`;
  return url;
}

const BINARY_ADD_TO_CLOSET = 0x02;
const BINARY_ADD_TO_CONTEXT = 0x03;

const OUTFIT_LOADING_TIMEOUT = 60_000; // 60s — outfit generation can take a while

// We're only waiting for the backend to confirm the photo is on the controller — a synchronous
// set_frame, so this is a network round-trip and nothing more. (It used to wait on the ingest CV
// read as well, which runs for tens of seconds: the phone sat through 8s of dead air on the first
// device test and timed out anyway. Eura never needed it — the analyze path runs its own vision
// call on the same photo, and the ingest read lands as cv_context for the NEXT turn.)
const INVOCATION_ACK_TIMEOUT = 3_000;

export function useEuraSidecar(options: UseEuraSidecarOptions = {}): UseEuraSidecarReturn {
  const onCameraInvokeRef = useRef(options.onCameraInvoke);
  onCameraInvokeRef.current = options.onCameraInvoke;

  const wsRef = useRef<WebSocket | null>(null);
  // A socket we've replaced but not yet closed (we hold it open until the replacement is live — see
  // connectSidecar). Tracked on a ref so teardown can close it: a phantom open sidecar would keep
  // the backend's "user still has a live session" guard true forever, and session-end distillation
  // would never run for that user.
  const supersededRef = useRef<WebSocket | null>(null);
  const currentSessionIdRef = useRef<string | null>(null);
  const [isConnected, setIsConnected] = useState(false);
  const [isAgentReady, setIsAgentReady] = useState(false);

  // Outfit state
  const [currentOutfit, setCurrentOutfit] = useState<OutfitItem[] | null>(null);
  const [outfitGroups, setOutfitGroups] = useState<OutfitGroup[] | null>(null);
  const [activeOutfitIndex, setActiveOutfitIndex] = useState(0);
  const [isOutfitLoading, setIsOutfitLoading] = useState(false);
  const [outfitLoadingTimedOut, setOutfitLoadingTimedOut] = useState(false);
  const outfitLoadingTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Pending outfit items (accumulate until header.total_items is reached)
  const pendingItemsRef = useRef<OutfitItem[]>([]);
  const expectedItemCountRef = useRef(0);
  const pendingGroupsRef = useRef<Map<number, { header: any; items: OutfitItem[] }>>(new Map());

  // In-flight invocation waiting on the backend's camera-read ack
  const invocationWaiterRef = useRef<{
    resolve: (ack: InvocationAck) => void;
    timer: ReturnType<typeof setTimeout>;
  } | null>(null);

  // Acks we've stopped waiting for but that are still coming (the read outlived our timeout, or a
  // newer photo replaced it). The ack carries no id, so a late one would otherwise resolve the NEXT
  // invocation's wait and prompt Eura about a photo she hasn't finished reading. Count them and
  // drop exactly that many.
  const staleAcksRef = useRef(0);

  // Shop products — the picks from the shop turn Eura is narrating right now.
  const [shopProducts, setShopProducts] = useState<ShopProduct[] | null>(null);
  const [shopProductsResolved, setShopProductsResolved] = useState<ShopProduct[] | null>(null);
  const [shopProductsLabel, setShopProductsLabel] = useState<string | null>(null);
  const [shopPending, setShopPending] = useState<ShopPending | null>(null);
  // The thinking-ack signal. `at` is what makes each turn's ack distinct — the
  // consumer keys 'already played this turn' off it, so a duplicate frame cannot
  // double the sound.
  const [thinkingAck, setThinkingAck] = useState<{
    intent: string;
    turnId: string;
    at: number;
    audible: boolean;
  } | null>(null);
  const [shopDoneBeat, setShopDoneBeat] = useState<SpokenBeat | null>(null);
  const [referenceCards, setReferenceCards] = useState<ReferenceCard[] | null>(null);
  const [lookBoard, setLookBoard] = useState<LookBoard | null>(null);
  const lastLookBoardIdRef = useRef<string | null>(null);

  // Visualization

  /** Resolve the in-flight invocation wait, if any. Returns whether there was one to settle. */
  const settleInvocation = useCallback((ack: InvocationAck): boolean => {
    const waiter = invocationWaiterRef.current;
    if (!waiter) return false;
    invocationWaiterRef.current = null;
    clearTimeout(waiter.timer);
    waiter.resolve(ack);
    return true;
  }, []);

  const sendJSON = useCallback((data: Record<string, unknown>) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(data));
    }
  }, []);

  const sendBinary = useCallback((typePrefix: number, data: Uint8Array) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      const message = new Uint8Array(1 + data.length);
      message[0] = typePrefix;
      message.set(data, 1);
      wsRef.current.send(message);
    }
  }, []);

  const handleMessage = useCallback(
    (event: MessageEvent) => {
      if (typeof event.data !== "string") return;

      let msg: any;
      try {
        msg = JSON.parse(event.data);
      } catch {
        console.warn("[Sidecar] Invalid JSON received");
        return;
      }

      switch (msg.type) {
        case "agent_ready":
          setIsAgentReady(true);
          console.log("[Sidecar] Agent ready");
          break;

        case "invocation_frame_ready":
          // The photo is on the controller — Eura's turn can go.
          if (staleAcksRef.current > 0) {
            staleAcksRef.current -= 1;
            console.log("[Sidecar] Dropping stale invocation ack (belongs to an abandoned photo)");
            break;
          }
          console.log("[Sidecar] Invocation frame ready — frame_set:", msg.frame_set ?? false);
          settleInvocation("ready");
          break;

        case "camera_invoke":
          // Eura asked to see something. Open the camera — she never gets the shutter.
          console.log("[Sidecar] Eura invoked the camera");
          onCameraInvokeRef.current?.();
          break;

        case "invocation_cv_ready":
          // The slow ingest read finished. Nothing waits on it — it lands as cv_context to make the
          // NEXT coaching turn outfit-aware. Logged so its latency stays visible.
          console.log("[Sidecar] Camera read landed — cv_items:", msg.cv_items ?? 0);
          break;

        case "outfit_header": {
          const outfitIdx = msg.outfit_index ?? 0;
          const totalOutfits = msg.total_outfits ?? 1;

          if (totalOutfits > 1) {
            // Multi-outfit: accumulate into groups
            pendingGroupsRef.current.set(outfitIdx, {
              header: msg,
              items: [],
            });
          } else {
            // Single outfit
            expectedItemCountRef.current = msg.total_items;
            pendingItemsRef.current = [];
            setIsOutfitLoading(true);
            setOutfitLoadingTimedOut(false);

            if (outfitLoadingTimer.current) clearTimeout(outfitLoadingTimer.current);
            outfitLoadingTimer.current = setTimeout(() => {
              setOutfitLoadingTimedOut(true);
            }, OUTFIT_LOADING_TIMEOUT);
          }
          break;
        }

        case "outfit_item": {
          const item: OutfitItem = {
            item_id: msg.item_id,
            category: msg.category,
            color: msg.color,
            display_name: msg.display_name,
            description: msg.description || msg.display_name,
            image: msg.image,
          };

          const outfitIdx = msg.outfit_index ?? 0;
          const totalOutfits = (msg as any).total_outfits ?? 1;

          if (totalOutfits > 1 || pendingGroupsRef.current.has(outfitIdx)) {
            // Multi-outfit
            const group = pendingGroupsRef.current.get(outfitIdx);
            if (group) {
              group.items.push(item);
              // Check if this group is complete
              if (group.items.length >= group.header.total_items) {
                // Check if ALL groups are complete
                const allGroups = Array.from(pendingGroupsRef.current.values());
                const allComplete = allGroups.every((g) => g.items.length >= g.header.total_items);
                if (allComplete && allGroups.length >= (allGroups[0]?.header.total_outfits ?? 1)) {
                  const groups: OutfitGroup[] = allGroups.map((g) => ({
                    label: g.header.label || `Option ${g.header.outfit_index + 1}`,
                    items: g.items,
                    score: g.header.score,
                    reasoning: g.header.reasoning || "",
                    isComplete: true,
                  }));
                  setOutfitGroups(groups);
                  setCurrentOutfit(groups[0]?.items ?? null);
                  setActiveOutfitIndex(0);
                  setIsOutfitLoading(false);
                  if (outfitLoadingTimer.current) clearTimeout(outfitLoadingTimer.current);
                  pendingGroupsRef.current.clear();
                }
              }
            }
          } else {
            // Single outfit
            pendingItemsRef.current.push(item);
            if (pendingItemsRef.current.length >= expectedItemCountRef.current) {
              setCurrentOutfit([...pendingItemsRef.current]);
              setIsOutfitLoading(false);
              if (outfitLoadingTimer.current) clearTimeout(outfitLoadingTimer.current);
              pendingItemsRef.current = [];
            }
          }
          break;
        }

        case "thinking_ack": {
          // SHE IS THINKING AND THE PHONE IS SILENT. A coaching turn is ~5.2s median and ~94%
          // of it is model time, so the wait cannot be shortened — only covered. The backend
          // fires this the moment the intent is known (~1s in) against an answer at ~5s, and
          // it has already decided the turn deserves one (substantive intent, not the session's
          // first turn — controller/ack_transport.py). LiveScreen plays a BUNDLED clip; nothing
          // is sent through Hume, so there is no send to be refused and no turn to talk over.
          setThinkingAck({
            intent: typeof msg.intent === "string" ? msg.intent : "",
            turnId: typeof msg.turn_id === "string" ? msg.turn_id : `legacy:${Date.now()}`,
            at: Date.now(),
            audible: true,
          });
          break;
        }

        case "processing_started": {
          // Commerce already owns its spoken bridge/progress lifecycle. This signal changes only
          // the loading copy and orb, covering warm-search/slow-narration without stacking audio.
          setThinkingAck({
            intent: typeof msg.intent === "string" ? msg.intent : "",
            turnId: typeof msg.turn_id === "string" ? msg.turn_id : `legacy:${Date.now()}`,
            at: Date.now(),
            audible: false,
          });
          break;
        }

        case "shop_pending": {
          // THE SEARCH IS STILL RUNNING AND SHE HAS STOPPED TALKING. A cold SerpAPI query is
          // 7-9s; after the bridge line ("Let me pull a few options. One sec.") she was silent
          // until the results arrived, which on device reads as a freeze rather than a search.
          // LiveScreen speaks the carried beat once, gated on her not being mid-utterance.
          //
          // `beat` is Eura's authored copy from the backend's progress bank — the phone speaks
          // her words, it does not write them.
          setShopPending({
            query: typeof msg.query === "string" ? msg.query : "",
            beat: typeof msg.beat === "string" ? msg.beat : "",
            at: Date.now(),
          });
          break;
        }

        case "shop_done": {
          // TERMINAL, and it arrives on EVERY exit — cards, empty, or failed. Without that
          // guarantee a search that dies leaves the pending flag latched and the beat firing into
          // an empty session, which is worse than the silence it replaced.
          console.log("[Sidecar] Shop done:", msg.count, "failed:", msg.failed);
          setShopPending(null);
          if (typeof msg.beat === "string" && msg.beat.trim()) {
            setShopDoneBeat({ beat: msg.beat.trim(), at: Date.now() });
          }
          break;
        }

        case "shop_products_update": {
          // The SAME cards with their retailer links now resolved (EURA_SHOP_DEFER_LINKS).
          //
          // Kept in its OWN state, not folded back into `shopProducts`. Writing it there re-runs
          // the artifact effect with rewritten URLs, and until the signature stopped keying on
          // `product_url` that registered a second card strip for the same five shirts — the exact
          // duplicate a separate message type was supposed to prevent. The separate type alone
          // never prevented it; both handlers funnelled into one piece of state. LiveScreen patches
          // the artifact already on screen from here instead.
          const updated: ShopProduct[] = Array.isArray(msg.products) ? msg.products : [];
          if (updated.length > 0) setShopProductsResolved(updated);
          break;
        }

        case "shop_products": {
          // One atomic message carrying the whole list — no header, no expected count, no
          // assembly. It either arrives complete or it never arrives, so there is no partial
          // state here that could leave a card container half-drawn.
          const products: ShopProduct[] = Array.isArray(msg.products) ? msg.products : [];
          // WHAT THIS SEARCH WAS, from the backend (api/routes/hume.push_shop_products). The
          // strip header used to read "5 I'd look at", which says how many she picked and nothing
          // about what they are — and once two shop turns are stacked in the artifact history the
          // control offers "2" and "3" with no way to tell which pile is which. Optional: an
          // older backend sends no label and the count line still renders.
          setShopProductsLabel(
            typeof msg.label === "string" && msg.label.trim() ? msg.label.trim() : null,
          );
          console.log("[Sidecar] Shop products:", products.length, msg.label ?? "");
          // A zero-length list would render an empty strip. The backend doesn't send one, but
          // treat it as "no cards" rather than trusting that from the other side of a socket.
          setShopProducts(products.length > 0 ? products : null);
          break;
        }

        case "reference_card": {
          // One atomic message carrying the whole strip — same shape as shop_products and for
          // the same reason: it arrives complete or not at all, so there is no partial state
          // that could leave the strip half-drawn.
          //
          // ORDER IS MEANINGFUL and set by the backend: head-to-toe, with alternatives for one
          // slot adjacent ("jeans" beside "chinos"). Render as received — do not re-sort.
          const cards: ReferenceCard[] = Array.isArray(msg.cards) ? msg.cards : [];
          // An imageless card renders as an empty box, which is worse than nothing. The backend
          // filters these out, but don't trust that from the other side of a socket.
          const usable = cards.filter((c) => c && c.image_url && c.item_name);
          console.log("[Sidecar] Reference cards:", usable.length);
          setReferenceCards(usable.length > 0 ? usable : null);
          break;
        }

        case "look_board": {
          const board = parseLookBoardMessage(msg, lastLookBoardIdRef.current);
          if (!board) break;
          lastLookBoardIdRef.current = board.board_id;
          setLookBoard(board);
          // A board and a reference strip are two presentations of the same resolution.
          setReferenceCards(null);
          break;
        }

        default:
          console.log("[Sidecar] Unknown message type:", msg.type);
      }
    },
    [settleInvocation],
  );

  const connectSidecar = useCallback(
    async (sessionId: string) => {
      // Skip if we're already connected (or connecting) to this session.
      // Prevents thrashing when the caller's effect re-fires with the same
      // session_id — each reconnect wipes controller state on the backend.
      if (
        currentSessionIdRef.current === sessionId &&
        wsRef.current &&
        (wsRef.current.readyState === WebSocket.OPEN ||
          wsRef.current.readyState === WebSocket.CONNECTING)
      ) {
        return;
      }

      // OVERLAP the sockets — open the new one BEFORE closing the old.
      //
      // We used to close first, then `await` a token fetch, then open. That guaranteed a window
      // where the user had NO live sidecar. The backend's session-end teardown fires on the close,
      // asks "does this user still have a live sidecar?", sees none, and EVICTS the per-user
      // controller — wiping the conversation history, the FSM, camera_declined, and any camera
      // frame still in flight. Hume mints a fresh chatId on every reconnect (and E0714 forces one
      // after 120s of silence), so this fired on every reconnect: two quiet minutes and Eura had
      // forgotten the entire conversation.
      //
      // The backend is built for this overlap — `_finalize_session_end` skips the eviction outright
      // when another live session for the user exists, precisely so "a reconnect overlap or a second
      // device" can share one controller. We simply never gave it the overlap. Now the old socket
      // closes only once the new one is OPEN, so the guard always sees a live session and the
      // session survives the reconnect.
      currentSessionIdRef.current = sessionId;
      const url = await getSidecarUrl(sessionId);

      // A NEWER connect superseded us while we were fetching the token. Hume mints a fresh chatId
      // per reconnect and they can arrive in a burst, so this genuinely races. Bail before creating
      // a socket — installing a stale one over a newer one orphans the newer one, open, forever.
      if (currentSessionIdRef.current !== sessionId) {
        console.log("[Sidecar] Superseded while connecting — abandoning");
        return;
      }

      // Capture what we're replacing AFTER the await: whatever is current at INSTALL time is what
      // we must retire. Capturing before the await would miss a socket installed during it.
      const previous = wsRef.current;
      supersededRef.current = previous;

      const retirePrevious = () => {
        if (previous && previous !== wsRef.current) previous.close();
        if (supersededRef.current === previous) supersededRef.current = null;
      };

      console.log(`[Sidecar] Connecting to ${url.split("?")[0]}`);

      const ws = new WebSocket(url);
      ws.onopen = () => {
        console.log("[Sidecar] Connected");
        setIsConnected(true);
        // The new socket is live — NOW retire the old one. The backend sees a live session for this
        // user and leaves the controller (and the session) alone.
        retirePrevious();
      };
      ws.onmessage = handleMessage;
      ws.onerror = (e) => {
        console.error("[Sidecar] WebSocket error:", e);
        // The replacement never came up — don't strand the old socket open forever.
        retirePrevious();
      };
      ws.onclose = () => {
        console.log("[Sidecar] Disconnected");
        // Only the ACTIVE socket owns the connection state. A superseded socket closing (the
        // overlap above) must not report the user as disconnected.
        if (wsRef.current !== ws) return;
        setIsConnected(false);
        setIsAgentReady(false);
        // A thinking ack belongs to the session that delivered it. Leaving it armed here means
        // the next connection's `connected` transition can reuse a stale processing signal.
        setThinkingAck(null);
        // Don't strand a caller awaiting an ack that can no longer arrive.
        settleInvocation("not_connected");
        staleAcksRef.current = 0; // nothing can arrive on a dead socket
        currentSessionIdRef.current = null;
      };

      wsRef.current = ws;
    },
    [handleMessage, settleInvocation],
  );

  const disconnectSidecar = useCallback(() => {
    if (supersededRef.current) {
      supersededRef.current.close();
      supersededRef.current = null;
    }
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    currentSessionIdRef.current = null;
    setIsConnected(false);
    setIsAgentReady(false);
    setThinkingAck(null);
    settleInvocation("not_connected");
    staleAcksRef.current = 0;
    // Every visual belongs to the conversation that produced it. Without this,
    // hanging up and starting a new call can republish the prior session's
    // outfit/shop cards as soon as LiveScreen mounts its artifact observers.
    setShopProducts(null);
    setShopProductsResolved(null);
    setShopProductsLabel(null);
    setShopPending(null);
    setReferenceCards(null);
    setLookBoard(null);
    lastLookBoardIdRef.current = null;
    setCurrentOutfit(null);
    setOutfitGroups(null);
    setActiveOutfitIndex(0);
    setIsOutfitLoading(false);
    setOutfitLoadingTimedOut(false);
    pendingItemsRef.current = [];
    pendingGroupsRef.current.clear();
    if (outfitLoadingTimer.current) {
      clearTimeout(outfitLoadingTimer.current);
      outfitLoadingTimer.current = null;
    }
  }, [settleInvocation]);

  const dismissOutfit = useCallback(() => {
    setCurrentOutfit(null);
    setOutfitGroups(null);
    setActiveOutfitIndex(0);
    setIsOutfitLoading(false);
    setOutfitLoadingTimedOut(false);
    pendingItemsRef.current = [];
    pendingGroupsRef.current.clear();
  }, []);

  const dismissShopProducts = useCallback(() => {
    setShopProducts(null);
    setShopProductsResolved(null);
    setShopProductsLabel(null);
    setShopPending(null);
  }, []);

  const dismissReferenceCards = useCallback(() => {
    setReferenceCards(null);
  }, []);

  const dismissLookBoard = useCallback(() => {
    setLookBoard(null);
  }, []);

  // Frontend → backend commands
  const sendMicMuted = useCallback(
    (muted: boolean) => {
      sendJSON({ type: "mic_muted", muted });
    },
    [sendJSON],
  );

  const sendAddToCloset = useCallback(
    (imageBytes: Uint8Array) => {
      sendBinary(BINARY_ADD_TO_CLOSET, imageBytes);
    },
    [sendBinary],
  );

  const sendCameraFeedback = useCallback(
    (feedback: CameraFeedback) => {
      sendJSON({ type: "camera_feedback", ...feedback });
    },
    [sendJSON],
  );

  const settlePhotoContext = useCallback(() => {
    sendJSON({ type: "photo_context_settled" });
  }, [sendJSON]);

  const sendInvocationFrame = useCallback(
    (imageBytes: Uint8Array): Promise<InvocationAck> => {
      if (wsRef.current?.readyState !== WebSocket.OPEN) {
        return Promise.resolve<InvocationAck>("not_connected");
      }

      // A second invocation while one is in flight: the newer photo is the one she should answer
      // about, so retire the older wait rather than letting two turns race. Its ack is still coming.
      if (settleInvocation("superseded")) {
        staleAcksRef.current += 1;
      }

      sendBinary(BINARY_ADD_TO_CONTEXT, imageBytes);

      return new Promise<InvocationAck>((resolve) => {
        const timer = setTimeout(() => {
          invocationWaiterRef.current = null;
          // The read is slower than we're willing to wait, but it will still land and still ack.
          staleAcksRef.current += 1;
          console.warn("[Sidecar] Invocation ack timed out — speaking from the photo alone");
          resolve("timeout");
        }, INVOCATION_ACK_TIMEOUT);
        invocationWaiterRef.current = { resolve, timer };
      });
    },
    [sendBinary, settleInvocation],
  );

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (supersededRef.current) {
        supersededRef.current.close();
        supersededRef.current = null;
      }
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      if (outfitLoadingTimer.current) {
        clearTimeout(outfitLoadingTimer.current);
      }
      const waiter = invocationWaiterRef.current;
      if (waiter) {
        invocationWaiterRef.current = null;
        clearTimeout(waiter.timer);
        waiter.resolve("not_connected");
      }
    };
  }, []);

  return {
    isConnected,
    isAgentReady,
    connectSidecar,
    disconnectSidecar,
    currentOutfit,
    isOutfitLoading,
    outfitLoadingTimedOut,
    dismissOutfit,
    outfitGroups,
    activeOutfitIndex,
    setActiveOutfitIndex,
    isMultiOutfit: (outfitGroups?.length ?? 0) > 1,
    shopProducts,
    shopProductsResolved,
    shopProductsLabel,
    shopPending,
    shopDoneBeat,
    thinkingAck,
    dismissShopProducts,
    referenceCards,
    dismissReferenceCards,
    lookBoard,
    dismissLookBoard,
    sendMicMuted,
    sendAddToCloset,
    sendCameraFeedback,
    settlePhotoContext,
    sendInvocationFrame,
  };
}
