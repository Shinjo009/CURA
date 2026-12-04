import { GREETINGS, type GreetingId } from "./greetings";

export type GreetingInput = {
  firstName: string | null;
  /** Successful history says whether this member has talked before. Null means the request failed or is still loading. */
  hasConversations: boolean | null;
  /** True only when health data loaded and reports are confirmed present or absent. */
  reportsKnown: boolean;
  hasReports: boolean;
  /** Report ids on the current view that this member has not opened. */
  hasUnexploredReport: boolean;
  /** Previous completed visit, not the current page load. */
  previousVisitAt: string | null;
  now: string;
  /** A CURA conversation updated in the last 7 days. */
  hasRecentConversation: boolean;
};

export type GreetingChoice = {
  id: GreetingId;
  heading: string;
  primary: string;
  supporting: string;
};

function daysBetween(earlier: string, later: string): number | null {
  const a = Date.parse(earlier);
  const b = Date.parse(later);
  if (Number.isNaN(a) || Number.isNaN(b)) return null;
  return (b - a) / 86_400_000;
}

export function selectGreeting(input: GreetingInput): GreetingChoice {
  const name = input.firstName?.trim() || null;
  const firstTime = input.hasConversations === false && input.previousVisitAt == null;
  let id: GreetingId = "returning";
  if (firstTime && input.reportsKnown && input.hasReports) id = "first_with_reports";
  else if (firstTime && input.reportsKnown && !input.hasReports) id = "no_reports";
  else if (!firstTime && input.reportsKnown && input.hasReports && input.hasUnexploredReport) id = "new_report";
  else if (!firstTime && input.previousVisitAt && (daysBetween(input.previousVisitAt, input.now) ?? 0) >= 30) id = "long_absence";
  else if (!firstTime && input.hasRecentConversation) id = "continue_conversation";
  else if (!firstTime && input.reportsKnown && !input.hasReports) id = "no_reports";
  else id = "returning";
  const copy = GREETINGS[id];
  return {
    id,
    heading: copy.heading(name),
    primary: copy.primary,
    supporting: copy.supporting,
  };
}

export function naturalTopic(title: string | null | undefined): string | null {
  const text = (title || "").replace(/\s+/g, " ").trim();
  if (!text || text.length > 80) return null;
  if (/\b(suicid|self-harm|emergency|chest pain|cancer|tumou?r|hiv|pregnan|miscarriage|depress|anxiety|panic|medication|dose|diagnos|symptom|sexual|std|sti|abuse|overdose)\b/i.test(text)) {
    return null;
  }
  if (/[?]/.test(text) || /^(cura conversation|new conversation)$/i.test(text)) return null;
  let stripped = text;
  while (/^(my|your)\s+/i.test(stripped)) stripped = stripped.replace(/^(my|your)\s+/i, "").trim();
  if (!stripped) return null;
  const words = stripped.split(" ");
  if (words.length > 6) return null;
  const phrase = words.every((word) => /^[A-Z]/.test(word))
    ? words.map((word) => word.toLowerCase()).join(" ")
    : stripped.charAt(0).toLowerCase() + stripped.slice(1);
  return `your ${phrase}`;
}

export function hasRecentConversation(
  conversations: Array<{ updated_at: string }>,
  now: string,
): boolean {
  return conversations.some((item) => {
    const age = daysBetween(item.updated_at, now);
    return age != null && age <= 7;
  });
}
