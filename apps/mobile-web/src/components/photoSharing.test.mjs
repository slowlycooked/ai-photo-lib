import assert from "node:assert/strict";
import test from "node:test";

import { canSharePhoto, shareOriginalPhoto } from "./photoSharing.ts";

test("uses file sharing only when the browser supports it", () => {
  assert.equal(canSharePhoto("photo.jpg", "image/jpeg", {}), false);
  assert.equal(
    canSharePhoto("photo.jpg", "image/jpeg", {
      share: async () => {},
      canShare: ({ files }) => files[0].name === "photo.jpg" && files[0].type === "image/jpeg",
    }),
    true,
  );
});

test("shares the original file with its filename and media type", async () => {
  let sharedFile;
  let requestedCredentials;
  const response = new Response(new Blob(["original"], { type: "image/jpeg" }));

  await shareOriginalPhoto(
    {
      url: "/api/projects/1/photos/2/original",
      fileName: "photo.jpg",
      mimeType: "image/jpeg",
    },
    async (_url, init) => {
      requestedCredentials = init.credentials;
      return response;
    },
    {
      share: async ({ files }) => {
        sharedFile = files[0];
      },
    },
  );

  assert.equal(requestedCredentials, "same-origin");
  assert.equal(sharedFile.name, "photo.jpg");
  assert.equal(sharedFile.type, "image/jpeg");
  assert.equal(await sharedFile.text(), "original");
});

test("does not share an error response as a photo", async () => {
  let shareCalled = false;

  await assert.rejects(
    shareOriginalPhoto(
      { url: "/original", fileName: "photo.jpg", mimeType: "image/jpeg" },
      async () => new Response("missing", { status: 404 }),
      { share: async () => { shareCalled = true; } },
    ),
    /404/,
  );
  assert.equal(shareCalled, false);
});
