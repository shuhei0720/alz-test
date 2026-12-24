import { Info, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

/** 知らせ。状態の説明や、次にすることの案内に使う。 */
export function Callout({
  tone = "info",
  title,
  children,
}: {
  tone?: "info" | "warn" | "danger";
  title: string;
  children?: ReactNode;
}) {
  const Icon = tone === "info" ? Info : TriangleAlert;
  return (
    <div className={tone === "info" ? "callout" : `callout callout--${tone}`}>
      <Icon className="callout__icon" size={18} aria-hidden="true" />
      <div>
        <p className="callout__title">{title}</p>
        {children && <div className="callout__body">{children}</div>}
      </div>
    </div>
  );
}
