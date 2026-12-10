import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { SearchMatchEvidence } from "./SearchMatchEvidence";
import type { EvidenceRow } from "@/lib/searchViewModel";

const ROWS: EvidenceRow[] = [
  {
    id: "c1",
    text: "2019 年",
    kindLabel: "参数",
    verdict: "matched",
    sources: [{ label: "EXIF", value: "2019-08-17" }],
  },
  {
    id: "c3",
    text: "共同参与放风筝",
    kindLabel: "关系",
    verdict: "pending",
    sources: [],
  },
  {
    id: "c4",
    text: "有人",
    kindLabel: "画面",
    verdict: "conflict",
    sources: [{ label: "画面识别 · 人物", value: "两个人" }],
  },
];

describe("SearchMatchEvidence", () => {
  it("stays collapsed until asked, then names each verdict and its source", async () => {
    const user = userEvent.setup();
    render(<SearchMatchEvidence rows={ROWS} matchedTags={[]} />);

    const toggle = screen.getByRole("button", { name: "匹配依据" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("共同参与放风筝")).not.toBeInTheDocument();

    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const row = (text: string) => screen.getByText(text).closest("li") as HTMLElement;
    expect(within(row("2019 年")).getByText("已确认")).toBeInTheDocument();
    expect(within(row("2019 年")).getByText("来源：EXIF「2019-08-17」")).toBeInTheDocument();
    // Two people in one frame is not proof that both took part: it stays pending.
    expect(within(row("共同参与放风筝")).getByText("待确认")).toBeInTheDocument();
    expect(within(row("有人")).getByText("不满足")).toBeInTheDocument();
  });

  it("says so when the server returned no condition-level data", async () => {
    const user = userEvent.setup();
    render(<SearchMatchEvidence rows={null} matchedTags={["海边", "放风筝"]} />);

    await user.click(screen.getByRole("button", { name: "匹配依据" }));

    expect(screen.getByText("暂无匹配依据")).toBeInTheDocument();
    expect(screen.getByText(/相关线索（未按条件核对）：海边、放风筝/)).toBeInTheDocument();
  });
});
