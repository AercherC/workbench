import { expect, test } from "@playwright/test";

test("About version row starts at the same position while loading with wider system fonts", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.addInitScript(() => localStorage.setItem("nanobot.locale", "en"));
  const positions: number[] = [];
  for (const state of ["loaded", "loading"]) {
    await page.goto(`/browser/fixture.html?case=skeleton-additions&surface=settings&state=${state}&section=about`);
    await page.addStyleTag({ content: "body { font-family: monospace; }" });
    const row = page.locator("[data-settings-section] .settings-row");
    await expect(row).toBeVisible();
    if (state === "loaded") await expect(row.getByText("Version", { exact: true })).toBeVisible();
    positions.push((await row.boundingBox())!.y);
    expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)).toBe(false);
  }
  expect(Math.abs(positions[0] - positions[1])).toBeLessThan(0.5);
});

for (const state of ["loaded", "loading"]) {
  test(`About ${state} reserves the brand mark before its image loads`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    let release!: () => void;
    const pendingImage = new Promise<void>(resolve => { release = resolve; });
    await page.route("**/brand/nanobot_mark.svg", async route => {
      await pendingImage;
      await route.continue();
    });
    try {
      await page.goto(`/browser/fixture.html?case=skeleton-additions&surface=settings&state=${state}&section=about`, { waitUntil: "domcontentloaded" });
      const row = page.locator("[data-settings-section] .settings-row");
      await expect(row).toBeVisible();
      // 加载骨架对辅助技术隐藏，仍须显示与加载完成后相同的品牌。
      const heading = page.locator("[data-settings-section] h1");
      await expect(heading).toBeVisible();
      await expect(heading).toHaveText("Workbench");
      const before = await row.boundingBox();
      release();
      const mark = page.locator('[data-settings-section] img[src="/brand/nanobot_mark.svg"]');
      await expect(mark).toHaveJSProperty("complete", true);
      expect(await mark.evaluate(image => (image as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
      const after = await row.boundingBox();
      expect(Math.abs(after!.y - before!.y)).toBeLessThan(0.5);
    } finally {
      release();
    }
  });
}
