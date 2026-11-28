import { describe, expect, it } from "vitest";
import { jobNoun, latestGlossaryJob, latestReviewJob, type Job } from "@/lib/jobs";
import { job } from "@/components/project/fixtures";

const jobs = [
  job({ id: 3, type: "glossary" }),
  job({ id: 2, type: "translate" }),
  job({ id: 1, type: "glossary" }),
] as unknown as Job[];

describe("glossary jobs", () => {
  it("jobNoun names the suggestions", () => {
    expect(jobNoun({ type: "glossary" })).toBe("Glossary suggestions");
  });

  it("latestReviewJob skips a glossary job", () => {
    expect(latestReviewJob(jobs)?.id).toBe(2);
    expect(latestReviewJob([jobs[0]])).toBeUndefined();
  });

  it("latestGlossaryJob finds the newest one", () => {
    expect(latestGlossaryJob(jobs)?.id).toBe(3);
    expect(latestGlossaryJob([jobs[1]])).toBeUndefined();
    expect(latestGlossaryJob(undefined)).toBeUndefined();
  });
});
