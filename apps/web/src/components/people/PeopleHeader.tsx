import { ScanFace, Settings2 } from "lucide-react";
import { Link } from "react-router-dom";
import { AI_MODELS_SECTION } from "@/lib/settingsPaths";

/** 人物身份浅色调板：相邻色相 ≥60°，仅用于头像底色（身份，不是数据色） */
export const PERSON_TINTS: Array<{ bg: string; ink: string }> = [
  { bg: "#f6e3e6", ink: "#8c3a4b" }, // 玫红
  { bg: "#e2e9f5", ink: "#33507e" }, // 蓝
  { bg: "#ddf0ee", ink: "#1b5c54" }, // 青
  { bg: "#f7ecd8", ink: "#8a5a13" }, // 琥珀
  { bg: "#e7efd9", ink: "#4a6420" }, // 草绿
  { bg: "#f2e2d7", ink: "#8a4a1f" }, // 陶土
];

export function personTint(personId: number) {
  return PERSON_TINTS[Math.abs(personId) % PERSON_TINTS.length];
}

export function PeopleHeader({
  projectId,
  projectName,
  peopleCount,
  namedCount,
  unnamedCount,
  reviewPendingCount,
  reviewPendingIsTotal,
  loading = false,
}: {
  projectId: number;
  projectName: string;
  peopleCount: number;
  namedCount: number;
  unnamedCount: number;
  reviewPendingCount: number;
  reviewPendingIsTotal: boolean;
  loading?: boolean;
}) {
  const stat = (value: number) => (loading ? "—" : value.toLocaleString());
  return (
    <header className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-heading-lg font-semibold text-ink">人物</h1>
        <p className="text-body-sm text-mute">{projectName}</p>
        <nav
          className="ml-auto flex flex-wrap items-center gap-2"
          aria-label="人物页面快捷入口"
        >
          <Link
            to={`/projects/${projectId}/settings/${AI_MODELS_SECTION}`}
            className="inline-flex min-h-9 items-center gap-2 rounded-sm border border-hairline bg-canvas px-3 text-btn-sm font-medium text-secondary transition-colors hover:bg-surface-card hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
          >
            <Settings2 className="h-4 w-4" aria-hidden="true" strokeWidth={1.5} />
            AI 模型
          </Link>
          <Link
            to={`/projects/${projectId}/people/review`}
            className="inline-flex min-h-9 items-center gap-2 rounded-sm bg-primary px-4 text-btn-sm font-semibold text-white transition-colors hover:bg-primary-pressed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
          >
            <ScanFace className="h-4 w-4" aria-hidden="true" strokeWidth={1.5} />
            审核人脸{reviewPendingCount > 0 ? `（${reviewPendingCount}）` : ""}
          </Link>
        </nav>
      </div>

      {/* KPI 条：待确认为首屏答案（唯一强调色），其余墨色；数字标注统计范围 */}
      <div
        className="grid grid-cols-2 border border-hairline rounded-md bg-canvas sm:grid-cols-4"
        aria-label={`${reviewPendingIsTotal ? "全项目" : "当前列表"}待确认 ${reviewPendingCount} 条人脸，人物分组 ${peopleCount}，已命名 ${namedCount} 人，未命名 ${unnamedCount} 人`}
      >
        <div className="px-4 py-3">
          <p className="text-caption-md text-mute">
            待确认人脸（{reviewPendingIsTotal ? "全项目" : "当前列表"}）
          </p>
          <p className={`text-[24px] leading-8 tabular-nums ${reviewPendingCount > 0 ? "text-accent" : "text-ink"}`}>
            {stat(reviewPendingCount)}
          </p>
        </div>
        <div className="border-t border-rule px-4 py-3 sm:border-t-0 sm:border-l">
          <p className="text-caption-md text-mute">人物分组</p>
          <p className="text-[20px] leading-7 tabular-nums text-ink">{stat(peopleCount)}</p>
        </div>
        <div className="border-t border-l border-rule px-4 py-3 sm:border-t-0">
          <p className="text-caption-md text-mute">已命名</p>
          <p className="text-[20px] leading-7 tabular-nums text-ink">{stat(namedCount)}</p>
        </div>
        <div className="border-t border-l border-rule px-4 py-3 sm:border-t-0 sm:border-l">
          <p className="text-caption-md text-mute">未命名</p>
          <p className="text-[20px] leading-7 tabular-nums text-ink">{stat(unnamedCount)}</p>
        </div>
      </div>
    </header>
  );
}
