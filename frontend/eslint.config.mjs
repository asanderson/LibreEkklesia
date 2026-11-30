import js from "@eslint/js";
import { defineConfig } from "eslint/config";
import pluginVue from "eslint-plugin-vue";
import tseslint from "typescript-eslint";

export default defineConfig(
  // Build output, and the client types that openapi-typescript writes.
  { ignores: ["dist/", "src/api/schema.ts"] },
  js.configs.recommended,
  tseslint.configs.recommended,
  pluginVue.configs["flat/recommended"],
  {
    files: ["**/*.vue"],
    languageOptions: { parserOptions: { parser: tseslint.parser } },
  },
  {
    // Build and test configuration runs in Node.
    files: ["*.config.mjs"],
    languageOptions: { globals: { process: "readonly" } },
  },
);
