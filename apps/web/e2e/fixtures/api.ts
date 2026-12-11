import type { Page, Route } from "@playwright/test";

// 1x1 透明 PNG（缩略图/预览/裁剪图等资源类接口）
const PIXEL_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

export const SESSION = {
  user_id: 1,
  username: "martin",
  display_name: "Martin",
  role: "admin",
  capabilities: [],
  sessionTimeoutMinutes: 60,
};

export interface ApiOverride {
  /** 命中则由该 override 响应（先注册者优先） */
  test: (pathname: string) => boolean;
  respond: (route: Route, pathname: string, url: URL) => void | Promise<void>;
}

export function project(id: number, name: string, isDefault = false) {
  return {
    id,
    name,
    description: null,
    photo_library_path: "/photos",
    thumbnail_path: "/thumbs",
    is_default: isDefault,
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-01T00:00:00",
  };
}

export function photo(id: number, projectId = 1, width = 3000, height = 2000) {
  return {
    id,
    project_id: projectId,
    file_name: `IMG_${id}.jpg`,
    mime_type: "image/jpeg",
    width,
    height,
    taken_at: "2026-01-02T03:04:05",
    file_size: 1024,
    status: "ai_indexed",
    thumbnail_path: null,
    gps_latitude: null,
    gps_longitude: null,
    country_name: null,
    admin1: null,
    admin2: null,
    city: null,
    district: null,
    formatted_address: null,
    created_at: "2026-01-02T00:00:00",
    updated_at: "2026-01-02T00:00:00",
  };
}

export interface PersonMock {
  id: number;
  display_name: string;
  is_named: boolean;
  sample_count: number;
  confirmed_sample_count: number;
  auto_assigned_count: number;
  review_pending_count: number;
  representative_face_detection_id?: number | null;
}

function personSummary(person: PersonMock) {
  return {
    ...person,
    project_id: 1,
    normalized_name: person.display_name,
    created_by: "tester",
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-02T00:00:00",
  };
}

function faceDetection(id: number, photoId: number) {
  return {
    id,
    project_id: 1,
    photo_id: photoId,
    bbox_x: 0,
    bbox_y: 0,
    bbox_w: 10,
    bbox_h: 10,
    detection_confidence: 0.9,
    face_quality_score: 0.9,
    face_crop_path: `face-${id}.jpg`,
    face_crop_hash: null,
    status: "embedded",
    error_message: null,
    detected_at: "2026-01-01T00:00:00",
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-02T00:00:00",
    assignment_person_id: null,
    assignment_person_name: null,
    assignment_status: null,
    assignment_source: null,
  };
}

export interface PersonFixture {
  people: PersonMock[];
  photosByPerson?: Record<number, number[]>;
}

export interface PhotoLibraryFixture {
  items: ReturnType<typeof photo>[];
  total?: number;
}

export interface ApiFixtureOptions {
  projects?: ReturnType<typeof project>[];
  photoLibrary?: PhotoLibraryFixture;
  people?: PersonFixture;
  review?: unknown[];
  search?: unknown;
  tags?: unknown;
  quarantine?: {
    settings?: unknown;
    items?: unknown;
    calibration?: unknown;
  };
}

/**
 * 单一 catch-all 路由分发所有 /api 请求：
 * 先匹配 overrides（按顺序），再落到默认响应；避免多条 glob 路由的优先级坑。
 */
export async function mockApi(page: Page, overrides: ApiOverride[] = [], options: ApiFixtureOptions = {}) {
  const photoItems = options.photoLibrary?.items ?? [];
  const photoTotal = options.photoLibrary?.total ?? photoItems.length;
  const byPhotoId = new Map(photoItems.map((item) => [item.id, item]));
  const people = options.people?.people ?? [];
  const personSummaries = people.map(personSummary);
  const personById = new Map(personSummaries.map((person) => [person.id, person]));

  const defaults: Array<ApiOverride> = [
    {
      test: (p) => p.endsWith("/auth/me"),
      respond: (route) => route.fulfill({ json: SESSION }),
    },
    {
      test: (p) => p.endsWith("/auth/logout"),
      respond: (route) => route.fulfill({ status: 204 }),
    },
    {
      test: (p) => p.endsWith("/api/projects") || p.endsWith("/api/projects/"),
      respond: (route) =>
        route.fulfill({
          json: { total: (options.projects ?? [project(1, "家庭库", true)]).length, items: options.projects ?? [project(1, "家庭库", true)] },
        }),
    },
    {
      test: (p) => p.includes("/photos/timeline"),
      respond: (route) =>
        route.fulfill({ json: { items: [{ key: "2026-01", year: 2026, month: 1, count: photoTotal }] } }),
    },
    {
      test: (p) => /\/photos\/\d+\/(thumbnail|preview|original)/.test(p),
      respond: (route) => route.fulfill({ status: 200, body: PIXEL_PNG, contentType: "image/png" }),
    },
    {
      test: (p) => /\/photos\/\d+$/.test(p),
      respond: (route, pathname) => {
        const id = Number(pathname.split("/").pop());
        const found = byPhotoId.get(id);
        return found
          ? route.fulfill({ json: found })
          : route.fulfill({ status: 404, json: { detail: "Photo not found" } });
      },
    },
    {
      test: (p) => /\/photos$/.test(p) && !p.includes("/people/"),
      respond: (route) =>
        route.fulfill({
          json: { total: photoTotal, page: 1, page_size: photoItems.length || 50, items: photoItems, next_cursor: null, has_more: false },
        }),
    },
    {
      test: (p) => p.includes("/folders/tree"),
      respond: (route) => route.fulfill({ json: { project_id: 1, root: null } }),
    },
    {
      test: (p) => p.endsWith("/people/review"),
      respond: (route) =>
        route.fulfill({
          json: {
            total: (options.review ?? []).length,
            items: (options.review ?? []).map((raw, index) => {
              const item = raw as {
                person_id: number;
                face_detection_id: number;
                similarity_score?: number | null;
              };
              const person = personById.get(item.person_id);
              return {
                id: 900 + index,
                project_id: 1,
                person_id: item.person_id,
                face_detection_id: item.face_detection_id,
                assignment_status: "review_pending",
                assignment_source: "similarity_match",
                confidence: 0.7,
                similarity_score: item.similarity_score ?? 0.7,
                is_positive_sample: false,
                is_training_candidate: true,
                created_at: "2026-01-01T00:00:00",
                updated_at: "2026-01-02T00:00:00",
                explanation: {
                  similarity: item.similarity_score ?? 0.7,
                  source: "similarity_match",
                  is_auto: true,
                  is_human_confirmed: false,
                  negative_constraint_affected: false,
                  negative_constraint_count: 0,
                },
                face_detection: faceDetection(item.face_detection_id, 100 + item.face_detection_id),
                person: person ? personSummary(person) : null,
              };
            }),
          },
        }),
    },
    {
      test: (p) => /\/people\/\d+\/photos$/.test(p),
      respond: (route, pathname) => {
        const personId = Number(pathname.split("/")[5]);
        const photoIds = options.people?.photosByPerson?.[personId] ?? [];
        return route.fulfill({
          json: {
            total: photoIds.length,
            items: photoIds.map((photoId) => ({ photo_id: photoId, updated_at: "2026-01-02T00:00:00" })),
          },
        });
      },
    },
    {
      test: (p) => /\/faces\/\d+\/crop/.test(p),
      respond: (route) => route.fulfill({ status: 200, body: PIXEL_PNG, contentType: "image/png" }),
    },
    {
      test: (p) => /\/people\/\d+$/.test(p),
      respond: (route, pathname) => {
        const personId = Number(pathname.split("/").pop());
        const person = personById.get(personId);
        if (!person) return route.fulfill({ status: 404, json: { detail: "Person not found in project" } });
        return route.fulfill({
          json: {
            ...person,
            assignments: [],
            assignments_total: 0,
            assignments_limit: 120,
            assignments_has_more: false,
            review_face_ids: [],
          },
        });
      },
    },
    {
      test: (p) => p.endsWith("/people"),
      respond: (route) => {
        return route.fulfill({ json: { total: personSummaries.length, items: personSummaries } });
      },
    },
    {
      test: (p) => p.endsWith("/search"),
      respond: (route) => route.fulfill({ json: options.search ?? { query: "", total: 0, page: 1, page_size: 50, items: [] } }),
    },
    {
      test: (p) => p.endsWith("/tags"),
      respond: (route) =>
        route.fulfill({
          json:
            options.tags ?? {
              scene_tags: [],
              object_tags: [],
              activity_tags: [],
              quality_tags: [],
              search_keywords: [],
              location_clues: [],
            },
        }),
    },
    {
      test: (p) => p.includes("/photo-quarantine/settings"),
      respond: (route) =>
        route.fulfill({
          json:
            options.quarantine?.settings ?? {
              id: 1,
              project_id: 1,
              enabled: true,
              dry_run: false,
              start_hour: 1,
              end_hour: 6,
              timezone: "Asia/Shanghai",
              model_name: "vlm",
              retention_days: 30,
              created_at: "2026-01-01T00:00:00",
              updated_at: "2026-01-01T00:00:00",
            },
        }),
    },
    {
      test: (p) => p.includes("/photo-quarantine/calibration"),
      respond: (route) =>
        route.fulfill({
          json:
            options.quarantine?.calibration ?? {
              labeled_total: 0,
              target_sample_size: 300,
              minimum_per_label: 10,
              false_positive: 0,
              precision: null,
              recall: null,
              ready_for_auto_move: false,
              categories: [],
            },
        }),
    },
    {
      test: (p) => p.includes("/photo-quarantine/items"),
      respond: (route) => route.fulfill({ json: options.quarantine?.items ?? { total: 0, items: [], classification_counts: {} } }),
    },
    {
      test: (p) => /\/tasks(\?|$)/.test(p) || p.endsWith("/tasks"),
      respond: (route) => route.fulfill({ json: { total: 0, items: [] } }),
    },
    {
      test: (p) => p.endsWith("/api/settings"),
      respond: (route) =>
        route.fulfill({
          json: {
            ai_max_retries: 3,
            ai_worker_concurrency: 2,
            photo_library_path: "/photos",
            host_photo_library_path: "/photos",
          },
        }),
    },
    {
      test: (p) => p.endsWith("/api/users"),
      respond: (route) =>
        route.fulfill({
          json: {
            total: 1,
            items: [
              {
                id: 1,
                username: "martin",
                display_name: "Martin",
                role: "admin",
                is_active: true,
                created_at: "2026-01-01T00:00:00",
                updated_at: "2026-01-01T00:00:00",
              },
            ],
          },
        }),
    },
  ];

  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    const pathname = url.pathname;
    // 只拦截 API；模块/静态资源放行
    if (!pathname.startsWith("/api/")) return route.fallback();
    if (process.env.E2E_DEBUG) console.log("MOCK", route.request().method(), pathname);
    for (const override of overrides) {
      if (override.test(pathname)) {
        await override.respond(route, pathname, url);
        return;
      }
    }
    for (const fallback of defaults) {
      if (fallback.test(pathname)) {
        await fallback.respond(route, pathname, url);
        return;
      }
    }
    return route.fulfill({ json: {} });
  });
}

export function photoListOverride(items: ReturnType<typeof photo>[], total?: number): ApiOverride {
  return {
    test: (p) => /\/photos$/.test(p),
    respond: (route) =>
      route.fulfill({
        json: { total: total ?? items.length, page: 1, page_size: items.length || 50, items, next_cursor: null, has_more: false },
      }),
  };
}
