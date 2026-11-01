import { expect, test } from "@playwright/test";
import { fileURLToPath } from "node:url";

/**
 * Number plates on real footage with the real models: dual_carriageway.mp4 is a distant pole camera,
 * so plates are too small to read. Every counted vehicle must still come back with a picture so the
 * plate can be typed in by hand, and a typed-in plate must stick.
 */
const VIDEO = fileURLToPath(new URL("../../backend/tests/data/videos/dual_carriageway.mp4", import.meta.url));
test.setTimeout(600_000);

test("vehicles whose plate was missed are shown with a picture and can be typed in", async ({ page }) => {
  await page.goto("/");
  await page.setInputFiles("input[type=file]", VIDEO);
  await page.waitForURL(/\/videos\//);
  await expect(page.locator("canvas").first()).toBeVisible();

  const anpr = page.getByRole("checkbox", { name: "Read number plates" });
  await expect(anpr).not.toBeChecked(); // off unless asked for
  await anpr.check();
  await page.getByLabel("Vehicles coming towards the camera are").selectOption("out");
  await page.getByRole("button", { name: "Run analysis" }).click();
  await page.waitForURL(/\/analyses\//);
  await expect(page.getByText("Completed")).toBeVisible({ timeout: 540_000 });

  await page.getByRole("tab", { name: /Number plates/ }).click();
  const cards = page.getByTestId("plate-card");
  await expect(cards.first()).toBeVisible();
  const before = await cards.count();
  const first = cards.first();
  await expect(first.getByRole("img", { name: /Vehicle #/ })).toBeVisible();
  // the picture really loads
  await expect.poll(() => first.getByRole("img", { name: /Vehicle #/ }).evaluate((i: HTMLImageElement) => i.naturalWidth))
    .toBeGreaterThan(0);

  await first.getByRole("textbox").fill("ab12 cde");
  await first.getByRole("button", { name: "Save" }).click();
  await expect(first).toContainText("Typed in");
  await expect(first).toContainText("AB12 CDE");

  // Saved on the server: the "Typed in" list holds it, the "To check" list lost it.
  await page.getByRole("button", { name: "Typed in" }).click();
  await expect(cards).toHaveCount(1);
  await page.getByRole("button", { name: "To check" }).click();
  await expect(cards).toHaveCount(before - 1);
});
