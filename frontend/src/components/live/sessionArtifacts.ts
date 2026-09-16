import type { OutfitGroup, OutfitItem } from "../../hooks/useEuraSidecar";
import type { LookBoard, ReferenceCard, ShopProduct } from "../../services/api/types";

export type SessionArtifact =
  | {
      id: string;
      signature: string;
      kind: "look_board";
      title: string;
      board: LookBoard;
      createdAt: number;
    }
  | {
      id: string;
      signature: string;
      kind: "outfit";
      title: string;
      items: OutfitItem[];
      groups: OutfitGroup[] | null;
      createdAt: number;
    }
  | {
      id: string;
      signature: string;
      kind: "shop";
      title: string;
      products: ShopProduct[];
      createdAt: number;
    }
  | {
      id: string;
      signature: string;
      kind: "reference";
      title: string;
      cards: ReferenceCard[];
      createdAt: number;
    }
  | {
      id: string;
      signature: string;
      kind: "visualization";
      title: string;
      image: string;
      createdAt: number;
    };

const MAX_SESSION_ARTIFACTS = 24;

/**
 * Add one artifact to the session shelf.
 *
 * Sidecar events can be replayed during reconnects. The signature keeps a replay
 * from creating a second copy while still allowing the same type of artifact on
 * a later turn to become the new active item.
 */
export function appendSessionArtifact(
  artifacts: SessionArtifact[],
  artifact: SessionArtifact,
): SessionArtifact[] {
  if (artifacts.at(-1)?.signature === artifact.signature) return artifacts;
  return [...artifacts, artifact].slice(-MAX_SESSION_ARTIFACTS);
}

/**
 * The identity of a shop strip: WHICH products, not where they link.
 *
 * Deferred link resolution (EURA_SHOP_DEFER_LINKS) rewrites every `product_url` a second or two
 * after the cards land — the Google interstitial becomes the retailer. Keying identity on the URL
 * meant that update read as a different strip and the user got a duplicate card row for the same
 * five shirts. Brand + title do not move when a link resolves, and they are what makes two strips
 * genuinely different.
 */
export function shopArtifactSignature(products: ShopProduct[]): string {
  return `shop:${products.map((product) => `${product.brand}:${product.title}`).join("|")}`;
}

/**
 * Patch one artifact's products in place, keeping its id, position and active state.
 *
 * `recordArtifact` returns early on a matching signature, so the resolved URLs could never reach
 * the card through the append path — a stable signature alone would have left the strip pointing
 * at Google forever. This is the other half: same strip, better links.
 *
 * Returns the SAME array reference when nothing matches, so an update for a strip that has already
 * scrolled off does not re-render the shelf.
 */
export function patchShopArtifactProducts(
  artifacts: SessionArtifact[],
  signature: string,
  products: ShopProduct[],
): SessionArtifact[] {
  let changed = false;
  const next = artifacts.map((artifact) => {
    if (artifact.kind !== "shop" || artifact.signature !== signature) return artifact;
    changed = true;
    return { ...artifact, products: [...products] };
  });
  return changed ? next : artifacts;
}

export function artifactImageUri(image: string): string {
  if (/^(data:|https?:\/\/|file:)/i.test(image)) return image;
  return `data:image/png;base64,${image}`;
}
