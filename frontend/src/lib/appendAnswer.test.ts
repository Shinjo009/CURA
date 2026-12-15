import { describe, expect, it } from "vitest";
import { finalizeVisibleAnswer } from "./appendAnswer";

describe("finalizeVisibleAnswer", () => {
  it("keeps an empty screen empty until the validated answer arrives", () => {
    expect(finalizeVisibleAnswer("", "An X-ray is more useful after a fall.")).toBe(
      "An X-ray is more useful after a fall."
    );
  });

  it("appends only the unseen tail", () => {
    expect(finalizeVisibleAnswer("An X-ray is ", "An X-ray is more useful after a fall.")).toBe(
      "An X-ray is more useful after a fall."
    );
  });

  it("does not replace text that is already on screen", () => {
    const shown = "A goitre is an enlargement of the thyroid gland.";
    expect(finalizeVisibleAnswer(shown, "Yes. You have a thyroid disease.")).toBe(shown);
  });
});
