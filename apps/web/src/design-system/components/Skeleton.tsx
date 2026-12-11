interface SkeletonProps {
  className?: string;
}

export function Skeleton({ className }: SkeletonProps) {
  return (
    <div
      aria-hidden="true"
      className={["animate-pulse rounded-md bg-secondary-bg motion-reduce:animate-none", className].join(" ")}
    />
  );
}
