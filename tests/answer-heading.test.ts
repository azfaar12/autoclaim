import { describe, expect, it } from "vitest";
import { splitAnswer } from "../lib/investigator";

describe("splitAnswer", () => {
  it("keeps only the first sentence as the heading", () => {
    const r = splitAnswer("Ford sold 1,995,912 vehicles in the U.S. in 2023, +7.1% versus 2022. F-Series trucks were up 14.8% through Q4 2023.");
    expect(r.heading).toBe("Ford sold 1,995,912 vehicles in the U.S. in 2023, +7.1% versus 2022.");
    expect(r.body).toBe("F-Series trucks were up 14.8% through Q4 2023.");
  });
  it("does not stop at a bare Yes", () => {
    expect(splitAnswer("Yes. GM's U.S. deliveries fell from Q2 to Q3 2025. Ford's fell too.").heading).toBe("Yes. GM's U.S. deliveries fell from Q2 to Q3 2025.");
  });
  it("breaks a very long first sentence at its colon", () => {
    const r = splitAnswer("Estimate, not a measured figure: if the recent trend fades, Ford's U.S. sales would be roughly 2,001,204 vehicles over Q4 2026 to Q3 2027 (range 1,678,403 to 2,324,005).");
    expect(r.heading).toBe("Estimate, not a measured figure");
    expect(r.body.startsWith("If the recent trend fades")).toBe(true);
  });
  it("leaves a single sentence alone", () => {
    expect(splitAnswer("The data for this question is not available in the loaded documents.")).toEqual({ heading: "The data for this question is not available in the loaded documents.", body: "" });
  });
});
