import { Eye, type LucideIcon, Pencil, ShieldCheck, UserCog } from "lucide-react";
import type { ReactNode } from "react";
import type { Level } from "../api";
import { defineText, useText } from "../i18n";

type Tone = "neutral" | "ok" | "warn" | "danger" | "info";

export function Badge({
  tone = "neutral",
  icon: Icon,
  children,
}: {
  tone?: Tone;
  icon?: LucideIcon;
  children: ReactNode;
}) {
  return (
    <span className={tone === "neutral" ? "badge" : `badge badge--${tone}`}>
      {Icon && <Icon size={13} aria-hidden="true" />}
      {children}
    </span>
  );
}

const LEVELS: Record<Level, { tone: Tone; icon: LucideIcon }> = {
  owner: { tone: "ok", icon: ShieldCheck },
  contributor: { tone: "info", icon: Pencil },
  reader: { tone: "neutral", icon: Eye },
  admin: { tone: "warn", icon: UserCog },
};

const LEVEL_NAMES = defineText(
  {
    owner: "所有者",
    contributor: "共同作成者",
    reader: "閲覧者",
    admin: "基盤管理者として表示",
  },
  {
    owner: "Owner",
    contributor: "Contributor",
    reader: "Reader",
    admin: "Viewing as platform administrator",
  },
);

/** そのサブスクリプションでの、見ている人の権限。 */
export function LevelBadge({ level }: { level: Level }) {
  const names = useText(LEVEL_NAMES);
  const { tone, icon } = LEVELS[level];
  return (
    <Badge tone={tone} icon={icon}>
      {names[level]}
    </Badge>
  );
}
