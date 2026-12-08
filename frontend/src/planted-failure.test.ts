// A deliberately failing test: proves that a failing required check blocks merging (P0-10, #11).
// Its pull request is closed without merging.
import { expect, test } from "vitest";

test("planted failure", () => {
  expect(1 + 1).toBe(3);
});
