import { Link } from "react-router";
import { Empty } from "../components/States";
import { defineText, useText } from "../i18n";

const TEXT = defineText(
  {
    title: "ページが見つかりません",
    body: "URL が変わったか、まだ用意されていない画面です。",
    home: "ホームへ戻る",
  },
  {
    title: "Page not found",
    body: "The URL has changed, or this screen is not available yet.",
    home: "Back to home",
  },
);

export function NotFound() {
  const text = useText(TEXT);
  return (
    <Empty title={text.title}>
      <p>{text.body}</p>
      <p>
        <Link className="button" to="/">
          {text.home}
        </Link>
      </p>
    </Empty>
  );
}
