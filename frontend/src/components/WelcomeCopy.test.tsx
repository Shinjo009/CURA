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

  it("shows no chips until reports are known, then only personal starters", () => {
    const starters = {
      personal: [{ text: "What does my low vitamin B12 mean for my body?", knowledge_scope: "personal" as const, category: "finding" }],
      general: [{ text: "What is Vitamin D and why is it important?", knowledge_scope: "general" as const, category: "general_education" }],
      personal_unavailable: false,
    };
    expect(landingQuestions(starters, false, false, [])).toEqual([]);
    expect(landingQuestions(starters, true, true, []).map((item) => item.text)).toEqual([
      "What does my low vitamin B12 mean for my body?",
    ]);
  });

  it("does not show generic chips while reports exist but personal questions are not ready", () => {
    const starters = {
      personal: [],
      general: [{ text: "What is Vitamin D and why is it important?", knowledge_scope: "general" as const, category: "general_education" }],
      personal_unavailable: true,
    };
    expect(landingQuestions(starters, true, true, [])).toEqual([]);
  });
});
