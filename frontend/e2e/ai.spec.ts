import { expect, test, type Locator, type Page } from "@playwright/test";
import { apiClient, signIn } from "@amy-workspaice/suite/testing";

const fakeAi = process.env.AMY_FAKE_AI_URL ?? "";
const call = apiClient(process.env.AMY_URL ?? "http://127.0.0.1:8500");

type Asked = { path: string; body: { messages?: { content: string }[] } };

async function asked(path: string): Promise<Asked[]> {
  const r = await fetch(`${fakeAi}/fake/requests`);
  return ((await r.json()) as Asked[]).filter((x) => x.path === path);
}

async function open(page: Page, title: string) {
  const list = (await call("GET", "/api/documents?space=WEB")) as { id: string; title: string }[];
  const doc = list.find((d) => d.title === title);
  if (!doc) throw new Error(`the seed's ${title} is missing`);
  await signIn(page);
  await page.goto(`/d/${doc.id}`);
  const paragraph = page.locator(".doc-paper .ProseMirror p").filter({ hasText: "ten customers" });
  await selectAll(page, paragraph);
  return paragraph;
}

async function selectAll(page: Page, paragraph: Locator) {
  await paragraph.click();
  await page.keyboard.press("End");
  await page.keyboard.press("Shift+Home");
  await expect(page.getByRole("button", { name: "Comment on the selection" })).toBeEnabled();
}

async function writingHelp(page: Page, action: string) {
  await page.locator("summary.ai-button").click();
  await page.locator(".ai-menu .menu-items").getByRole("button", { name: action }).click();
  return page.getByRole("dialog", { name: "Writing help" });
}

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name !== "desktop", "once is enough");
  test.skip(!fakeAi, "needs the fake AI (e2e.yml fake-ai: true)");
});

test("Summarize streams Amy's text and replaces the selection", async ({ page }) => {
  const paragraph = await open(page, "Launch plan");
  const panel = await writingHelp(page, "Summarize");
  await expect(panel.locator(".ai-text")).toHaveText(/ten-customer beta/, { timeout: 15_000 });
  await panel.getByRole("button", { name: "Replace selection" }).click();
  await expect(page.locator(".doc-paper .ProseMirror")).toContainText("The site launches in March after a ten-customer beta.");
  await expect(paragraph).toHaveCount(0);
  const prompts = await asked("/v1/chat/completions");
  expect(prompts.some((p) => (p.body.messages ?? []).some((m) => m.content.includes("ten customers who signed up")))).toBe(true);
});

test("While suggesting, Amy's rewrite becomes a suggestion to accept or reject", async ({ page }) => {
  const paragraph = await open(page, "Press release");
  await page.getByRole("button", { name: "Suggest changes instead of editing" }).click();
  await selectAll(page, paragraph);
  const panel = await writingHelp(page, "Improve writing");
  await expect(panel.locator(".ai-text")).toHaveText(/redesigned site opens/, { timeout: 15_000 });
  await panel.getByRole("button", { name: "Replace selection" }).click();
  await expect(page.locator(".doc-paper .ProseMirror")).toContainText("Our redesigned site opens in March");
  await expect(page.getByTitle("Suggestions")).toContainText(/\d/);
});
