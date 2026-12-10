/**
 * Text of the AI model page and of what it copies for a development agent.
 *
 * Everything shown or copied is built from these functions, and both go
 * through the same field whitelist: credential-like parameters and addresses
 * with embedded credentials never reach the page or the clipboard, even if a
 * future API build started returning them.
 */
import type { AICapabilitySnapshot, AIModelParameter } from "@/api/types";

const SOURCE_LABELS: Record<string, string> = {
  project_override: "项目覆盖",
  system_default: "系统默认",
  fallback: "回退配置",
};

/** Parameter names that hold a credential rather than a readable setting. */
const SECRET_NAME_RE =
  /api[_-]?key|secret|password|passwd|authorization|access[_-]?token|private[_-]?key|request[_-]?header/i;
/** `scheme://user:pass@host` and `?api_key=…`-style query credentials. */
const CREDENTIAL_URL_RE = /:\/\/[^\s/@]+:[^\s/@]+@|[?&](?:api[_-]?key|token|secret|sig|signature)=/i;

export function aiModelSourceLabel(source?: string | null, serverLabel?: string | null): string {
  if (serverLabel) return serverLabel;
  if (source) return SOURCE_LABELS[source] ?? source;
  return "来源未知";
}

/** False for anything that must not be displayed or copied. */
export function isSafeParameter(parameter: AIModelParameter): boolean {
  if (SECRET_NAME_RE.test(parameter.key) || SECRET_NAME_RE.test(parameter.label)) {
    return false;
  }
  return !(typeof parameter.value === "string" && CREDENTIAL_URL_RE.test(parameter.value));
}

export function safeParameters(capability: AICapabilitySnapshot): AIModelParameter[] {
  return (capability.parameters ?? []).filter(isSafeParameter);
}

/** `null` is the only value that means "not provided"; `0` and `false` are values. */
export function formatParameterValue(parameter: AIModelParameter): string {
  const value = parameter.value;
  if (value === null || value === undefined) {
    return parameter.missing_reason ? `未提供（${parameter.missing_reason}）` : "未提供";
  }
  if (typeof value === "boolean") return value ? "是" : "否";
  return String(value);
}

export function formatReadTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function parameterLine(parameter: AIModelParameter): string {
  const value = formatParameterValue(parameter);
  const withUnit = parameter.unit ? `${value} ${parameter.unit}` : value;
  const origin = parameter.source ? aiModelSourceLabel(parameter.source) : "";
  return `- ${parameter.label}：${withUnit}${origin ? `（${origin}）` : ""}`;
}

function sourceLine(capability: AICapabilitySnapshot): string {
  const label = aiModelSourceLabel(capability.source, capability.source_label);
  return capability.source_detail ? `${label} · ${capability.source_detail}` : label;
}

export interface AIModelCopyInput {
  title: string;
  scopeLine: string;
  generatedAt?: string | null;
  snapshotVersion?: number | null;
  capabilities: AICapabilitySnapshot[];
}

/**
 * Readable handover text: project, capability, model ID, parameters with
 * units, the source of each value, and every fallback or missing item.
 */
export function buildAIModelCopyText(input: AIModelCopyInput): string {
  const lines: string[] = [`AI Photo Lib · ${input.title}`, input.scopeLine];
  const readTime = formatReadTime(input.generatedAt);
  if (readTime) lines.push(`读取时间：${readTime}`);
  if (input.snapshotVersion != null) lines.push(`快照版本：${input.snapshotVersion}`);

  if (input.capabilities.length === 0) {
    lines.push("", "没有读取到任何能力配置。");
  }

  for (const capability of input.capabilities) {
    lines.push("", `【${capability.label}】${capability.status_label}`);
    if (capability.model_id) {
      lines.push(`模型 ID：${capability.model_id}`);
      lines.push(`来源：${sourceLine(capability)}`);
    }
    const parameters = safeParameters(capability);
    if (parameters.length > 0) {
      lines.push("参数：");
      for (const parameter of parameters) {
        lines.push(parameterLine(parameter));
      }
    }
    for (const note of capability.notes ?? []) {
      lines.push(`说明：${note}`);
    }
    for (const issue of capability.issues ?? []) {
      lines.push(`问题：${issue.message}`);
    }
  }
  return lines.join("\n");
}
