import { useState } from "react";
import type { ContextRef } from "../types/chat";
import type { ChatMessage } from "../hooks/useCuraChat";
import { EscalationNote, FollowUpChips, Recommendations } from "./messages/MessageExtras";
import { MessageActions, type FeedbackRating } from "./messages/MessageActions";
import { SourceViewer } from "./SourceViewer";
import { groupEvidence } from "../lib/sources";
import { mergeSuggestions, readInsights } from "../lib/companion";
import { InsightNote } from "./messages/InsightNote";
import { MarkdownAnswer } from "./messages/MarkdownAnswer";
import { SemanticBlocks } from "./messages/SemanticAnswer";
import { PresentedAnswer } from "./messages/PresentedAnswer";
import { RiskExplanationView } from "./risk/RiskExplanationView";
import { PreviewAnswer } from "./messages/PreviewAnswer";
import { ProvenanceLine } from "./messages/ProvenanceLine";
import { TestingOptionCard } from "./messages/TestingOptionCard";
import { UserQuestionActions, UserQuestionEditor } from "./messages/UserQuestion";
import { StreamingExperience } from "./messages/StreamingExperience";
import { t } from "../i18n";
import { ProgressStepper } from "./ProgressStepper";
import type { ProcessingEvent } from "../lib/processingMessages";

function assistantContextLabel(type?: string | null, streaming = false): string {
  if (streaming) return "Building your answer";
  if (type === "personal_health") return "Using your health context";
  if (type === "medical_reference") return "Medical reference";
  return "Health guidance";
}

function AssistantIdentity({ label, busy = false }: { label: string; busy?: boolean }) {
  return (
    <header className="assistant-identity" aria-label={`CURA · ${label}`}>
      <span className="assistant-mark" aria-hidden="true">C</span>
      <span className="assistant-name">{t("ui.MessageList.cura", "CURA")}</span>
      <span className="assistant-context">{label}</span>
      {busy ? <span className="assistant-live-dot" aria-hidden="true" /> : null}
    </header>
  );
}

// A topic title with no cards under it (a general answer such as "Vitamin D") reads best above the answer.
function topHeadline(presentation?: { headline?: string | null; findings?: unknown[]; themes?: unknown[]; mode?: string } | null): string | null {
  if (!presentation?.headline) return null;
  const hasCards = (presentation.findings?.length || 0) > 0 || (presentation.themes?.length || 0) > 0;
  if (hasCards || presentation.mode === "SINGLE_VALUE") return null;
  return presentation.headline;
}

export function MessageList({
  messages,
  onFollowUp,
  onAskContext: _onAskContext,
  onFeedback,
  onMessageFeedback,
  onRegenerate,
  onEditQuestion,
  editingDisabled = false,
  processingEvents = [],
}: {
  messages: ChatMessage[];
  onFollowUp: (value: string) => void;
  onAskContext: (value: string, contextRef: ContextRef) => void;
  onFeedback?: (rating: FeedbackRating, comment?: string) => void | Promise<void>;
  onMessageFeedback?: (index: number, rating: FeedbackRating, comment?: string) => void | Promise<void>;
  onRegenerate?: (index: number) => void;
  onEditQuestion?: (index: number, text: string) => void;
  editingDisabled?: boolean;
  processingEvents?: ProcessingEvent[];
}) {
  const [editingIndex, setEditingIndex] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [sourcesIndex, setSourcesIndex] = useState<number | null>(null);
  const sourceGroups = sourcesIndex != null ? groupEvidence(messages[sourcesIndex]?.evidence) : [];

  function startEdit(index: number, content: string) {
    setEditingIndex(index);
    setDraft(content);
  }

  function saveEdit() {
    if (editingIndex == null) return;
    const text = draft.trim();
    if (!text) return;
    onEditQuestion?.(editingIndex, text);
    setEditingIndex(null);
    setDraft("");
  }

  return (
    <div className="messages">
      {messages.map((m, i) => {
        // An assistant placeholder stays empty until the answer arrives; the progress stepper covers that
        // wait. If Cura already sent the values being asked about, show them meanwhile.
        const waiting = m.role === "assistant" && i === messages.length - 1 && processingEvents.length > 0 && !m.content;
        if (m.role === "assistant" && !m.content && !m.presentation && !(m.experienceBlocks && m.experienceBlocks.length > 0)) {
          if (!waiting && !(m.preview && m.preview.length > 0)) return null;
          return (
            <article key={i} className="assistant pending" aria-busy="true">
              <AssistantIdentity label="Reading your health context" busy />
              {waiting ? <ProgressStepper events={processingEvents} /> : null}
              {m.preview && m.preview.length > 0 ? <PreviewAnswer findings={m.preview} /> : null}
            </article>
          );
        }
        return (
          <article key={i} className={m.role}>
            {m.role === "assistant" ? (
              <AssistantIdentity
                label={isPlain(m) ? "CURA" : assistantContextLabel(m.provenance?.type, Boolean(m.experienceBlocks?.length && !m.presentation))}
                busy={Boolean(m.experienceBlocks?.length && !m.presentation && !m.content?.trim())}
              />
            ) : null}
            {m.role === "user" && editingIndex === i ? (
              <UserQuestionEditor
                draft={draft}
                onDraftChange={setDraft}
                onSave={saveEdit}
                onCancel={() => setEditingIndex(null)}
              />
            ) : m.role === "assistant" ? (
              <>
                {i === messages.length - 1 && m.content && processingEvents.length > 0 ? (
                  <p className="analyzed-pill">Analyzed blood report & Bio-AI</p>
                ) : null}
              <>
                {topHeadline(m.presentation) ? <h3 className="answer-headline">{topHeadline(m.presentation)}</h3> : null}
                {m.presentation?.risk_explanation ? <RiskExplanationView data={m.presentation.risk_explanation} onAsk={onFollowUp} /> : <MarkdownAnswer content={m.content} findings={m.presentation?.findings || []} />}
                {m.semantic?.blocks?.length ? <SemanticBlocks blocks={m.semantic.blocks} answer={m.content} /> : null}
                {m.presentation ? (
                  <PresentedAnswer
                    presentation={m.presentation}
                    fallback={m.content}
                    testingOption={m.testingOption || m.presentation.testing_option}
                    hideProse
                    hideHeadline={Boolean(topHeadline(m.presentation))}
                  />
                ) : null}
                {!m.presentation && !m.content?.trim() && m.experienceBlocks?.length ? <StreamingExperience blocks={m.experienceBlocks} /> : null}
              </>
              </>
            ) : (
              <p>{m.content}</p>
            )}
            {m.role === "user" && editingIndex !== i && onEditQuestion && (
              <UserQuestionActions disabled={editingDisabled} onEdit={() => startEdit(i, m.content)} />
            )}
            {m.role === "assistant" && m.presentation && !(m.testingOption || m.presentation.testing_option) ? (
              // One proactive element per turn: a testing card already is that element.
              <InsightNote insights={readInsights(m.presentation.proactive_insights, 1)} />
            ) : null}
            {m.testingOption && !m.presentation ? <TestingOptionCard option={m.testingOption} /> : null}
            {m.recommendations && <Recommendations items={m.recommendations} />}
            {m.meta?.escalation && <EscalationNote escalation={m.meta.escalation} contacts={m.meta.emergency_contacts} />}
            {m.role === "assistant" && groupEvidence(m.evidence).length === 0 && (
              // One sources control per answer: the message actions already offer it when evidence exists.
              <ProvenanceLine
                provenance={m.provenance}
                findings={
                  m.presentation?.findings && m.presentation.findings.length > 0
                    ? m.presentation.findings
                    : m.presentation?.raw_findings
                }
              />
            )}
            {m.role === "assistant" && m.content && (
              <MessageActions
                text={m.content}
                disabled={editingDisabled}
                onRegenerate={onRegenerate ? () => onRegenerate(i) : undefined}
                onFeedback={(rating, comment) => {
                  if (onMessageFeedback) return onMessageFeedback(i, rating, comment);
                  return onFeedback?.(rating, comment);
                }}
                sourceCount={groupEvidence(m.evidence).length}
                onViewSources={() => setSourcesIndex(i)}
              />
            )}
            {m.role === "assistant" && chipsAllowed(m) ? (
              // Plain mode: only the model's own conversation-specific suggestions (0-3).
              <FollowUpChips
                items={mergeSuggestions(m.followUps || [], m.presentation?.suggestion_chips || [])}
                onPick={onFollowUp}
              />
            ) : null}
          </article>
        );
      })}
      <SourceViewer
        groups={sourceGroups}
        open={sourcesIndex != null && sourceGroups.length > 0}
        onOpenChange={(open) => {
          if (!open) setSourcesIndex(null);
        }}
      />
    </div>
  );
}

/** Plain response mode (CURA_RESPONSE_MODE=plain): render the answer as ordinary chat text. */
function chipsAllowed(m: ChatMessage): boolean {
  const flags = (m.meta?.safety_flags || []).join(" ");
  if (/out_of_scope|prompt_injection|medication/.test(flags)) return false;
  if (m.meta?.intent === "safety_block" || m.meta?.status === "safety_block") return false;
  return true;
}

export function isPlain(m: { role: string; meta?: { response_mode?: string | null } | null }): boolean {
  return m.role === "assistant" && (m.meta?.response_mode === "plain" || m.meta?.response_mode === "semantic");
}

export function isSemantic(m: { role: string; meta?: { response_mode?: string | null } | null }): boolean {
  return m.role === "assistant" && m.meta?.response_mode === "semantic";
}
