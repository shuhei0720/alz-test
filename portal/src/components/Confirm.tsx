// 確かめの窓。押す前に、何が起きるかを読んでもらう。
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { ApiError } from "../api";
import { defineText, useText } from "../i18n";

const TEXT = defineText(
  { busy: "送っています", failed: "できませんでした。", cancel: "やめる" },
  { busy: "Sending", failed: "Could not do this.", cancel: "Cancel" },
);

export function Confirm({
  title,
  children,
  submit,
  busyLabel,
  danger = false,
  ready = true,
  onSubmit,
  onClose,
}: {
  title: string;
  children: ReactNode;
  /** 進めるボタンの文言。 */
  submit: string;
  busyLabel?: string;
  danger?: boolean;
  /** 進めてよいか（確かめの入力が合っているか、など）。 */
  ready?: boolean;
  /** 進める。失敗したら、理由を窓の中に出す。うまくいったら、呼んだ側が窓を閉じる。 */
  onSubmit: () => Promise<void>;
  onClose: () => void;
}) {
  const text = useText(TEXT);
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => dialog.current?.showModal(), []);

  const start = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await onSubmit();
    } catch (failure) {
      const problems = failure instanceof ApiError ? failure.problems : [];
      setError(
        problems.map((problem) => problem.message).join(" / ") ||
          (failure instanceof Error ? failure.message : text.failed),
      );
      setBusy(false);
    }
  };

  return (
    <dialog
      ref={dialog}
      className="dialog"
      aria-labelledby="confirm-title"
      // 送っている間は、閉じない（Esc でも）。閉じても止まらないので、やめたように見えてしまう。
      onCancel={(event) => busy && event.preventDefault()}
      onClose={onClose}
    >
      <form onSubmit={start}>
        <h3 className="dialog__title" id="confirm-title">
          {title}
        </h3>
        <div className="dialog__body">{children}</div>
        {error && (
          <p role="alert" className="dialog__error">
            {error}
          </p>
        )}
        <p className="dialog__actions">
          <button
            type="submit"
            className={danger ? "button button--danger" : "button"}
            disabled={busy || !ready}
          >
            {busy ? (busyLabel ?? text.busy) : submit}
          </button>
          <button type="button" className="button button--ghost" disabled={busy} onClick={onClose}>
            {text.cancel}
          </button>
        </p>
      </form>
    </dialog>
  );
}
