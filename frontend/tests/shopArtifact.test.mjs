/**
 * A resolved retailer link must not become a second card strip.
 *
 * EURA_SHOP_DEFER_LINKS puts the cards on screen ~2.3s sooner by resolving `product_url` after
 * delivery. The artifact signature used to be built from those URLs, so the resolution update read
 * as a different strip and the user got the same five shirts twice. A separate `shop_products_update`
 * message type did NOT prevent this on its own — both handlers wrote the same state, and the
 * signature is computed from the state.
 *
 * Run:  cd frontend && node --test tests/shopArtifact.test.mjs
 */

import test from "node:test";
import assert from "node:assert/strict";

import {
  appendSessionArtifact,
  patchShopArtifactProducts,
  shopArtifactSignature,
} from "../src/components/live/sessionArtifacts.ts";

const UNRESOLVED = [
  { brand: "H&M", title: "Oxford Shirt", product_url: "https://google.com/aclk?adurl=x" },
  { brand: "H&M", title: "Linen Shirt", product_url: "https://google.com/aclk?adurl=y" },
];
const RESOLVED = [
  { brand: "H&M", title: "Oxford Shirt", product_url: "https://hm.com/oxford" },
  { brand: "H&M", title: "Linen Shirt", product_url: "https://hm.com/linen" },
];

test("resolving the links does not change which strip this is", () => {
  assert.equal(shopArtifactSignature(UNRESOLVED), shopArtifactSignature(RESOLVED));
});

test("genuinely different products are a different strip", () => {
  assert.notEqual(
    shopArtifactSignature(UNRESOLVED),
    shopArtifactSignature([{ brand: "Uniqlo", title: "Oxford Shirt" }]),
  );
});

test("THE DUPLICATE: the update patches in place instead of appending", () => {
  const strip = {
    id: "shop-1",
    signature: shopArtifactSignature(UNRESOLVED),
    kind: "shop",
    title: "H&M shirts",
    products: UNRESOLVED,
    createdAt: 1,
  };
  const shelf = appendSessionArtifact([], strip);
  const after = patchShopArtifactProducts(shelf, shopArtifactSignature(RESOLVED), RESOLVED);

  assert.equal(after.length, 1, "one strip, not two");
  assert.equal(after[0].id, "shop-1", "same artifact — id, position and active state survive");
  assert.equal(after[0].products[0].product_url, "https://hm.com/oxford", "links actually updated");
});

test("an update for a strip that is gone changes nothing, by reference", () => {
  // Same array back means no re-render of the shelf.
  const shelf = [
    { id: "shop-1", signature: "shop:other", kind: "shop", title: "x", products: [], createdAt: 1 },
  ];
  assert.equal(patchShopArtifactProducts(shelf, shopArtifactSignature(RESOLVED), RESOLVED), shelf);
});

test("a non-shop artifact with a colliding signature is never patched", () => {
  const shelf = [
    {
      id: "ref-1",
      signature: shopArtifactSignature(RESOLVED),
      kind: "reference",
      title: "x",
      cards: [],
      createdAt: 1,
      turnId: 1,
    },
  ];
  assert.equal(patchShopArtifactProducts(shelf, shopArtifactSignature(RESOLVED), RESOLVED), shelf);
});
