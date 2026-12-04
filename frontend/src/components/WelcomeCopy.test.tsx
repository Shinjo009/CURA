import { describe, expect, it } from "vitest";
import { homeQuestions, landingQuestions } from "../welcome/homeQuestions";
import type { Finding } from "../types/unifiedHealth";

describe("home questions", () => {
  it("uses general questions when reports are not confirmed", () => {
    expect(homeQuestions(false, false, [])).toContain("How does sleep affect my health?");
    expect(homeQuestions(false, false, [])).toHaveLength(4);
  });

  it("adds one question from a real finding and stays within four", () => {
    const finding = { id: "vitamin_d", name: "Vitamin D" } as Finding;
    const questions = homeQuestions(true, true, [finding]);
    expect(questions).toContain("What does my vitamin D result mean?");
    expect(questions).toHaveLength(4);
  });

  it("prefers backend starters over generic home questions", () => {
    const questions = landingQuestions(
      {
        personal: [{ text: "What does my low vitamin B12 mean for my body?", knowledge_scope: "personal", category: "finding" }],
        general: [
          { text: "How can my eating habits support healthy HDL?", knowledge_scope: "personal", category: "lifestyle" },
          { text: "What is Vitamin D and why is it important?", knowledge_scope: "general", category: "general_education" },
          { text: "What does HbA1c measure?", knowledge_scope: "general", category: "general_education" },
        ],
        personal_unavailable: false,
      },
      true,
      true,
      [],
    );
    expect(questions.map((item) => item.text)).toEqual([
      "What does my low vitamin B12 mean for my body?",
      "How can my eating habits support healthy HDL?",
      "What is Vitamin D and why is it important?",
      "What does HbA1c measure?",
    ]);
  });
});
