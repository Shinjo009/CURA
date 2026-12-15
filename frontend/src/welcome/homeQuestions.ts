import type { ContextRef } from "../types/chat";
import type { StarterQuestionSet } from "../types/me";
import type { Finding } from "../types/unifiedHealth";
import { QUESTIONS_WITH_REPORTS, QUESTIONS_WITHOUT_REPORTS } from "./greetings";

export type LandingQuestion = {
  text: string;
  contextRef?: ContextRef;
};

function findingQuestion(findings: Finding[]): string | null {
  const finding = findings.find((item) => item.name && item.name.trim().split(/\s+/).length <= 5);
  if (!finding) return null;
  const name = finding.name.trim();
  return `What does my ${name.charAt(0).toLowerCase()}${name.slice(1)} result mean?`;
}

export function homeQuestions(reportsKnown: boolean, hasReports: boolean, findings: Finding[]): string[] {
  if (!reportsKnown || !hasReports) return QUESTIONS_WITHOUT_REPORTS.slice(0, 4);
  const personal = findingQuestion(findings);
  return [...QUESTIONS_WITH_REPORTS, ...(personal ? [personal] : [])].slice(0, 4);
}

export function landingQuestions(
  starters: StarterQuestionSet | undefined,
  reportsKnown: boolean,
  hasReports: boolean,
  findings: Finding[],
): LandingQuestion[] {
  if (!reportsKnown) return [];
  const personal = (starters?.personal || [])
    .map((item) => ({
      text: item.text,
      contextRef: item.context_ref as ContextRef | undefined,
    }))
    .filter((item) => item.text);
  if (personal.length) return personal.slice(0, 4);
  // Reports exist but the personal set is not ready. Do not flash a generic list.
  if (hasReports) return [];
  const general = (starters?.general || [])
    .map((item) => ({ text: item.text }))
    .filter((item) => item.text);
  if (general.length) return general.slice(0, 4);
  return homeQuestions(false, false, findings).map((text) => ({ text }));
}
