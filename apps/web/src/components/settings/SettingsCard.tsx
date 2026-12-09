/** Card shell shared by the system settings page. */
export function SettingsCard({
  title,
  description,
  icon,
  action,
  children,
}: {
  title: string;
  description?: React.ReactNode;
  icon?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="overflow-hidden rounded-2xl border border-hairline bg-canvas shadow-sm">
      <div className="flex items-center justify-between gap-4 border-b border-hairline px-4 py-3.5 sm:px-5">
        <div className="flex min-w-0 items-center gap-3">
          {icon}
          <div className="min-w-0">
            <h2 className="text-body-sm font-semibold text-ink">{title}</h2>
            {description && <div className="mt-0.5 text-caption-sm text-mute">{description}</div>}
          </div>
        </div>
        {action}
      </div>
      <div className="px-4 sm:px-5">{children}</div>
    </div>
  );
}
