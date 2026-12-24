// 初期設定の画面の枠。
import { Compass } from "lucide-react";
import type { ReactNode } from "react";
import { LanguageSwitch } from "../../src/components/Shell";
import { defineText, useText } from "../../src/i18n";

const TEXT = defineText(
  { language: "表示する言語", back: "紹介ページ" },
  { language: "Language", back: "Introduction" },
);

export function Frame({
  title,
  sub,
  children,
}: {
  title: string;
  sub: string;
  children: ReactNode;
}) {
  const text = useText(TEXT);
  return (
    <div className="site">
      <header className="banner">
        <h1 className="banner__title">
          <span className="banner__mark">
            <Compass size={20} aria-hidden="true" />
          </span>
          {title}
        </h1>
        <p className="banner__sub">{sub}</p>
      </header>
      <main className="setup">
        <p className="setup__tools">
          <a href="./">{text.back}</a>
          <LanguageSwitch label={text.language} />
        </p>
        {children}
      </main>
    </div>
  );
}
