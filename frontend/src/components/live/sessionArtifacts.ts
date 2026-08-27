import type { OutfitGroup, OutfitItem } from "../../hooks/useEuraSidecar";
import type { ReferenceCard, ShopProduct } from "../../services/api/types";

export type SessionArtifact =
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

export function artifactImageUri(image: string): string {
  if (/^(data:|https?:\/\/|file:)/i.test(image)) return image;
  return `data:image/png;base64,${image}`;
}
