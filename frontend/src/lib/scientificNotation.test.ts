import { describe, expect, it } from "vitest";
import { formatScientificNotation } from "./scientificNotation";

describe("formatScientificNotation", () => {
  it("converts caret exponents", () => {
    expect(formatScientificNotation("10^2")).toBe("10²");
    expect(formatScientificNotation("10^12")).toBe("10¹²");
    expect(formatScientificNotation("10^-3")).toBe("10⁻³");
    expect(formatScientificNotation("kg/m^2")).toBe("kg/m²");
  });

  it("leaves urls alone", () => {
    expect(formatScientificNotation("https://example.com/10^2")).toContain("10^2");
  });
});
