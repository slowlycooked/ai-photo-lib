import { useState } from "react";
import { AlertTriangle, Check, Loader2, PlugZap } from "lucide-react";
import { Button } from "./Button";

interface ConnectionTestProps {
  onTest: () => Promise<unknown> | void;
  testLabel?: string;
  runningLabel?: string;
  successMessage?: string;
  disabled?: boolean;
}

export function ConnectionTest({
  onTest,
  testLabel = "测试连接",
  runningLabel = "正在测试连接",
  successMessage = "连接成功",
  disabled = false,
}: ConnectionTestProps) {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const handleTest = async () => {
    if (testing || disabled) return;
    setTesting(true);
    setResult({ tone: "success", text: runningLabel });
    try {
      await onTest();
      setResult({ tone: "success", text: successMessage });
    } catch (error) {
      setResult({ tone: "error", text: error instanceof Error ? error.message : "连接失败" });
    } finally {
      setTesting(false);
    }
  };

  const icon = testing ? (
    <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
  ) : result?.tone === "error" ? (
    <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
  ) : (
    <Check className="h-3.5 w-3.5" aria-hidden="true" />
  );

  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button type="button" variant="secondary" size="sm" onClick={handleTest} loading={testing} disabled={disabled}>
        <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
        {testLabel}
      </Button>
      <p
        role="status"
        className={[
          "flex items-center gap-1.5 text-caption-sm",
          result?.tone === "error" ? "font-medium text-danger" : "text-mute",
        ].join(" ")}
      >
        {icon}
        {result?.text ?? "尚未测试"}
      </p>
    </div>
  );
}
