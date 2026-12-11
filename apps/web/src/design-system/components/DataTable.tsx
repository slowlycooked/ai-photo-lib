import type { ReactNode } from "react";

export interface DataColumn<T> {
  key: string;
  header: ReactNode;
  align?: "left" | "center" | "right";
  width?: number | string;
  render?: (row: T) => ReactNode;
}

interface DataTableProps<T> {
  caption: ReactNode;
  columns: DataColumn<T>[];
  rows: T[];
  rowKey: (row: T) => string | number;
  loading?: boolean;
  emptyMessage?: ReactNode;
  className?: string;
}

const ALIGN_CLASS = {
  left: "text-left",
  center: "text-center",
  right: "text-right",
} as const;

export function DataTable<T>({
  caption,
  columns,
  rows,
  rowKey,
  loading = false,
  emptyMessage = "暂无数据",
  className,
}: DataTableProps<T>) {
  return (
    <div className={["overflow-x-auto", className].filter(Boolean).join(" ")}>
      <table className="w-full border-collapse text-body-sm" aria-busy={loading || undefined}>
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b border-hairline">
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                style={column.width == null ? undefined : { width: column.width }}
                className={`px-3 py-2 font-semibold text-mute ${ALIGN_CLASS[column.align ?? "left"]}`}
              >
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} className="px-3 py-8 text-center text-mute">{emptyMessage}</td>
            </tr>
          ) : (
            rows.map((row) => (
              <tr key={rowKey(row)} className="border-b border-hairline last:border-b-0 hover:bg-surface-soft">
                {columns.map((column) => (
                  <td
                    key={column.key}
                    className={`px-3 py-2 text-ink ${ALIGN_CLASS[column.align ?? "left"]}`}
                  >
                    {column.render ? column.render(row) : String((row as Record<string, unknown>)[column.key] ?? "")}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
