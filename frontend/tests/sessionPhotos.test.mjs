import test from "node:test";
import assert from "node:assert/strict";

import { MAX_SESSION_PHOTOS, shareSessionPhoto } from "../src/components/live/sessionPhotos.ts";

const photo = (id, sharedAt = 0) => ({
  id,
  uri: `file:///${id}.jpg`,
  base64: id,
  source: "library",
  sharedAt,
});

test("the latest shared photo is the current (last) photo", () => {
  const photos = shareSessionPhoto([photo("a", 1)], photo("b"), 2);
  assert.deepEqual(
    photos.map((entry) => entry.id),
    ["a", "b"],
  );
  assert.equal(photos.at(-1).sharedAt, 2);
});

test("asking about an earlier photo again moves it to current without duplicating it", () => {
  const photos = shareSessionPhoto([photo("a", 1), photo("b", 2)], photo("a", 1), 3);
  assert.deepEqual(
    photos.map((entry) => entry.id),
    ["b", "a"],
  );
  assert.equal(photos.at(-1).sharedAt, 3);
});

test("session photo history has a bounded in-memory footprint", () => {
  let photos = [];
  for (let index = 0; index < MAX_SESSION_PHOTOS + 3; index += 1) {
    photos = shareSessionPhoto(photos, photo(String(index)), index);
  }
  assert.equal(photos.length, MAX_SESSION_PHOTOS);
  assert.equal(photos[0].id, "3");
  assert.equal(photos.at(-1).id, String(MAX_SESSION_PHOTOS + 2));
});
