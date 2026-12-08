import { defineConfig } from "@playwright/test";

// The page checks (docs/stack-decisions.md, section 10) drive Chrome against a running bundle:
// by default the one `docker compose up` serves at https://localhost (AGENTS.md, Commands).
export default defineConfig({
  testDir: "e2e",
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: 1,
  reporter: "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "https://localhost",
    // Caddy's local authority signs the bundle's certificate. The smoke test checks that chain;
    // these checks only need the pages.
    ignoreHTTPSErrors: true,
    // The Chrome installed on the machine: GitHub's runners carry one, so CI downloads no browser.
    channel: "chrome",
    trace: "retain-on-failure",
  },
});
