import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

test("opens a new conversation from the home URL", async ({ page }) => {
  mockLangGraphAPI(page);

  await page.goto("/");

  await expect(page).toHaveURL("/workspace/chats/new");
  await expect(page.getByPlaceholder(/how can i assist you/i)).toBeVisible();
});
