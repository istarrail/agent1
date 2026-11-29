import { describe, expect, it } from "vitest";
import { parseReply } from "./itinerary";

const plan = {
  days: 1,
  people: 2,
  total_cost: 10,
  warning: null,
  itinerary: [
    {
      day: 1,
      activities: [
        {
          type: "lunch",
          position: "面馆",
          start_time: "12:00",
          cost: 10,
          transports: [],
        },
      ],
    },
  ],
};
describe("parseReply", () => {
  it("extracts an itinerary and preserves surrounding text", () => {
    const result = parseReply(
      `出发吧⟦PLAN⟧${JSON.stringify(plan)}⟦/PLAN⟧祝你愉快`,
    );
    expect(result.text).toBe("出发吧祝你愉快");
    expect(result.plans).toEqual([plan]);
    expect(result.broken).toBe(false);
  });
  it("hides incomplete plan streams", () => {
    expect(parseReply('稍等⟦PLAN⟧{"days":', false)).toEqual({
      text: "稍等",
      plans: [],
      broken: false,
    });
    expect(parseReply('稍等⟦PLAN⟧{"days":', true).broken).toBe(true);
  });
  it("does not leak a split sentinel prefix", () =>
    expect(parseReply("回复⟦PL", false).text).toBe("回复"));
  it("rejects structurally invalid data", () =>
    expect(parseReply("⟦PLAN⟧{}⟦/PLAN⟧").broken).toBe(true));

  it.each([
    ["null day", { ...plan, itinerary: [null] }],
    ["object warning", { ...plan, warning: { message: "超出预算" } }],
    ["object activity time", { ...plan, itinerary: [{ day: 1, activities: [
      { ...plan.itinerary[0].activities[0], start_time: { time: "12:00" } },
    ] }] }],
    ["object ride time", { ...plan, itinerary: [{ day: 1, activities: [
      { ...plan.itinerary[0].activities[0], transports: [{ mode: "walk", start_time: {}, cost: 0 }] },
    ] }] }],
  ])("preserves prose and a valid card alongside an invalid card with %s", (_name, invalid) => {
    const result = parseReply(
      `前文⟦PLAN⟧${JSON.stringify(invalid)}⟦/PLAN⟧后文⟦PLAN⟧${JSON.stringify(plan)}⟦/PLAN⟧`,
    );
    expect(result).toEqual({ text: "前文后文", plans: [plan], broken: true });
  });
});
