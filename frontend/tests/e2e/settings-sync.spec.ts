import { expect, test, type Page } from "@playwright/test";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

test("workspace text size updates the chat and settings and survives a reload", async ({
  page,
}) => {
  const answer = "This message uses the workspace text size.";
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Typography settings",
        messages: [
          { type: "human", id: "question", content: "Show a sample." },
          { type: "ai", id: "answer", content: answer },
        ],
      },
    ],
  });
  await page.route(
    /\/api\/(?:assets\/status|video-creator\/status|extensions\/happain\.thesis\/status)$/,
    (route) => route.fulfill({ json: { available: false } }),
  );
  await page.route("**/coordination-tasks?*", (route) =>
    route.fulfill({ json: { tasks: [], total: 0 } }),
  );
  await page.goto(
    "/workspace/chats/" + MOCK_THREAD_ID + "?settings=appearance",
  );
  const dialog = page.getByRole("dialog", { name: "Settings", exact: true });
  const heading = dialog.getByText("Text size", { exact: true });
  const sizeOptions = dialog.getByRole("group", { name: "Text size" });
  const sidebar = page.locator("[data-sidebar='sidebar']");
  const settingsButton = sidebar.getByRole("button", {
    name: "Settings",
    exact: true,
    includeHidden: true,
  });
  const composer = page.locator("textarea");
  const reply = page.getByText(answer, { exact: true });
  const body = page.locator("body");

  await expect(sizeOptions.getByRole("radio", { name: "Small" })).toBeChecked();
  await expect(body).toHaveCSS("font-size", "14px");
  const measureText = () =>
    Promise.all(
      [heading, settingsButton, composer, reply].map((text) =>
        text.evaluate((element) =>
          parseFloat(getComputedStyle(element).fontSize),
        ),
      ),
    );
  const small = await measureText();
  const buttonHeight = await settingsButton.evaluate(
    (button) => button.clientHeight,
  );

  await sizeOptions.getByRole("radio", { name: "Standard" }).click();
  await expect(body).toHaveCSS("font-size", "16px");
  const standard = await measureText();
  expect(standard.every((size, index) => size > small[index]!)).toBe(true);

  await sizeOptions.getByRole("radio", { name: "Large" }).click();
  await expect(body).toHaveCSS("font-size", "18px");
  const large = await measureText();
  expect(large.every((size, index) => size > standard[index]!)).toBe(true);
  expect(await settingsButton.evaluate((button) => button.clientHeight)).toBe(
    buttonHeight,
  );

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(page).not.toHaveURL(/settings=appearance/);
  await page.reload();
  await expect(body).toHaveCSS("font-size", "18px");
  await settingsButton.click();
  await expect(sizeOptions.getByRole("radio", { name: "Large" })).toBeChecked();
});

test("account notification setting survives clearing browser storage", async ({
  page,
}) => {
  mockLangGraphAPI(page);
  const owner = "00000000-0000-0000-0000-000000000025";
  let enabled: boolean | null = null;
  const patches: unknown[] = [];
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: owner,
        email: "preferences@example.com",
        system_role: "admin",
        needs_setup: false,
      },
    }),
  );
  await page.route("**/api/v1/auth/preferences", async (route) => {
    expect(route.request().headers()["x-expected-user-id"]).toBe(owner);
    if (route.request().method() === "PATCH") {
      const patch = route.request().postDataJSON() as {
        notification_enabled: boolean;
      };
      patches.push(patch);
      enabled = patch.notification_enabled;
      await route.fulfill({ status: 204 });
    } else {
      await route.fulfill({
        json: {
          notification_enabled: enabled,
          model_name: null,
          mode: null,
          reasoning_effort: null,
          // The UI language is already saved, so only the toggle is sent.
          locale: "en-US",
        },
      });
    }
  });
  await page.addInitScript(() => {
    Object.defineProperty(Notification, "permission", {
      configurable: true,
      get: () => "granted",
    });
  });

  async function openSettings(page: Page) {
    await page.goto("/workspace/chats/new");
    await page
      .locator("[data-sidebar='sidebar']")
      .getByRole("button", { name: "Settings", exact: true })
      .click();
    const dialog = page.getByRole("dialog", { name: "Settings", exact: true });
    await dialog
      .getByRole("button", { name: "Notification", exact: true })
      .click();
    // Opening the dialog also waits for hydration. The mock web server starts
    // auth-disabled; refresh the real AuthProvider to this session fixture.
    const hydrated = page.waitForResponse((response) =>
      response.url().endsWith("/api/v1/auth/preferences"),
    );
    await page.evaluate(() =>
      document.dispatchEvent(new Event("visibilitychange")),
    );
    await hydrated;
    // Account resolution remounts the dialog at its default section.
    await dialog
      .getByRole("button", { name: "Notification", exact: true })
      .click();
    return dialog.getByRole("switch", { name: "Notification", exact: true });
  }

  const toggle = await openSettings(page);
  await expect(toggle).toBeChecked();
  await toggle.click();
  await expect.poll(() => enabled).toBe(false);
  await page.evaluate(() => {
    localStorage.clear();
    sessionStorage.clear();
  });
  await expect(await openSettings(page)).not.toBeChecked();
  expect(patches).toEqual([{ notification_enabled: false }]);
});
