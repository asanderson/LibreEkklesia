import axeCore from "axe-core";
import { expect, type Page } from "@playwright/test";

/** Where every crawl starts: the public site's root and the browser app. */
export const ENTRY_POINTS = ["/", "/app/"];

/** Pages that no link leads to. The app's not-found view is reached by a deep link. */
export const UNLINKED_PAGES = ["/app/this/page/does/not/exist"];

/**
 * WCAG 2.0, 2.1 and 2.2 at levels A and AA, plus axe's best practices. With its defaults, axe
 * skips the WCAG 2.2 rules, target-size among them.
 */
export const AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];

/** A desktop window, and the narrowest phone that WCAG's reflow rule asks pages to fit. */
export const WIDTHS = [1280, 320];

/** The site under test: playwright.config.ts always sets it. */
export function base(baseURL: string | undefined): string {
  if (!baseURL) throw new Error("Set E2E_BASE_URL, or baseURL in playwright.config.ts.");
  return baseURL;
}

export interface Crawl {
  /** Every HTML page the crawl reached, as paths. */
  pages: string[];
  /** Other same-origin files those pages link to, such as plain-text notices. */
  files: string[];
  /** Entry points with no page yet: they answer 404, as the public site's root does until D1-09. */
  entryPointsWithoutPages: string[];
  /** Addresses that answer with an error, apart from those entry points, and where each was. */
  errors: string[];
}

/**
 * Finds every page: starts at the entry points, follows each same-origin link and redirect the
 * pages show once their scripts have run, and stops after `limit` addresses. A HEAD request
 * classifies each address first, so large files such as recordings are never downloaded.
 */
export async function crawl(page: Page, baseURL: string, limit = 200): Promise<Crawl> {
  const origin = new URL(baseURL).origin;
  const queue = [...ENTRY_POINTS, ...UNLINKED_PAGES].map((path) => ({ path, from: "" }));
  const seen = new Set(queue.map((item) => item.path));
  const found: Crawl = { pages: [], files: [], entryPointsWithoutPages: [], errors: [] };
  const follow = (link: string, from: string): void => {
    const url = new URL(link, origin);
    const path = url.pathname + url.search;
    if (url.origin !== origin || seen.has(path)) return;
    if (seen.size >= limit) {
      throw new Error(`The crawl passed ${limit} addresses; raise the limit.`);
    }
    seen.add(path);
    queue.push({ path, from });
  };
  for (let item = queue.shift(); item; item = queue.shift()) {
    const response = await page.request.head(item.path, { maxRedirects: 0 });
    const status = response.status();
    const location = response.headers()["location"];
    if (status >= 300 && status < 400 && location) {
      follow(location, item.path);
      continue;
    }
    if (status >= 400) {
      if (!item.from && status === 404) found.entryPointsWithoutPages.push(item.path);
      else found.errors.push(`${item.path} (${status})${item.from ? ` on ${item.from}` : ""}`);
      continue;
    }
    if (!(response.headers()["content-type"] ?? "").startsWith("text/html")) {
      found.files.push(item.path);
      continue;
    }
    found.pages.push(item.path);
    await page.goto(item.path);
    await settle(page);
    const links = await page
      .locator("a[href]")
      .evaluateAll((anchors) => anchors.map((anchor) => (anchor as HTMLAnchorElement).href));
    for (const link of links) follow(link, item.path);
  }
  return found;
}

/** Lets a step finish that the page started on the last event: two frames, so after any render. */
export async function afterNextRender(page: Page): Promise<void> {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
      }),
  );
}

/** Waits until a page has loaded and its scripts have finished fetching. */
export async function settle(page: Page): Promise<void> {
  await page.waitForLoadState("networkidle");
}

/**
 * Runs axe on the page. axe compiles its message templates with `new Function`, which the site's
 * content security policy blocks, so call this only in a context that bypasses the policy.
 */
export async function runAxe(page: Page): Promise<axeCore.AxeResults> {
  await page.addScriptTag({ content: axeCore.source });
  return page.evaluate(
    (tags) =>
      (window as unknown as { axe: typeof axeCore }).axe.run(document, {
        runOnly: { type: "tag", values: tags },
      }),
    AXE_TAGS,
  );
}

/** One line per rule that failed, naming the elements it failed on. */
export function describeViolations(results: axeCore.AxeResults): string[] {
  return results.violations.map(
    (violation) =>
      `${violation.id} (${violation.impact ?? "no impact given"}): ` +
      violation.nodes.map((node) => node.target.join(" ")).join(", "),
  );
}

/** Every rule axe looked at: passed, failed, not applicable or left for a person to check. */
export function rulesRun(results: axeCore.AxeResults): Set<string> {
  return new Set(
    [results.passes, results.violations, results.inapplicable, results.incomplete]
      .flat()
      .map((rule) => rule.id),
  );
}

/** Records what a page does wrong while it loads and runs. */
export interface Watch {
  /** Requests that left the site's origin. */
  outsideRequests: string[];
  /** Console errors and warnings, uncaught errors and failed requests. */
  problems: string[];
  /** Clears the records before the next page. */
  reset(): void;
  /** Content security policy violations reported so far on the current page. */
  policyViolations(): Promise<string[]>;
}

export async function watch(page: Page, baseURL: string): Promise<Watch> {
  const origin = new URL(baseURL).origin;
  const record: Watch = {
    outsideRequests: [],
    problems: [],
    reset() {
      record.outsideRequests.length = 0;
      record.problems.length = 0;
    },
    policyViolations: () =>
      page.evaluate(
        () => (window as unknown as { policyViolations?: string[] }).policyViolations ?? [],
      ),
  };
  await page.addInitScript(() => {
    const store = window as unknown as { policyViolations: string[] };
    store.policyViolations = [];
    document.addEventListener("securitypolicyviolation", (event) => {
      store.policyViolations.push(`${event.effectiveDirective} ${event.blockedURI}`);
    });
  });
  page.on("request", (request) => {
    if (!request.url().startsWith(`${origin}/`)) record.outsideRequests.push(request.url());
  });
  page.on("console", (message) => {
    if (message.type() === "error" || message.type() === "warning") {
      record.problems.push(`${message.type()}: ${message.text()} [${message.location().url}]`);
    }
  });
  page.on("pageerror", (error) => record.problems.push(`uncaught: ${error.message}`));
  page.on("requestfailed", (request) => record.problems.push(`failed request: ${request.url()}`));
  return record;
}

/**
 * The first Tab stop is a link that shows when focused and moves focus to the main content, so
 * keyboard users can skip the header (WCAG 2.4.1).
 */
export async function expectSkipLink(page: Page, label: string): Promise<void> {
  await page.keyboard.press("Tab");
  const first = await page.evaluate(() => {
    const element = document.activeElement;
    if (!(element instanceof HTMLAnchorElement)) return null;
    const box = element.getBoundingClientRect();
    return { target: element.hash, shown: box.width > 0 && box.height > 0 && box.top >= 0 };
  });
  expect
    .soft(first?.target, `${label}: the first Tab stop links to the main content`)
    .toBe("#main");
  expect.soft(first?.shown, `${label}: the skip link shows when it has focus`).toBe(true);
  await page.keyboard.press("Enter");
  await page
    .waitForFunction(() => document.activeElement?.id === "main", undefined, { timeout: 5000 })
    .catch(() => undefined);
  expect
    .soft(
      await page.evaluate(() => document.activeElement?.id ?? null),
      `${label}: the skip link moves focus to the main content`,
    )
    .toBe("main");
}
