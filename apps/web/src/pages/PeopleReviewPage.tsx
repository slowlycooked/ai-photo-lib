import { AlertCircle, Loader2, ZoomIn } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";
import { PageShell } from "@/app/PageShell";
import { api, type PersonFaceAssignment } from "@/api";
import { OriginalPhotoLightbox } from "@/components/people/OriginalPhotoLightbox";
import { personTint } from "@/components/people/PeopleHeader";
import { usePeopleReviewPage } from "@/hooks/usePeopleReviewPage";

function ReviewFaceImage({
  projectId,
  face,
  preferOriginal = false,
}: {
  projectId: number;
  face: PersonFaceAssignment["face_detection"];
  preferOriginal?: boolean;
}) {
  const [cropFailed, setCropFailed] = useState(false);
  const showCrop = !preferOriginal && face.face_crop_path != null && !cropFailed;

  return (
    <div className="relative w-full aspect-square rounded-md overflow-hidden border border-hairline bg-canvas mb-2">
      {showCrop ? (
        <img
          src={api.projectFaces.cropUrl(projectId, face.id, face.updated_at)}
          alt={`face-${face.id}`}
          loading="lazy"
          decoding="async"
          className="w-full h-full object-cover"
          onError={() => setCropFailed(true)}
        />
      ) : (
        <>
          <img
            src={api.projectPhotos.thumbnailUrl(projectId, face.photo_id)}
            alt={`photo-${face.photo_id}-face-${face.id}`}
            loading="lazy"
            decoding="async"
            className="w-full h-full object-cover"
          />
          <span
            className="absolute left-1 top-1 rounded bg-black/60 px-1 py-0.5 text-[10px] leading-none text-white"
            title={
              preferOriginal
                ? "正在显示整图缩略图"
                : "人脸裁剪图缺失或加载失败，已回退到整图缩略图；可点击下方“查看原图”确认"
            }
          >
            {preferOriginal ? "原图" : face.face_crop_path == null ? "crop 缺失" : "crop 加载失败"}
          </span>
        </>
      )}
    </div>
  );
}

export function PeopleReviewPage() {
  const [movePickerPersonId, setMovePickerPersonId] = useState<number | null>(null);
  const navigate = useNavigate();
  const location = useLocation();
  const {
    routeProjectId,
    currentProject,
    selectedProjectId,
    selectedReviewPersonId,
    page,
    setPage,
    statusMessage,
    errorMessage,
    grouped,
    peopleData,
    peopleById,
    reviewData,
    isLoading,
    isFetching,
    error,
    maxPage,
    moveTargets,
    setMoveTargets,
    minQuality,
    setMinQuality,
    maxQuality,
    setMaxQuality,
    minSimilarity,
    setMinSimilarity,
    actionBusy,
    archivePerson,
    deletePerson,
    batchConfirmReview,
    batchRejectReview,
    batchMoveReview,
  } = usePeopleReviewPage();
  const [activePersonId, setActivePersonId] = useState<number | null>(null);
  const [selectedFaceIdsByPerson, setSelectedFaceIdsByPerson] = useState<Record<number, number[]>>(
    {},
  );
  const [previewTarget, setPreviewTarget] = useState<{ photoId: number; faceId: number } | null>(
    null,
  );
  const [showOriginal, setShowOriginal] = useState(false);

  const activeEntry =
    grouped.find(([personId]) => personId === activePersonId) ?? grouped[0] ?? null;
  const activePersonIdResolved = activeEntry?.[0] ?? null;
  const activeGroupIndex = grouped.findIndex(([personId]) => personId === activePersonIdResolved);
  const nextGroup = activeGroupIndex >= 0 ? grouped[activeGroupIndex + 1] ?? null : null;
  const activeItems = activeEntry?.[1] ?? [];
  const activeFaceIds = activeItems.map((item) => item.face_detection_id);
  const activeSelectedFaceIds =
    activePersonIdResolved == null
      ? []
      : (selectedFaceIdsByPerson[activePersonIdResolved] ?? []).filter((faceId) =>
          activeFaceIds.includes(faceId),
        );
  const activeActionFaceIds =
    activeSelectedFaceIds.length > 0 ? activeSelectedFaceIds : activeFaceIds;
  const activeSelectionLabel =
    activeSelectedFaceIds.length > 0
      ? `已选 ${activeSelectedFaceIds.length} / ${activeFaceIds.length} 张`
      : "未选择时将操作当前目标全部人脸";
  const activePersonName =
    activePersonIdResolved == null
      ? null
      : (peopleById.get(activePersonIdResolved) ?? "未命名");
  const selectedReviewPersonName =
    selectedReviewPersonId == null
      ? null
      : (peopleById.get(selectedReviewPersonId) ?? `#${selectedReviewPersonId}`);
  const activeTargetCandidates =
    activePersonIdResolved == null
      ? []
      : (peopleData?.items ?? []).filter((item) => item.id !== activePersonIdResolved);
  const activeMoveTarget =
    activePersonIdResolved == null
      ? null
      : (moveTargets[activePersonIdResolved] ?? activeTargetCandidates[0]?.id ?? null);
  const movePickerOpen =
    activePersonIdResolved != null && movePickerPersonId === activePersonIdResolved;

  const jumpToPerson = (delta: number) => {
    if (grouped.length === 0) return;
    const baseIndex = activeGroupIndex >= 0 ? activeGroupIndex : 0;
    const next = grouped[(baseIndex + delta + grouped.length) % grouped.length];
    if (next) setActivePersonId(next[0]);
  };

  const handleReviewKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement | null;
    if (!target) return;
    const tag = target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable) return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (activePersonIdResolved == null || actionBusy) return;

    if (event.key === "Enter") {
      event.preventDefault();
      batchConfirmReview(activePersonIdResolved, activeActionFaceIds);
    } else if (event.key === "r" || event.key === "R") {
      event.preventDefault();
      batchRejectReview(activePersonIdResolved, activeActionFaceIds);
    } else if (event.key === "s" || event.key === "S" || event.key === "ArrowRight") {
      event.preventDefault();
      jumpToPerson(1);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      jumpToPerson(-1);
    }
  };

  useEffect(() => {
    if (grouped.length === 0) {
      setActivePersonId(null);
      return;
    }
    if (activePersonId != null && grouped.some(([personId]) => personId === activePersonId)) {
      return;
    }
    setActivePersonId(grouped[0][0]);
  }, [activePersonId, grouped]);

  useEffect(() => {
    const visibleFaceIds = new Set(
      grouped.flatMap(([, items]) => items.map((item) => item.face_detection_id)),
    );
    setSelectedFaceIdsByPerson((prev) => {
      let changed = false;
      const next: Record<number, number[]> = {};
      for (const [personId, faceIds] of Object.entries(prev)) {
        const filtered = faceIds.filter((faceId) => visibleFaceIds.has(faceId));
        if (filtered.length > 0) {
          next[Number(personId)] = filtered;
        }
        if (filtered.length !== faceIds.length) {
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [grouped]);

  const toggleFaceSelection = (personId: number, faceId: number) => {
    setSelectedFaceIdsByPerson((prev) => {
      const current = prev[personId] ?? [];
      const exists = current.includes(faceId);
      const nextForPerson = exists
        ? current.filter((id) => id !== faceId)
        : [...current, faceId];
      return {
        ...prev,
        [personId]: nextForPerson,
      };
    });
  };

  const selectAllFaces = (personId: number, faceIds: number[]) => {
    setSelectedFaceIdsByPerson((prev) => ({
      ...prev,
      [personId]: faceIds,
    }));
  };

  const clearFaceSelection = (personId: number) => {
    setSelectedFaceIdsByPerson((prev) => {
      const next = { ...prev };
      delete next[personId];
      return next;
    });
  };

  if (!Number.isFinite(routeProjectId) || routeProjectId <= 0) {
    return <Navigate to="/photos" replace />;
  }

  return (
    <PageShell className="max-w-[1440px] mx-auto px-4 sm:px-6 py-6">
      <div className="space-y-5 outline-none" onKeyDown={handleReviewKeyDown}>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-heading-md font-semibold text-ink">人脸审核</h1>
          <p className="text-body-sm text-mute mt-1">
            项目 {currentProject?.id === selectedProjectId ? currentProject.name : `#${selectedProjectId}`} ·{" "}
            {isLoading
              ? "正在统计待确认人脸…"
              : `${selectedReviewPersonId != null ? "当前人物" : "全项目"}共 ${(reviewData?.total ?? 0).toLocaleString()} 条待确认人脸`}
            {selectedReviewPersonId != null &&
              ` · 只看 ${selectedReviewPersonName}`}
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <select
            value={selectedReviewPersonId ?? ""}
            onChange={(event) => {
              const next = new URLSearchParams(location.search);
              if (event.target.value) {
                next.set("person_id", event.target.value);
              } else {
                next.delete("person_id");
              }
              navigate(`${location.pathname}${next.toString() ? `?${next}` : ""}`);
            }}
            className="h-9 rounded-md border border-hairline bg-canvas px-2 text-caption-sm text-ink"
            aria-label="按人物筛选待确认人脸"
          >
            <option value="">全部人物</option>
            {(peopleData?.items ?? [])
              .filter((person) => person.review_pending_count > 0)
              .map((person) => (
                <option key={person.id} value={person.id}>
                  {person.display_name}（{person.review_pending_count.toLocaleString()}）
                </option>
              ))}
          </select>
          {selectedReviewPersonId != null && (
            <>
              <Link
                to={`/projects/${selectedProjectId}/people?person_id=${selectedReviewPersonId}`}
                className="px-3 py-1.5 rounded-md border border-hairline text-body-sm text-ink hover:bg-surface-card"
              >
                返回当前人物
              </Link>
              <Link
                to={`/projects/${selectedProjectId}/people/review`}
                className="px-3 py-1.5 rounded-md border border-hairline text-body-sm text-ink hover:bg-surface-card"
              >
                查看全部待确认
              </Link>
            </>
          )}
          <Link
            to={`/projects/${selectedProjectId}/people`}
            className="px-3 py-1.5 rounded-md border border-hairline text-body-sm text-ink hover:bg-surface-card"
          >
            返回人物页
          </Link>
        </div>
      </div>

      <p className="text-caption-sm text-mute">
        快捷键（焦点在审核区内生效）：Enter 确认归属 · R 不是此人 · S 或 → 跳到下一个人物 · ← 上一个人物
      </p>

      {statusMessage && (
        <div className="rounded-md border border-success/30 bg-success/10 px-3 py-2 text-caption-sm text-success">
          {statusMessage}
        </div>
      )}
      {errorMessage && (
        <div className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-caption-sm text-danger">
          {errorMessage}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3 bg-canvas border border-hairline rounded-lg p-3">
        <button
          type="button"
          className="px-3 py-1.5 rounded-md border border-hairline text-body-sm disabled:opacity-50"
          disabled={page <= 1}
          onClick={() => setPage((prev) => Math.max(1, prev - 1))}
        >
          上一页
        </button>
        <span className="text-caption-sm text-mute">第 {page} / {maxPage} 页</span>
        <button
          type="button"
          className="px-3 py-1.5 rounded-md border border-hairline text-body-sm disabled:opacity-50"
          disabled={page >= maxPage || isFetching}
          onClick={() => setPage((prev) => Math.min(maxPage, prev + 1))}
        >
          {isFetching ? "加载中..." : "下一页"}
        </button>
        <button
          type="button"
          onClick={() => setShowOriginal((value) => !value)}
          aria-pressed={showOriginal}
          className="px-3 py-1.5 rounded-md border border-hairline text-caption-sm text-ink hover:bg-secondary-bg"
        >
          {showOriginal ? "显示裁剪图" : "显示原图"}
        </button>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-1.5 text-caption-sm text-mute">
            质量 ≥
            <input
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={minQuality}
              onChange={(event) =>
                setMinQuality(Math.min(1, Math.max(0, Number(event.target.value) || 0)))
              }
              aria-label="最低人脸质量"
              className="h-7 w-16 rounded-sm border border-hairline bg-canvas px-1.5 text-caption-sm text-ink"
            />
          </label>
          <label className="flex items-center gap-1.5 text-caption-sm text-mute">
            质量 ≤
            <input
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={maxQuality ?? ""}
              placeholder="不限"
              onChange={(event) => {
                const raw = event.target.value;
                setMaxQuality(raw === "" ? null : Math.min(1, Math.max(0, Number(raw) || 0)));
              }}
              aria-label="最高人脸质量"
              className="h-7 w-16 rounded-sm border border-hairline bg-canvas px-1.5 text-caption-sm text-ink"
            />
          </label>
          <label className="flex items-center gap-1.5 text-caption-sm text-mute">
            相似度 ≥
            <input
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={minSimilarity}
              onChange={(event) =>
                setMinSimilarity(Math.min(1, Math.max(0, Number(event.target.value) || 0)))
              }
              aria-label="最低相似度"
              className="h-7 w-16 rounded-sm border border-hairline bg-canvas px-1.5 text-caption-sm text-ink"
            />
          </label>
        </div>
      </div>

      {isLoading ? (
        <div className="bg-canvas rounded-lg border border-hairline p-6 flex items-center gap-3 text-mute">
          <Loader2 className="w-4 h-4 animate-spin" />
          正在加载待确认列表...
        </div>
      ) : error ? (
        <div className="bg-canvas rounded-lg border border-hairline p-6 flex items-center gap-3 text-danger">
          <AlertCircle className="w-4 h-4" />
          {(error as Error).message}
        </div>
      ) : grouped.length === 0 ? (
        <div className="bg-canvas rounded-lg border border-hairline p-8 text-center text-mute">
          {selectedReviewPersonId == null
            ? "当前没有待确认人脸"
            : "当前人物没有待确认人脸"}
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_340px] gap-4 h-[calc(100vh-220px)] min-h-[520px] overflow-hidden">
          <section className="min-h-0 overflow-y-auto pr-1 space-y-3">
            {grouped.map(([personId, items]) => {
              const personName = peopleById.get(personId) ?? "未命名";
              const selected = personId === activePersonIdResolved;
              const selectedFaceIds = selectedFaceIdsByPerson[personId] ?? [];

              return (
                <article
                  key={personId}
                  className={[
                    "bg-canvas rounded-lg border p-4 space-y-3",
                    selected ? "border-primary shadow-sm" : "border-hairline",
                  ].join(" ")}
                >
                  <div className="flex items-start justify-between gap-3 flex-wrap">
                    <button
                      type="button"
                      onClick={() => setActivePersonId(personId)}
                      className="flex min-w-0 items-start gap-3 text-left"
                    >
                      <span
                        className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-body-sm font-semibold"
                        style={{
                          background: personTint(personId).bg,
                          color: personTint(personId).ink,
                        }}
                        aria-hidden="true"
                      >
                        {personName.slice(0, 1)}
                      </span>
                      <span className="min-w-0">
                        <h2 className="text-body-sm font-semibold text-ink" title={`人物 #${personId}`}>
                          {personName}
                        </h2>
                        <p className="text-caption-sm text-mute mt-1">
                          当前页待确认 {items.length} 张，点击卡片设为右侧操作目标；勾选后仅处理已选人脸。
                        </p>
                      </span>
                    </button>
                    <div className="flex items-center gap-2 flex-wrap justify-end">
                      {selectedFaceIds.length > 0 && (
                        <span className="px-2 py-0.5 rounded-full bg-surface-soft text-caption-sm text-mute">
                          已选 {selectedFaceIds.length}
                        </span>
                      )}
                      {selected && (
                        <span className="px-2 py-0.5 rounded-full bg-primary/10 text-caption-sm text-link">
                          当前目标
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-5 gap-2">
                    {items.map((assignment, index) => {
                      const faceSelected = selectedFaceIds.includes(assignment.face_detection_id);

                      return (
                        <div key={assignment.id}>
                          <button
                            type="button"
                            onClick={() => {
                              setActivePersonId(personId);
                              toggleFaceSelection(personId, assignment.face_detection_id);
                            }}
                            aria-pressed={faceSelected}
                            aria-label={`选择人脸 ${index + 1}`}
                            className={[
                              "w-full rounded-lg border bg-surface-soft p-2 text-left transition",
                              faceSelected
                                ? "border-primary ring-2 ring-primary/20"
                                : "border-hairline",
                            ].join(" ")}
                          >
                            <ReviewFaceImage
                              projectId={selectedProjectId}
                              face={assignment.face_detection}
                              preferOriginal={showOriginal}
                            />
                            <div className="flex items-center justify-between gap-2 text-[11px] text-mute">
                              <span title={`face #${assignment.face_detection_id}`}>人脸 {index + 1}</span>
                              {faceSelected && <span className="text-link">已选</span>}
                              {assignment.similarity_score != null && (
                                <span>{Math.round(assignment.similarity_score * 100)}%</span>
                              )}
                            </div>
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setPreviewTarget({
                                photoId: assignment.face_detection.photo_id,
                                faceId: assignment.face_detection.id,
                              })
                            }
                            className="mt-1 inline-flex w-full items-center justify-center gap-1 rounded-md border border-hairline px-2 py-1 text-[11px] text-secondary hover:bg-surface-card"
                            aria-label={`查看 face ${assignment.face_detection.id} 的原始照片`}
                          >
                            <ZoomIn className="h-3 w-3" aria-hidden="true" />
                            查看原图 #{assignment.face_detection.photo_id}
                          </button>
                        </div>
                      );
                    })}
                  </div>

                  <div className="flex items-center gap-2 flex-wrap border-t border-hairline pt-3">
                    <button
                      type="button"
                      onClick={() => setActivePersonId(personId)}
                      className="px-2.5 py-1 rounded-md border border-hairline text-caption-sm text-ink hover:bg-surface-card"
                    >
                      设为目标
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        selectedFaceIds.length === items.length
                          ? clearFaceSelection(personId)
                          : selectAllFaces(
                              personId,
                              items.map((item) => item.face_detection_id),
                            )
                      }
                      className="px-2.5 py-1 rounded-md border border-hairline text-caption-sm text-ink hover:bg-surface-card"
                    >
                      {selectedFaceIds.length === items.length ? "清除选择" : "全选"}
                    </button>
                    <Link
                      to={`/projects/${selectedProjectId}/people?person_id=${personId}`}
                      className="px-2.5 py-1 rounded-md border border-hairline text-caption-sm text-ink hover:bg-surface-card"
                    >
                      查看人物页
                    </Link>
                    <button
                      type="button"
                      onClick={() => archivePerson(personId)}
                      className="px-2.5 py-1 rounded-md border border-hairline text-caption-sm text-ink hover:bg-surface-card"
                    >
                      归档人物
                    </button>
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => {
                        if (!window.confirm("删除人物前，请确保该人物没有有效的人脸归属。确认继续？")) return;
                        deletePerson(personId);
                      }}
                      className="px-2.5 py-1 rounded-md border border-danger/30 text-caption-sm text-danger hover:bg-danger/10 disabled:opacity-50"
                    >
                      删除人物
                    </button>
                  </div>
                </article>
              );
            })}

          </section>

          <aside className="min-h-0 rounded-lg border border-hairline bg-canvas p-4">
            <div className="h-full overflow-y-auto space-y-4">
              <div>
                <p className="text-caption-sm text-mute">审核操作</p>
                {activePersonIdResolved == null ? (
                  <h2 className="text-body-sm font-semibold text-ink mt-0.5">请选择左侧卡片</h2>
                ) : (
                  <>
                    <h2
                      className="text-body-sm font-semibold text-ink mt-0.5"
                      title={`人物 #${activePersonIdResolved}`}
                    >
                      {activePersonName}
                    </h2>
                    <p className="text-caption-sm text-mute mt-1">
                      当前目标 {activeItems.length} 张待确认人脸。
                    </p>
                    <p className="text-caption-sm text-mute mt-1">{activeSelectionLabel}</p>
                    {nextGroup && (
                      <button
                        type="button"
                        onClick={() => setActivePersonId(nextGroup[0])}
                        className="mt-2 w-full rounded-md border border-hairline px-2.5 py-1.5 text-caption-sm text-ink hover:bg-surface-card"
                      >
                        下一组：{peopleById.get(nextGroup[0]) ?? "未命名"}（{nextGroup[1].length} 张）
                      </button>
                    )}
                  </>
                )}
              </div>

              {activePersonIdResolved != null && (
                <>
                  <div className="grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      disabled={actionBusy || activeActionFaceIds.length === 0}
                      onClick={() => batchConfirmReview(activePersonIdResolved, activeActionFaceIds)}
                      className="px-2.5 py-2 rounded-md border border-success/30 bg-success/10 text-caption-sm text-success hover:bg-success/20 disabled:opacity-50"
                    >
                      {activeSelectedFaceIds.length > 0
                        ? `确认已选 (${activeSelectedFaceIds.length})`
                        : "批量确认"}
                    </button>
                    <button
                      type="button"
                      disabled={actionBusy || activeActionFaceIds.length === 0}
                      onClick={() => batchRejectReview(activePersonIdResolved, activeActionFaceIds)}
                      className="px-2.5 py-2 rounded-md border border-danger/30 bg-danger/10 text-caption-sm text-danger hover:bg-danger/20 disabled:opacity-50"
                    >
                      {activeSelectedFaceIds.length > 0
                        ? `排除已选 (${activeSelectedFaceIds.length})`
                        : "批量排除"}
                    </button>
                  </div>

                  {activeTargetCandidates.length > 0 && activeMoveTarget != null && (
                    <div className="space-y-2">
                      {!movePickerOpen ? (
                        <button
                          type="button"
                          disabled={actionBusy}
                          onClick={() => setMovePickerPersonId(activePersonIdResolved)}
                          className="w-full px-2.5 py-2 rounded-md border border-hairline text-caption-sm text-ink hover:bg-surface-card disabled:opacity-50"
                        >
                          移动到...
                        </button>
                      ) : (
                        <>
                          <select
                            aria-label="移动目标人物"
                            className="w-full px-2 py-2 rounded-md border border-hairline bg-canvas text-caption-sm"
                            value={activeMoveTarget}
                            onChange={(e) => {
                              setMoveTargets((prev) => ({
                                ...prev,
                                [activePersonIdResolved]: Number(e.target.value),
                              }));
                            }}
                          >
                            {activeTargetCandidates.map((candidate) => (
                              <option key={candidate.id} value={candidate.id}>
                                移动到：{candidate.display_name}
                              </option>
                            ))}
                          </select>
                          <div className="grid grid-cols-2 gap-2">
                            <button
                              type="button"
                              disabled={actionBusy}
                              onClick={() =>
                                batchMoveReview(
                                  activePersonIdResolved,
                                  activeMoveTarget,
                                  activeActionFaceIds,
                                )
                              }
                              className="px-2.5 py-2 rounded-md border border-hairline text-caption-sm text-ink hover:bg-surface-card disabled:opacity-50"
                            >
                              {activeSelectedFaceIds.length > 0
                                ? `移动已选 (${activeSelectedFaceIds.length})`
                                : "批量移动"}
                            </button>
                            <button
                              type="button"
                              onClick={() => setMovePickerPersonId(null)}
                              className="px-2.5 py-2 rounded-md border border-hairline text-caption-sm text-ink hover:bg-surface-card"
                            >
                              收起
                            </button>
                          </div>
                        </>
                      )}
                    </div>
                  )}
                </>
              )}
            </div>
          </aside>
        </div>
      )}

      {previewTarget && (
        <OriginalPhotoLightbox
          projectId={selectedProjectId}
          photoId={previewTarget.photoId}
          faceId={previewTarget.faceId}
          onClose={() => setPreviewTarget(null)}
        />
      )}
      </div>
    </PageShell>
  );
}
