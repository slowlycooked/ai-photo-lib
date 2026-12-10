import { describe, expect, it } from "vitest";
import type { AICapabilitySnapshot } from "@/api";
import {
  aiModelSourceLabel,
  buildAIModelCopyText,
  formatParameterValue,
  isSafeParameter,
  safeParameters,
} from "./aiModelCopy";

const CAPABILITY: AICapabilitySnapshot = {
  capability: "vision",
  label: "图片理解",
  status: "configured",
  status_label: "配置已读取",
  model_id: "vision-model",
  source: "fallback",
  source_label: "回退配置",
  source_detail: "项目未填写模型",
  parameters: [
    { key: "temperature", label: "温度", value: 0, unit: "", source: "project_override" },
    { key: "max_tokens", label: "最大输出", value: 1200, unit: "tokens", source: "system_default" },
    { key: "api_key", label: "API Key", value: "sk-live-secret", source: "project_override" },
    {
      key: "endpoint",
      label: "服务地址",
      value: "http://user:pass@host/v1?api_key=abc",
      source: "system_default",
    },
    { key: "prompt_version", label: "Prompt 版本", value: null, missing_reason: "未找到生效的模板" },
  ],
  issues: [{ code: "bound_profile_unavailable", message: "绑定的服务不可用。" }],
  notes: ["回退发生时直接标出当前使用的来源。"],
};

describe("AI 模型页复制文本", () => {
  it("keeps real 0 and false and explains a missing value", () => {
    expect(formatParameterValue(CAPABILITY.parameters[0])).toBe("0");
    expect(formatParameterValue({ key: "enabled", label: "启用", value: false })).toBe("否");
    expect(formatParameterValue(CAPABILITY.parameters[4])).toBe("未提供（未找到生效的模板）");
    expect(formatParameterValue({ key: "x", label: "X", value: null })).toBe("未提供");
  });

  it("whitelists fields: credentials and credentialed addresses never pass", () => {
    const keys = safeParameters(CAPABILITY).map((parameter) => parameter.key);
    expect(keys).toEqual(["temperature", "max_tokens", "prompt_version"]);
    expect(isSafeParameter({ key: "max_tokens", label: "最大输出", value: 10 })).toBe(true);
    expect(isSafeParameter({ key: "authorization", label: "Authorization", value: "Bearer x" })).toBe(false);
    expect(isSafeParameter({ key: "url", label: "地址", value: "https://h/v1?token=abc" })).toBe(false);
  });

  it("names the project, every capability, its model, parameters, units and sources", () => {
    const text = buildAIModelCopyText({
      title: "当前生效 AI 配置",
      scopeLine: "项目：#4 Martin 的照片库",
      generatedAt: "2026-12-10T00:30:00.000Z",
      snapshotVersion: 1,
      capabilities: [
        CAPABILITY,
        {
          capability: "embedding",
          label: "向量检索",
          status: "not_configured",
          status_label: "未配置",
          model_id: null,
          parameters: [],
          issues: [],
          notes: ["项目尚未建立向量检索配置。"],
        },
      ],
    });

    expect(text).toContain("项目：#4 Martin 的照片库");
    expect(text).toContain("快照版本：1");
    expect(text).toContain("【图片理解】配置已读取");
    expect(text).toContain("模型 ID：vision-model");
    expect(text).toContain("来源：回退配置 · 项目未填写模型");
    expect(text).toContain("- 温度：0（项目覆盖）");
    expect(text).toContain("- 最大输出：1200 tokens（系统默认）");
    expect(text).toContain("- Prompt 版本：未提供（未找到生效的模板）");
    expect(text).toContain("问题：绑定的服务不可用。");
    // A capability without data says so instead of disappearing.
    expect(text).toContain("【向量检索】未配置");
    expect(text).toContain("说明：项目尚未建立向量检索配置。");

    expect(text).not.toContain("sk-live-secret");
    expect(text).not.toContain("user:pass");
    expect(text).not.toContain("api_key=abc");
    expect(text).not.toContain("API Key");
  });

  it("labels an unknown source instead of guessing", () => {
    expect(aiModelSourceLabel(undefined, undefined)).toBe("来源未知");
    expect(aiModelSourceLabel("system_default")).toBe("系统默认");
    expect(aiModelSourceLabel("system_default", "服务器给的名称")).toBe("服务器给的名称");
  });
});
