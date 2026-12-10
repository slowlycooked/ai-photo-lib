/**
 * Paths of the read-only AI model page and of the old settings links that now
 * open one of its capabilities.
 */

export const AI_MODELS_SECTION = "ai-models";

/** Capability an old project-settings link pointed at. */
export const LEGACY_CAPABILITY_SECTIONS: Record<string, string> = {
  "vision-ai": "vision",
  "embedding-ai": "embedding",
  "planner-ai": "query_planner",
  // Search tuning used to live on its own page; the query-understanding row is
  // the closest capability of the overview.
  advanced: "query_planner",
};

/** Where an old settings section opens now; `null` when it is not a legacy one. */
export function legacyAIModelsRedirect(
  section: string,
  projectId: number | null,
  search: string,
): string | null {
  const params = new URLSearchParams(search);
  let sectionParam: "system" | null = null;

  if (section === "ai" || section === "" || LEGACY_CAPABILITY_SECTIONS[section]) {
    const capability = LEGACY_CAPABILITY_SECTIONS[section];
    if (capability) {
      params.set("capability", capability);
    }
  } else if (section === "ai-services") {
    // The old system AI service page is the 系统默认 area of the same overview.
    sectionParam = "system";
  } else {
    return null;
  }

  if (sectionParam) {
    params.set("section", sectionParam);
  }
  const query = params.toString();
  const base =
    projectId != null ? `/projects/${projectId}/settings/${AI_MODELS_SECTION}` : `/settings/${AI_MODELS_SECTION}`;
  return query ? `${base}?${query}` : base;
}
