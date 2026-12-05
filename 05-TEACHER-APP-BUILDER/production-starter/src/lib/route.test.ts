import { describe, expect, it } from "vitest";
import { parseRoute } from "./route";
import { listLessons, submitHomework } from "./data";

describe("parseRoute", () => {
  it("reads the main routes", () => {
    expect(parseRoute("")).toEqual({ name: "courses" });
    expect(parseRoute("#/")).toEqual({ name: "courses" });
    expect(parseRoute("#/course/c1")).toEqual({ name: "course", id: "c1" });
    expect(parseRoute("#/lesson/l2")).toEqual({ name: "lesson", id: "l2" });
  });
  it("returns not-found for unknown routes", () => {
    expect(parseRoute("#/nope/1")).toEqual({ name: "not-found" });
    expect(parseRoute("#/course/c1/extra")).toEqual({ name: "not-found" });
  });
});

describe("demo data", () => {
  it("orders lessons by position", async () => {
    const lessons = await listLessons("c1");
    expect(lessons.map((l) => l.position)).toEqual([1, 2, 3]);
  });
  it("rejects an empty homework answer", async () => {
    await expect(submitHomework("l2", "   ")).rejects.toThrow("Напишіть відповідь");
  });
  it("stores a demo submission", async () => {
    const s = await submitHomework("l2", "Моя відповідь");
    expect(s.status).toBe("submitted");
  });
});
