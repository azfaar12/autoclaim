import { describe, expect, it } from "vitest";
import { safeHttps } from "@/lib/investigator";

describe("safeHttps", () => {
  it("keeps plain https links", () => expect(safeHttps("https://www.sec.gov/Archives/x.htm")).toBe("https://www.sec.gov/Archives/x.htm"));
  it.each(["javascript:alert(1)", "data:text/html,<script>1</script>", "http://example.com", "//example.com", "not a url", "", null, undefined])("drops %s", (u) => expect(safeHttps(u as string)).toBeUndefined());
});
