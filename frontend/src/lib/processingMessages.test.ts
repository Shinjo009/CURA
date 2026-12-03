import { describe, expect, it } from "vitest";
import { processingCopy, processingTopic, uiStageFor, type ProcessingEvent } from "../lib/processingMessages";

describe("processing messages", () => {
  it("maps blood fetch to a friendly sentence", () => {
    const event: ProcessingEvent = {
      stage: "FETCHING_BLOOD_DATA",
      message_key: "blood.fetch",
      family: "blood",
    };
    expect(processingCopy(event)).toBe("Reading your latest results…");
    expect(uiStageFor(event.stage)).toBe("blood");
  });

  it("does not restart follow-ups with understanding your question", () => {
    const event: ProcessingEvent = {
      stage: "PLANNING",
      message_key: "followup.context",
      family: "followup",
      follow_up: true,
    };
    expect(processingCopy(event)).toBe("Keeping the previous context in mind…");
    expect(processingCopy(event)).not.toMatch(/Understanding your question/);
  });

  it("keeps document copy free of implementation details", () => {
    const event: ProcessingEvent = {
      stage: "READING_DOCUMENT",
      message_key: "document.read",
      family: "document",
    };
    expect(processingCopy(event).toLowerCase()).not.toContain("pageindex");
  });

  it("uses a known health area in the planning line without claiming a result was read", () => {
    const topic = processingTopic({ type: "bio_ai_report", category_id: "heart_circulation" });
    expect(topic).toBe("heart health");
    const event: ProcessingEvent = { stage: "PLANNING", message_key: "planning", family: "personal", topic };
    expect(processingCopy(event)).toBe("Understanding your heart health.");
    expect(processingCopy({ stage: "FETCHING_BLOOD_DATA", message_key: "blood.fetch", family: "blood" })).toBe("Reading your latest results…");
  });

  it("names eating habits only from the question, not a report read", () => {
    expect(processingTopic(undefined, "How can I eat better?")).toBe("eating habits");
    expect(processingTopic({ type: "uploaded_document", document_id: "d1" }, "How can I eat better?")).toBeUndefined();
  });
});
