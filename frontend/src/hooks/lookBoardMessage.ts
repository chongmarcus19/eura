import type { LookBoard, LookBoardSlot } from "../services/api/types";

const ALLOWED_SLOTS = new Set(["outerwear", "top", "bottom", "full", "feet", "accessory"]);

/** Validate an untrusted sidecar frame and suppress a reconnect replay. */
export function parseLookBoardMessage(
  message: unknown,
  lastBoardId: string | null,
): LookBoard | null {
  if (!message || typeof message !== "object") return null;
  const msg = message as Record<string, unknown>;
  if (
    msg.version !== 1 ||
    typeof msg.board_id !== "string" ||
    msg.board_id === lastBoardId ||
    !Array.isArray(msg.slots)
  ) {
    return null;
  }
  const slots: LookBoardSlot[] = msg.slots
    .filter((raw): raw is Record<string, unknown> => Boolean(raw) && typeof raw === "object")
    .filter(
      (slot) =>
        ALLOWED_SLOTS.has(String(slot.slot || "")) &&
        typeof slot.item_name === "string" &&
        (slot.source === "reference" || slot.source === "owned"),
    )
    .slice(0, 5)
    .map((slot) => ({
      slot: slot.slot as LookBoardSlot["slot"],
      item_name: slot.item_name as string,
      image_url: typeof slot.image_url === "string" ? slot.image_url : "",
      display_image_url: typeof slot.display_image_url === "string" ? slot.display_image_url : "",
      source: slot.source as LookBoardSlot["source"],
    }));
  if (slots.length < 3) return null;
  return {
    version: 1,
    board_id: msg.board_id,
    title: typeof msg.title === "string" && msg.title.trim() ? msg.title.trim() : "Your look",
    slots,
  };
}
