import { defineConfig, devices } from "@playwright/test";
import { suiteProjects } from "@amy-workspaice/suite/testing";

export default defineConfig({
  testDir: "e2e",
  reporter: [["list"]],
  use: {
    baseURL: process.env.AMY_URL ?? "http://127.0.0.1:8500",
    channel: process.env.PW_CHANNEL || undefined,
  },
  projects: suiteProjects(devices),
});
