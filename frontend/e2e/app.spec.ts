import { expect, test } from "@playwright/test";

import { sourceUrl } from "../src/source-url";
import { afterNextRender, describeViolations, runAxe, WIDTHS } from "./support";

// The browser app's own behaviour: views no link reaches, states a crawl can't see, and focus
// and scrolling on navigation.

const NOT_FOUND = "/app/this/page/does/not/exist";

test("a deep link to an unknown path shows the not-found view", async ({ page }) => {
  await page.goto(NOT_FOUND);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Page not found");
  await expect(page).toHaveTitle("Page not found · LibreEkklesia");
});

test("in-app navigation starts the new page at the top, with focus on its main content", async ({
  page,
}) => {
  await page.goto(NOT_FOUND);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Page not found");
  expect(
    await page.evaluate(() => document.activeElement?.id ?? null),
    "the first load leaves focus alone",
  ).not.toBe("main");
  // A tall page scrolled well down, as real pages will be. The link gets focus without
  // scrolling, so only the navigation can bring the window back to the top.
  await page.evaluate(() => {
    const main = document.getElementById("main");
    if (main) main.style.minHeight = "5000px";
    window.scrollTo(0, 2500);
    document.querySelector<HTMLElement>("main a")?.focus({ preventScroll: true });
  });
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/app\/$/);
  await expect(page.getByRole("status")).toHaveText("The server is reachable.");
  await expect
    .poll(() =>
      page.evaluate(() => ({ top: window.scrollY, focus: document.activeElement?.id ?? null })),
    )
    .toEqual({ top: 0, focus: "main" });
  await expect(page).toHaveTitle("Home · LibreEkklesia");
});

test("activating the link to the current page leaves focus on that link", async ({ page }) => {
  await page.goto("/app/");
  await expect(page.getByRole("status")).toHaveText("The server is reachable.");
  const home = page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Home" });
  await home.focus();
  await page.keyboard.press("Enter");
  // The router would move focus in the update right after the navigation.
  await afterNextRender(page);
  await expect(home).toBeFocused();
});

test.describe("the home view when the server can't be reached", () => {
  test.use({ bypassCSP: true });

  test("says so, and passes axe", async ({ page }) => {
    await page.route("**/api/health", (route) => route.fulfill({ status: 503, body: "" }));
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/app/");
      await expect(page.getByRole("status")).toHaveText("The server can't be reached right now.");
      expect.soft(describeViolations(await runAxe(page)), `axe at ${width} px`).toEqual([]);
    }
  });
});

test("the footer links to the source code, the license and the bundled notices", async ({
  page,
  request,
}) => {
  await page.goto("/app/");
  const footer = page.getByRole("contentinfo");
  // E2E_SOURCE_URL: what the bundle was built with as LIBREEKKLESIA_SOURCE_URL, if anything.
  await expect(footer.getByRole("link", { name: "Source code" })).toHaveAttribute(
    "href",
    sourceUrl(process.env.E2E_SOURCE_URL),
  );
  await expect(footer.getByRole("link", { name: "License: AGPL-3.0" })).toHaveAttribute(
    "href",
    "https://www.gnu.org/licenses/agpl-3.0.html",
  );
  await expect(footer.getByRole("link", { name: "Third-party licenses" })).toHaveAttribute(
    "href",
    "/app/licenses.md",
  );
  const notices = await request.get("/app/licenses.md");
  expect(notices.status()).toBe(200);
  expect(notices.headers()["content-type"]).toMatch(/^text\/plain/);
  expect(await notices.text()).toMatch(/^# Licenses\n[\s\S]*\n## vue-router - /);
});
