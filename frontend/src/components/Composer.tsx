import { FormEvent, useEffect, useRef, useState, type ChangeEvent, type RefObject } from "react";
import { useDocumentUpload, type DocumentUploader, type UploadChip } from "../hooks/useDocumentUpload";
import { useSpeechInput } from "../hooks/useSpeechInput";
import { transcribeVoice } from "../lib/api";
import { t } from "../i18n";

type Props = {
  disabled: boolean;
  onSend: (value: string, documentIds?: string[]) => void;
  /** Text of a message that failed to send; put back in the box if the person has typed nothing new. */
  restoreText?: string;
  inputRef?: RefObject<HTMLInputElement>;
  conversationId?: string | null;
  onUploaded?: () => void;
  /** Shared uploader (e.g. with a page-wide drop zone). The composer uses its own when absent. */
  uploader?: DocumentUploader;
  /** Opens the extracted-values review for an uploaded document. */
  onReview?: (documentId: string) => void;
  /** False when the server has no speech-to-text configured: the microphone is not offered. */
  voiceEnabled?: boolean;
  placeholder?: string;
  /** Present while an answer is being generated. Stops this request and does not send it again. */
  onStop?: () => void;
};

export function Composer({
  disabled,
  onSend,
  restoreText,
  inputRef,
  conversationId = null,
  onUploaded,
  uploader: sharedUploader,
  onReview,
  voiceEnabled = true,
  placeholder,
  onStop,
}: Props) {
  const ownUploader = useDocumentUpload(conversationId, onUploaded);
  const uploader = sharedUploader ?? ownUploader;
  const chip = uploader.chip;
  const [value, setValue] = useState("");
  useEffect(() => {
    if (restoreText) setValue((current) => (current.trim() ? current : restoreText));
  }, [restoreText]);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const spokenRef = useRef("");
  const fileRef = useRef<HTMLInputElement | null>(null);
  const speech = useSpeechInput({
    onInterim: (text) => setValue(`${spokenRef.current} ${text}`.trim()),
    onFinal: (text) => {
      spokenRef.current = `${spokenRef.current} ${text}`.trim();
      setValue(spokenRef.current);
    },
    transcribe: async (blob) => (await transcribeVoice(blob)).transcript || "",
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    const text = value.trim();
    if (!text) return;
    const ids = chip?.status === "uploaded" && chip.document ? [chip.document.document_id] : [];
    onSend(text, ids);
    setValue("");
  }

  function chipSub(chip: UploadChip): string {
    const ex = chip.document?.extraction_status;
    if (chip.status === "uploading") return "Uploading…";
    if (chip.status === "failed") return chip.error ? `${chip.error} ` : "Upload failed — ";
    if (ex === "processing" || ex === "not_started") return "Processing…";
    if (chip.document?.structured_facts_ready && chip.document.pageindex_status === "BUILDING") {
      return "Measurements ready";
    }
    if (ex === "completed") return "Ready";
    if (ex === "failed") return "Could not read";
    return "Uploaded";
  }

  function onPickFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    void uploader.upload(file);
  }

  function toggleVoice() {
    setVoiceError(null);
    if (speech.listening) {
      speech.stop();
      return;
    }
    spokenRef.current = value.trim();
    void speech.start();
  }

  return (
    <form className="composer" onSubmit={submit}>
      <input
        ref={fileRef}
        type="file"
        accept="application/pdf,.pdf"
        hidden
        onChange={onPickFile}
      />
      <button
        type="button"
        className="attach"
        disabled={disabled}
        onClick={() => fileRef.current?.click()}
        aria-label={t("ui.Composer.attach_pdf", "Attach PDF")}
      >
        📎
      </button>
      <input
        id="cura-message-input"
        aria-label={t("composer.aria", "Message Cura")}
        ref={inputRef}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder={
          speech.listening
            ? t("composer.listening", "Listening…")
            : placeholder || t("composer.placeholder", "What's on your mind today?")
        }
        disabled={disabled}
      />
      {speech.listening ? (
        <span className="visually-hidden" role="status">
          Listening. Press Stop when you're done, then Send.
        </span>
      ) : null}
      {voiceEnabled ? (
      <button
        type="button"
        className={speech.listening ? "mic recording" : "mic"}
        disabled={disabled}
        onClick={toggleVoice}
        aria-label={speech.listening ? "Stop voice input" : "Start voice input"}
        data-voice-engine="on-device"
      >
        {speech.listening ? "Stop" : "🎙"}
      </button>
      ) : null}
      {onStop ? (
        <button type="button" onClick={onStop}>
          Stop
        </button>
      ) : (
        <button type="submit" disabled={disabled}>
          Send
        </button>
      )}
      {chip && (
        <div className="attach-chip">
          <span>📄 {chip.localName}</span>
          <span className="muted">
            {chipSub(chip)}
          </span>
          {chip.status === "failed" && !chip.error && (
            <button type="button" onClick={uploader.retry}>
              Retry
            </button>
          )}
          {onReview && chip.document && (chip.document.structured_facts_ready || chip.document.extraction_status === "completed") ? (
            <button type="button" onClick={() => onReview(chip.document!.document_id)}>
              Review values
            </button>
          ) : null}
          <button type="button" onClick={uploader.clear} aria-label={t("ui.Composer.remove_attachment", "Remove attachment")}>
            ×
          </button>
        </div>
      )}
      {speech.notice && !speech.error ? <p className="muted voice-note">{speech.notice}</p> : null}
      {(voiceError || speech.error) && <p className="error voice-error">{voiceError || speech.error}</p>}
    </form>
  );
}
