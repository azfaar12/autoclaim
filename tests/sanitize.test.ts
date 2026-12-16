import { describe, expect, it } from "vitest";
import { sanitize } from "../lib/agent/sanitize";
import { mapError } from "../lib/agent/errors";
import { DataError } from "../lib/store/types";

const values: any = { v_1: { id: "v_1", value: 3.4, display: "3.4%" }, v_2: { id: "v_2", value: -5.8, display: "-5.8%" }, v_3: { id: "v_3", value: 1.5e9, display: "1.50 billion" } };

describe("sanitize", () => {
  it("keeps tokens and years, parses followups", () => {
    const s = sanitize("India grew {{v:v_1}} in 2021 across 8 countries.\nFOLLOWUPS: Add Nepal | Only from 2020", values);
    expect(s.content).toBe("India grew {{v:v_1}} in 2021 across 8 countries.");
    expect(s.followups).toEqual(["Add Nepal", "Only from 2020"]);
    expect(s.violations).toEqual([]);
  });
  it("removes ungrounded figures and logs them", () => {
    const s = sanitize("Inflation hit 12.7% last year, growth {{v:v_1}}.", values);
    expect(s.content).toContain("[figure removed]");
    expect(s.violations).toHaveLength(1);
  });
  it("relinks an exact echo and drops duplicates after a token", () => {
    expect(sanitize("It was 3.4% overall.", values).content).toBe("It was {{v:v_1}} overall.");
    expect(sanitize("It was {{v:v_1}} (3.4%) overall.", values).content).toBe("It was {{v:v_1}} () overall.");
  });
  it("tolerates {{v_1}} and a unit echoed after a chip", () => {
    expect(sanitize("Rate {{v_1}} % of GDP and {{ v:v_2 }}.", values).content).toBe("Rate {{v:v_1}} of GDP and {{v:v_2}}.");
  });
  it("drops a stray sign or narrow-space unit around a chip", () => {
    expect(sanitize("fell to \u2011{{v:v_2}} \u202f% in 2020", values).content).toBe("fell to {{v:v_2}} in 2020");
  });
  it("keeps a year followed by a space and a bracket", () => {
    expect(sanitize("in 2021 ({{v:v_1}} vs {{v:v_2}}), 2022 ({{v:v_1}})", values).content).toBe("in 2021 ({{v:v_1}} vs {{v:v_2}}), 2022 ({{v:v_1}})");
  });
  it("keeps hyphenated terms like COVID-19", () => {
    expect(sanitize("after the COVID\u201119 shock and COVID-19", values).content).toBe("after the COVID\u201119 shock and COVID-19");
  });
  it("drops unknown value ids", () => {
    const s = sanitize("Value {{v:v_99}} here", values);
    expect(s.violations[0]).toMatch(/unknown/);
  });
  it("handles scaled units", () => {
    expect(sanitize("Population is 1.50 billion.", values).content).toBe("Population is {{v:v_3}}.");
  });
});

describe("mapError", () => {
  it("maps 429 with retry-after", () => {
    const m = mapError({ status: 429, headers: { "retry-after": "22" }, message: "secret key gsk_abc" });
    expect(m).toEqual({ kind: "rate_limit", message: expect.not.stringContaining("gsk_"), retry_after: 22 });
  });
  it("maps data and provider errors without leaking text", () => {
    expect(mapError(new DataError("x")).kind).toBe("data");
    const p = mapError(new Error("fetch failed key=gsk_123"));
    expect(p.kind).toBe("provider");
    expect(p.message).not.toMatch(/gsk_/);
  });
});
