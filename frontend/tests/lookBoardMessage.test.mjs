import assert from "node:assert/strict";
import test from "node:test";

import { parseLookBoardMessage } from "../src/hooks/lookBoardMessage.ts";

const message = {
  type: "look_board",
  version: 1,
  board_id: "turn-1",
  title: "Dinner",
  slots: [
    { slot: "top", item_name: "White oxford", image_url: "1", source: "reference" },
    { slot: "bottom", item_name: "Charcoal trousers", image_url: "2", source: "reference" },
    { slot: "feet", item_name: "Black loafers", image_url: "3", source: "reference" },
  ],
};

test("accepts one complete V1 board and normalizes optional image fields", () => {
  const board = parseLookBoardMessage(message, null);
  assert.equal(board?.board_id, "turn-1");
  assert.equal(board?.slots[0].display_image_url, "");
});

test("rejects replays, unsupported versions, and sparse boards", () => {
  assert.equal(parseLookBoardMessage(message, "turn-1"), null);
  assert.equal(parseLookBoardMessage({ ...message, version: 2 }, null), null);
  assert.equal(parseLookBoardMessage({ ...message, slots: message.slots.slice(0, 2) }, null), null);
});

test("caps the board at five safe slots", () => {
  const board = parseLookBoardMessage(
    {
      ...message,
      slots: [
        ...message.slots,
        { slot: "outerwear", item_name: "Coat", image_url: "4", source: "reference" },
        { slot: "accessory", item_name: "Watch", image_url: "5", source: "reference" },
        { slot: "unsafe", item_name: "Leak", price: "$10", source: "reference" },
      ],
    },
    null,
  );
  assert.equal(board?.slots.length, 5);
  assert.equal("price" in board.slots[0], false);
});
