import { expect, test } from "@playwright/test";
import { options } from "./fixtures";

test("scan defaults to locked inputs and retries one submission key before showing Results", async ({ page }) => {
  const bodies: { submissionKey: string }[] = [];
  const lock = {
    version: 1, source: { ref: "lock", hash: "a".repeat(64) },
    bounds: { widthUm: { min: .42, max: 4.62 }, lengthUm: { min: .42, max: 2.1 } },
    defaultAxes: { widthsUm: Array.from({ length: 11 }, (_, i) => Number(((i + 1) * .42).toFixed(2))), lengthsUm: [.42, .84, 1.26, 1.68, 2.1] },
    normalizedClockPeriodNs: 20,
    variables: [{ name: "W_nmos", parameterSource: "geometry" }, { name: "L_nmos", parameterSource: "geometry" }],
  };
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    const json = (data: unknown) => route.fulfill({ json: { schemaVersion: "eda.api.v1", data } });
    if (path === "/api/auth/me") return json({ user: null, csrfToken: "csrf" });
    if (path === "/api/dtco/scan/options") return json({ available: true, reason: null, lock, lockDigest: "digest" });
    if (path === "/api/dtco/scans") {
      bodies.push(route.request().postDataJSON());
      if (bodies.length === 1) return route.fulfill({ status: 503, json: { error: { code: "FAIL", message: "Try again" } } });
      return json({ id: "scan-1" });
    }
    if (path === "/api/dtco/options") return json(options);
    return json([]);
  });
  await page.goto("/dtco");
  await expect(page.getByLabel("DTCO workflow")).toHaveValue("scan");
  await expect(page.getByLabel("Widths (µm)")).toBeVisible();
  await page.getByRole("button", { name: "Submit scan" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Try again" })).toBeVisible();
  await page.getByRole("button", { name: "Submit scan" }).click();
  await expect(page.getByRole("tabpanel", { name: "Results" })).toContainText("scan-1");
  expect(bodies).toHaveLength(2);
  expect(bodies[0].submissionKey).toBe(bodies[1].submissionKey);
});
