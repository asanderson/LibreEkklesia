import { expect, test } from "@playwright/test";

import {
  base,
  crawl,
  describeViolations,
  expectSkipLink,
  rulesRun,
  runAxe,
  settle,
  watch,
  WIDTHS,
} from "./support";

// The WCAG 2.2 AA gate on every page (docs/stack-decisions.md, section 10). A crawl finds the
// pages, so a new page is checked as soon as a link leads to it.

/** Time for the crawl, then for each page it found. */
const CRAWL_MS = 60_000;
const PER_PAGE_MS = 30_000;

test.describe("every page passes axe", () => {
  // axe needs the content security policy out of the way (see runAxe). The test below checks the
  // same pages under the real policy.
  test.use({ bypassCSP: true });

  test("at desktop and phone widths", async ({ page, baseURL }) => {
    test.setTimeout(CRAWL_MS);
    const { pages, entryPointsWithoutPages, errors } = await crawl(page, base(baseURL));
    test.setTimeout(CRAWL_MS + pages.length * PER_PAGE_MS);
    expect(pages, "the crawl reaches the browser app").toContain("/app/");
    expect.soft(errors, "addresses that answer with an error").toEqual([]);
    if (entryPointsWithoutPages.length > 0) {
      console.log(`No page yet at ${entryPointsWithoutPages.join(", ")} (404).`);
    }
    for (const path of pages) {
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 800 });
        await page.goto(path);
        await settle(page);
        const results = await runAxe(page);
        const label = `${path} at ${width} px`;
        expect
          .soft(rulesRun(results).has("target-size"), `${label}: WCAG 2.2 rules ran`)
          .toBe(true);
        expect.soft(describeViolations(results), `${label}: axe violations`).toEqual([]);
        if (results.incomplete.length > 0) {
          console.log(
            `${label}: axe asks a person to review ` +
              results.incomplete.map((rule) => rule.id).join(", "),
          );
        }
      }
    }
  });
});

test("every page works under the content security policy and stays on its origin", async ({
  page,
  baseURL,
}) => {
  test.setTimeout(CRAWL_MS);
  const { pages, errors } = await crawl(page, base(baseURL));
  test.setTimeout(CRAWL_MS + pages.length * PER_PAGE_MS);
  expect(pages, "the crawl reaches the browser app").toContain("/app/");
  expect.soft(errors, "addresses that answer with an error").toEqual([]);
  const record = await watch(page, base(baseURL));
  for (const path of pages) {
    record.reset();
    await page.setViewportSize({ width: 1280, height: 800 });
    const response = await page.goto(path);
    await settle(page);
    expect
      .soft(response?.headers()["content-security-policy"], `${path}: sends a policy`)
      .toBeTruthy();
    await expectSkipLink(page, path);
    await page.setViewportSize({ width: 320, height: 740 });
    const { scrollWidth, clientWidth } = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect
      .soft(scrollWidth, `${path}: no sideways scrolling at 320 px`)
      .toBeLessThanOrEqual(clientWidth);
    expect.soft(await record.policyViolations(), `${path}: policy violations`).toEqual([]);
    expect.soft(record.problems, `${path}: console errors and failed requests`).toEqual([]);
    expect.soft(record.outsideRequests, `${path}: requests to other origins`).toEqual([]);
  }
});
