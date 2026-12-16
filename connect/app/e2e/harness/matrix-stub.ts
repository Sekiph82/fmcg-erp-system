// Stands in for src/matrix.ts in the browser-check harness: same exports the screens use, no Matrix. The portal cookie authenticates.
export const BASE_URL = "";
export const getClient = () => ({ getAccessToken: () => "harness-session" }) as unknown as { getAccessToken: () => string };
