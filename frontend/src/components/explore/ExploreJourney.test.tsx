import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ExploreJourney } from "./ExploreJourney";
import type { HealthView } from "../../lib/api";

const view = {
  state: "ready",
  snapshot_version: "2.3",
  overview: {
    categories: [{ id: "liver_health", name: "Liver", description: "How your liver works.", measured: { total: 1 }, risks: { assessed: 1 }, status: "worth_attention", status_label: "Worth a look" }],
    provenance: { blood_report_date: "2026-08-21" },
  },
  categories: {
    liver_health: {
      id: "liver_health",
      name: "Liver",
      about: "Your liver processes food.",
      findings: [
        { id: "alt", source_type: "measured", name: "ALT", value: 48, unit: "U/L", status: "above_range", status_label: "Above range", reference_low: 0, reference_high: 40, education: { name: "ALT", what_it_is: "An enzyme in liver cells.", body: "Liver cells contain ALT.", content_source: "medical_knowledge_v2.3" } },
        { id: "risk:nafld", source_type: "predicted_risk", name: "Fatty liver", status: "risk_healthy", status_label: "Healthy predicted risk", classification: "Healthy", score: 8, education: { name: "Fatty Liver", what_it_is: "Fatty liver is a condition in which too much fat builds up inside your liver.", content_source: "medical_knowledge_v2.3", bio_ai_expanded: { definition_question: "What is fatty liver?", short_description: "Fatty liver is a condition in which too much fat builds up inside your liver.", risk_heading: "What does my risk mean?", risk_band_text: "Your Bio-AI score is in the lower-risk group for fatty liver. This does not rule out a health problem.", risk_meaning: ["Too much fat can build up inside your liver."], influence_heading: "What can influence this risk?", influencing_factors: ["High levels of sugar in the blood"], influencing_factors_note: "These are common factors that can affect your health. We do not know which of these affected your Bio-AI score.", diagnosis_question: "Does this mean I have fatty liver?", clinical_limitations: ["Not necessarily. This score cannot tell if fat has built up in your liver."], shared_note: "Bio-AI gives you a risk score, not a diagnosis." } } },
      ],
    },
  },
  findings: {},
  related_keys: {},
  suggested_questions: { liver_health: ["What do my liver results show?"] },
} as unknown as HealthView;
view.findings = Object.fromEntries((view.categories.liver_health.findings ?? []).map((item) => [item.id, item]));

describe("ExploreJourney", () => {
  it("opens a category and a biomarker from the cached view", () => {
    const onPlace = vi.fn();
    const { rerender } = render(
      <ExploreJourney view={view} loading={false} error={false} name="Alex" place="home" categoryId={null} findingId={null} onPlace={onPlace} onAsk={vi.fn()} />,
    );
    expect(screen.getByRole("heading", { name: "Hello, Alex" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Explore my health" }));
    expect(onPlace).toHaveBeenCalledWith("overview");
    rerender(<ExploreJourney view={view} loading={false} error={false} name="Alex" place="overview" categoryId={null} findingId={null} onPlace={onPlace} onAsk={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /Liver/ }));
    expect(onPlace).toHaveBeenCalledWith("category", "liver_health");
    rerender(<ExploreJourney view={view} loading={false} error={false} name="Alex" place="category" categoryId="liver_health" findingId={null} onPlace={onPlace} onAsk={vi.fn()} />);
    expect(screen.getByText("Above range")).toBeTruthy();
    expect(screen.getByText("8 · Healthy")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Fatty liver/ }));
    expect(screen.getByRole("heading", { name: "What is Fatty Liver?" })).toBeTruthy();
    expect(screen.getByText(/lower-risk group for fatty liver/)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Why it matters" })).toBeNull();
    expect(screen.queryByText(/Your assessment indicates/)).toBeNull();
    expect(screen.queryByText(/do not directly measure this assessment/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /ALT/ }));
    rerender(<ExploreJourney view={view} loading={false} error={false} name="Alex" place="marker" categoryId="liver_health" findingId="alt" onPlace={onPlace} onAsk={vi.fn()} />);
    expect(screen.getByText("Liver cells contain ALT.")).toBeTruthy();
    expect(screen.getByText(/range on your report: 0 to 40/)).toBeTruthy();
  });

  it("sends the visible metabolic-age snapshot and report identity", () => {
    const onAsk = vi.fn();
    const metabolicView = {
      ...view,
      snapshot_version: "snapshot-42",
      metabolic_age_insight: {
        actual_age_years: 31,
        metabolic_age_years: 35,
        difference_years: 4,
        direction: "higher",
        comparison: "Your metabolic age is estimated to be 4 years above your actual age.",
        assessed_on: "2026-08-25",
      },
      findings: {
        ...view.findings,
        "risk:nafld": {
          ...view.findings["risk:nafld"],
          measured_on: "2026-08-25",
          report_id: "bio-report-7",
        },
      },
    } as unknown as HealthView;

    render(
      <ExploreJourney view={metabolicView} loading={false} error={false} name="Alex" place="overview" categoryId={null} findingId={null} onPlace={vi.fn()} onAsk={onAsk} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /What's behind my metabolic age/i }));
    expect(onAsk).toHaveBeenCalledWith(
      "What does my metabolic age say about my health?",
      expect.objectContaining({ report_id: "bio-report-7", snapshot_version: "snapshot-42" }),
    );
  });
});
