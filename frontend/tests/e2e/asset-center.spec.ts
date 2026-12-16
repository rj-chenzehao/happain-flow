import { expect, test } from "@playwright/test";

import type { AssetEntry } from "@/core/assets";

import { mockLangGraphAPI } from "./utils/mock-api";

test("takes reference audio from a library folder and waits for Suno credit approval", async ({
  page,
  context,
}) => {
  mockLangGraphAPI(page);
  const baseURL = test.info().project.use.baseURL ?? "http://localhost:3000";
  await context.addCookies([{ name: "locale", value: "en-US", url: baseURL }]);
  const approvals: boolean[] = [];
  const clipId = "929d0790-ede1-4050-8605-5ca7ce1e6078";

  await page.route("**/api/assets**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/status"))
      return route.fulfill({ json: { available: true } });
    expect(url.searchParams.get("kind")).toBe("audio");
    expect(url.searchParams.get("include_folders")).toBe("true");
    const isFolder = url.searchParams.get("parent_id") === "my-audio";
    return route.fulfill({
      json: {
        total: 1,
        items: isFolder
          ? [{ id: "audio-id", name: "Rhythm.mp3", kind: "file" }]
          : [{ id: "my-audio", name: "Reference tracks", kind: "folder" }],
        breadcrumbs: isFolder
          ? [{ id: "my-audio", name: "Reference tracks" }]
          : [],
      },
    });
  });
  await page.route("**/api/music-creator/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/status"))
      return route.fulfill({ json: { available: true } });
    if (path.endsWith("/analyze-asset/audio-id") && request.method() === "POST")
      return route.fulfill({
        json: { bpm: 119, duration: 41, confidence: 0.99 },
      });
    if (path.endsWith("/generate") && request.method() === "POST") {
      expect(request.postDataJSON()).toMatchObject({
        description: "Reference tempo about 119 BPM. Instrumental soundtrack",
      });
      return route.fulfill({ json: { clip_ids: [clipId] } });
    }
    if (path.endsWith("/clips/" + clipId))
      return route.fulfill({
        json: {
          id: clipId,
          title: "Evening",
          status: "complete",
          song_url: null,
        },
      });
    if (path.endsWith("/clips/" + clipId + "/save-to-assets")) {
      const body = request.postDataJSON() as { confirm: boolean };
      approvals.push(body.confirm);
      return route.fulfill({
        json: { status: body.confirm ? "saved" : "requires_credit" },
      });
    }
    return route.fulfill({ status: 404 });
  });

  await page.goto("/workspace/music-creator");
  await page
    .getByRole("button", { name: "Choose reference audio from asset library" })
    .click();
  const picker = page.getByRole("dialog", { name: "Select an asset" });
  await picker
    .getByRole("button", { name: "Reference tracks", exact: true })
    .click();
  await picker.getByRole("button", { name: "Rhythm.mp3 Select" }).click();
  await expect(page.getByText("119 BPM", { exact: false })).toBeVisible();
  await page.getByRole("textbox", { name: "Title" }).fill("Evening");
  await page
    .getByRole("textbox", { name: "Music style" })
    .fill("Instrumental soundtrack");
  await page
    .getByRole("button", { name: "Generate instrumental music with Suno" })
    .click();
  await page.getByRole("button", { name: "Save to asset library" }).click();
  await expect(
    page.getByText("Downloading this track uses one Suno download credit."),
  ).toBeVisible();
  expect(approvals).toEqual([false]);
  await page.getByRole("button", { name: "Use a credit and save" }).click();
  await expect(
    page.getByRole("button", { name: "Saved", exact: true }),
  ).toBeDisabled();
  expect(approvals).toEqual([false, true]);
});

test("manages private assets through the library and recycle bin", async ({
  page,
  context,
}) => {
  mockLangGraphAPI(page);
  const baseURL = test.info().project.use.baseURL ?? "http://localhost:3000";
  await context.addCookies([{ name: "locale", value: "en-US", url: baseURL }]);
  const rows = new Map<string, AssetEntry>();
  const attempts: string[] = [];
  const timestamp = "2026-12-16T10:00:00Z";
  let next = 0;
  function create(
    name: string,
    parent_id: string | null,
    kind: AssetEntry["kind"],
  ) {
    const id = String(++next);
    const entry: AssetEntry = {
      id,
      name,
      parent_id,
      kind,
      category: kind === "file" ? "document" : null,
      media_type: kind === "file" ? "text/plain" : null,
      size: kind === "file" ? 12 : null,
      source: "upload",
      state: "ready",
      deleted_at: null,
      created_at: timestamp,
      updated_at: timestamp,
    };
    rows.set(id, entry);
    return entry;
  }
  await page.route("**/api/assets**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    const path = url.pathname.slice("/api/assets".length);
    if (path === "/status") return route.fulfill({ json: { available: true } });
    if (path === "/folders" && method === "POST") {
      const data = request.postDataJSON() as {
        name: string;
        parent_id: string | null;
      };
      return route.fulfill({
        status: 201,
        json: create(data.name, data.parent_id, "folder"),
      });
    }
    if (path === "" && method === "POST") {
      const key = url.searchParams.get("request_id") ?? "";
      const name = url.searchParams.get("name") ?? "";
      if (name === "retry.txt") {
        attempts.push(key);
        if (attempts.length === 1)
          return route.fulfill({
            status: 503,
            json: { detail: "asset_storage_unavailable" },
          });
      }
      return route.fulfill({
        status: 201,
        json: create(name, url.searchParams.get("parent_id"), "file"),
      });
    }
    if (path === "" && method === "GET") {
      const parentId = url.searchParams.get("parent_id");
      const trash = url.searchParams.has("trash");
      const search = url.searchParams.get("q")?.toLowerCase() ?? "";
      const kind = url.searchParams.get("kind");
      const items = [...rows.values()].filter(
        (item) =>
          item.state === (trash ? "trash" : "ready") &&
          (trash || item.parent_id === parentId) &&
          (!kind || item.kind === kind || item.category === kind) &&
          item.name.toLowerCase().includes(search),
      );
      const parent = parentId ? rows.get(parentId) : undefined;
      return route.fulfill({
        json: {
          items,
          total: items.length,
          breadcrumbs: parent ? [{ id: parent.id, name: parent.name }] : [],
        },
      });
    }
    const [, id, action] = path.split("/");
    const row = id ? rows.get(id) : undefined;
    if (!row) return route.fulfill({ status: 404 });
    if (action === "content") {
      if (url.searchParams.get("download") === "true")
        return route.fulfill({
          body: "Preview text",
          headers: {
            "Content-Disposition": 'attachment; filename="notes.txt"',
          },
        });
      return route.fulfill({ body: "Preview text", contentType: "text/plain" });
    }
    if (action === "restore") {
      row.state = "ready";
      return route.fulfill({ json: row });
    }
    if (method === "PATCH") {
      Object.assign(row, request.postDataJSON() as Partial<AssetEntry>);
      return route.fulfill({ json: row });
    }
    if (method === "DELETE") {
      if (url.searchParams.has("permanent")) rows.delete(row.id);
      else row.state = "trash";
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ status: 404 });
  });

  await page.goto("/workspace/assets");
  await expect(
    page.getByRole("heading", { name: "Asset Center" }),
  ).toBeVisible();
  await expect(
    page.getByRole("tab", { name: "Media Library" }),
  ).toHaveAttribute("aria-selected", "true");
  await page.getByRole("button", { name: "New folder" }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("课程素材");
  await page.getByRole("button", { name: "Save", exact: true }).click();

  await page.getByLabel("Upload files", { exact: true }).setInputFiles([
    {
      name: "notes.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Preview text"),
    },
    {
      name: "retry.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Preview text"),
    },
  ]);
  await expect(
    page.getByText(
      "Asset storage is temporarily unavailable. Try again shortly.",
    ),
  ).toBeVisible();
  await page.getByRole("button", { name: "retry.txt · Retry" }).click();
  await expect(
    page.getByRole("button", { name: "retry.txt", exact: true }),
  ).toBeVisible();
  expect(attempts[0]).toBeTruthy();
  expect(attempts).toEqual([attempts[0], attempts[0]]);

  await page.getByRole("button", { name: "notes.txt", exact: true }).click();
  await expect(page.getByText("Preview text", { exact: true })).toBeVisible();
  const dialog = page.getByRole("dialog");
  const download = page.waitForEvent("download");
  await dialog.getByRole("link", { name: "Download" }).click();
  expect((await download).suggestedFilename()).toBe("notes.txt");
  await dialog.getByRole("button", { name: "Close" }).click();

  await page.getByRole("checkbox", { name: "notes.txt" }).check();
  await page.getByRole("button", { name: "Move", exact: true }).click();
  await dialog.getByRole("button", { name: "课程素材" }).click();
  await dialog.getByRole("button", { name: "Move here" }).click();
  await expect(dialog).toBeHidden();
  await page.getByRole("button", { name: "课程素材", exact: true }).click();
  await expect(
    page
      .getByRole("navigation", { name: "Choose destination folder" })
      .getByText("课程素材"),
  ).toBeVisible();
  await page.getByRole("button", { name: "notes.txt · Actions" }).click();
  await page.getByRole("menuitem", { name: "Rename" }).click();
  await dialog.getByRole("textbox", { name: "Name" }).fill("renamed.txt");
  await dialog.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByRole("button", { name: "renamed.txt · Actions" }).click();
  await page.getByRole("menuitem", { name: "Move to trash" }).click();
  await dialog.getByRole("button", { name: "Move to trash" }).click();

  await page.getByRole("tab", { name: "Trash" }).click();
  await page.getByRole("button", { name: "renamed.txt · Actions" }).click();
  await page.getByRole("menuitem", { name: "Restore" }).click();
  await expect(page.getByText("Trash is empty")).toBeVisible();
  await page.getByRole("tab", { name: "Media Library" }).click();
  await expect(
    page.getByRole("button", { name: "renamed.txt", exact: true }),
  ).toBeVisible();
});
