import { useState } from "react";
import { t } from "../../i18n";

export type FeedbackRating = "up" | "down";

/** Feedback, and sources when the answer has them. */
export function MessageActions({
  text,
  onFeedback,
  onRegenerate,
  sourceCount = 0,
  onViewSources,
  disabled,
}: {
  text?: string;
  onFeedback: (rating: FeedbackRating, comment?: string) => void | Promise<void>;
  onRegenerate?: () => void;
  sourceCount?: number;
  onViewSources?: () => void;
  onDoctorSummary?: () => void;
  disabled?: boolean;
}) {
  const [rated, setRated] = useState<FeedbackRating | null>(null);
  const [askingReason, setAskingReason] = useState(false);
  const [reason, setReason] = useState("");
  const [saveError, setSaveError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  function persist(rating: FeedbackRating | "report", comment?: string) {
    setSaveError(null);
    const mark = () => setRated(rating === "report" ? "down" : rating);
    let result: void | Promise<void>;
    try {
      result = onFeedback(rating === "report" ? "down" : rating, comment);
    } catch {
      setSaveError("Feedback was not saved.");
      return;
    }
    if (result && typeof result.then === "function") {
      void result.then(mark).catch(() => setSaveError("Feedback was not saved."));
      return;
    }
    mark();
  }

  function rate(rating: FeedbackRating) {
    if (rating === "down") {
      setAskingReason(true);
      return;
    }
    persist("up");
  }

  function sendDown(withReason: boolean) {
    setAskingReason(false);
    persist("down", withReason && reason.trim() ? reason.trim() : undefined);
  }

  async function copyAnswer() {
    const value = text || "";
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
    } catch {
      setSaveError("Could not copy that answer.");
    }
  }

  return (
    <div className="message-actions">
      <div className="message-actions-row">
        {sourceCount > 0 && onViewSources ? (
          <button type="button" className="text-button" onClick={onViewSources}>
            View sources ({sourceCount})
          </button>
        ) : null}
        <button type="button" className="text-button" onClick={() => void copyAnswer()}>
          {copied ? "Copied" : "Copy"}
        </button>
        {onRegenerate ? (
          <button type="button" className="text-button" onClick={onRegenerate} disabled={disabled}>
            Regenerate
          </button>
        ) : null}
        <button
          type="button"
          className="text-button"
          onClick={() => persist("report", "Reported as incorrect or incomplete")}
        >
          Report
        </button>
        <span className="message-actions-spacer" />
        {rated ? (
          <span className="muted" role="status">
            Thanks for the feedback
          </span>
        ) : (
          <span className="feedback-actions">
            <span className="muted">{t("ui.MessageActions.was_this_helpful", "Was this helpful?")}</span>
            <button type="button" className="text-button" aria-label={t("ui.MessageActions.helpful", "Helpful")} onClick={() => rate("up")}>
              👍
            </button>
            <button type="button" className="text-button" aria-label={t("ui.MessageActions.not_helpful", "Not helpful")} onClick={() => rate("down")}>
              👎
            </button>
          </span>
        )}
      </div>
      {askingReason ? (
        <form
          className="feedback-reason"
          onSubmit={(event) => {
            event.preventDefault();
            sendDown(true);
          }}
        >
          <input
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder={t("ui.MessageActions.what_was_wrong_or_missing_optional", "What was wrong or missing? (optional)")}
            aria-label={t("ui.MessageActions.what_was_wrong_or_missing", "What was wrong or missing?")}
            autoFocus
          />
          <button type="submit">{t("ui.MessageActions.send", "Send")}</button>
          <button type="button" className="text-button" onClick={() => sendDown(false)}>
            Skip
          </button>
        </form>
      ) : null}
      {saveError ? (
        <p className="error" role="alert">
          {saveError}
        </p>
      ) : null}
    </div>
  );
}
