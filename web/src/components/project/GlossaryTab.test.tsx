import { afterEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { json } from "@/test-utils";
import { POLL_MS } from "@/hooks/useProjects";
import {
  activeJob, bodyOf, callsTo, estimate, glossaryApi, GLOSSARY, job, project, renderPage, translateProject,
} from "./fixtures";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function openTab() {
  await userEvent.click(await screen.findByRole("tab", { name: "Glossary" }));
}

describe("GlossaryTab", () => {
  it("the tab is there only for a translation project", async () => {
    glossaryApi({}, project());
    renderPage();
    await screen.findByRole("tab", { name: "Settings" });
    expect(screen.queryByRole("tab", { name: "Glossary" })).not.toBeInTheDocument();
  });

  it("shows how many terms there are and how many are suggested", async () => {
    glossaryApi();
    renderPage();
    await openTab();
    expect(await screen.findByText("2 terms")).toBeInTheDocument();
    expect(screen.getByText("1 suggested")).toBeInTheDocument();
  });

  it("lists the terms with their translation, note and how often they occur", async () => {
    glossaryApi();
    renderPage();
    await openTab();
    const row = (await screen.findByText("lighthouse")).closest("tr")!;
    expect(screen.getByText("lighthouse")).toHaveClass("font-display");
    expect(within(row).getByText("Leuchtturm")).toBeInTheDocument();
    expect(within(row).getByText("always one word")).toBeInTheDocument();
    expect(within(row).getByText("Used 12×")).toBeInTheDocument();
    expect(screen.getByText("Captain Hale")).toBeInTheDocument();
  });

  it("adds a term by hand", async () => {
    const f = glossaryApi({ "POST /v1/books/1/glossary/terms": () => json(201, GLOSSARY.terms[1]) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Add term" }));
    await userEvent.type(await screen.findByLabelText("Source"), "  skerry ");
    await userEvent.type(screen.getByLabelText("Translation"), "Schäre");
    await userEvent.click(within(screen.getByRole("form", { name: "Add term" })).getByRole("button", { name: "Add term" }));
    await waitFor(() => expect(callsTo(f, "POST", "/v1/books/1/glossary/terms")).toHaveLength(1));
    expect(bodyOf(callsTo(f, "POST", "/v1/books/1/glossary/terms")[0])).toEqual({
      source: "skerry", target: "Schäre", note: null, kind: "term",
    });
    await waitFor(() => expect(callsTo(f, "GET", "/v1/books/1/glossary").length).toBeGreaterThan(1));
  });

  it("shows the server's refusal for a duplicate", async () => {
    glossaryApi({ "POST /v1/books/1/glossary/terms": () => json(409, { detail: "“skerry” is already in the glossary" }) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Add term" }));
    await userEvent.type(await screen.findByLabelText("Source"), "skerry");
    await userEvent.type(screen.getByLabelText("Translation"), "Schäre");
    await userEvent.click(within(screen.getByRole("form", { name: "Add term" })).getByRole("button", { name: "Add term" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("“skerry” is already in the glossary");
  });

  it("edits a term in place", async () => {
    const f = glossaryApi({ "PATCH /v1/glossary-terms/7": () => json(200, GLOSSARY.terms[1]) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Edit lighthouse" }));
    const target = screen.getByLabelText("Translation of lighthouse");
    await userEvent.clear(target);
    await userEvent.type(target, "Leuchtfeuer");
    await userEvent.click(screen.getByRole("button", { name: "Save lighthouse" }));
    await waitFor(() => expect(callsTo(f, "PATCH", "/v1/glossary-terms/7")).toHaveLength(1));
    expect(bodyOf(callsTo(f, "PATCH", "/v1/glossary-terms/7")[0])).toEqual({ target: "Leuchtfeuer" });
  });

  it("deletes a term after asking", async () => {
    const f = glossaryApi({ "DELETE /v1/glossary-terms/7": () => json(204) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Delete lighthouse" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("lighthouse");
    expect(callsTo(f, "DELETE", "/v1/glossary-terms/7")).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(callsTo(f, "DELETE", "/v1/glossary-terms/7")).toHaveLength(1));
  });

  it("accepts a suggestion with the translation as edited", async () => {
    const f = glossaryApi({ "PATCH /v1/glossary-terms/9": () => json(200, GLOSSARY.terms[0]) });
    renderPage();
    await openTab();
    const target = await screen.findByLabelText("Translation of Harbour Master");
    await userEvent.clear(target);
    await userEvent.type(target, "Hafenkapitän");
    await userEvent.click(screen.getByRole("button", { name: "Accept Harbour Master" }));
    await waitFor(() => expect(callsTo(f, "PATCH", "/v1/glossary-terms/9")).toHaveLength(1));
    expect(bodyOf(callsTo(f, "PATCH", "/v1/glossary-terms/9")[0])).toEqual({ target: "Hafenkapitän", status: "active" });
  });

  it("rejects a suggestion", async () => {
    const f = glossaryApi({ "DELETE /v1/glossary-terms/9": () => json(204) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Reject Harbour Master" }));
    await waitFor(() => expect(callsTo(f, "DELETE", "/v1/glossary-terms/9")).toHaveLength(1));
  });

  it("accepts every suggestion at once", async () => {
    const success = vi.spyOn(toast, "success").mockImplementation(() => "t");
    const f = glossaryApi({ "POST /v1/books/1/glossary/accept-all": () => json(200, { accepted: 1 }) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Accept all" }));
    await waitFor(() => expect(callsTo(f, "POST", "/v1/books/1/glossary/accept-all")).toHaveLength(1));
    await waitFor(() => expect(success).toHaveBeenCalledWith("Accepted 1 term"));
  });

  it("copies from another book of the same pair", async () => {
    const success = vi.spyOn(toast, "success").mockImplementation(() => "t");
    const others = [
      translateProject(),
      translateProject({ id: 3, title: "Meerbuch" }),
      translateProject({ id: 4, title: "Mer", variant: "fr-FR" }),
      project({ id: 5, title: "Plain proofread" }),
    ];
    const f = glossaryApi({
      "GET /v1/projects": () => json(200, others),
      "POST /v1/books/1/glossary/copy": () => json(200, { added: 31, skipped: 4 }),
    });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Copy from another book" }));
    const dialog = await screen.findByRole("dialog");
    const options = within(dialog).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["Meerbuch"]);
    await userEvent.selectOptions(within(dialog).getByLabelText("Book to copy from"), "3");
    await userEvent.click(within(dialog).getByRole("button", { name: "Copy terms" }));
    await waitFor(() => expect(callsTo(f, "POST", "/v1/books/1/glossary/copy")).toHaveLength(1));
    expect(bodyOf(callsTo(f, "POST", "/v1/books/1/glossary/copy")[0])).toEqual({ from_book_id: 3 });
    await waitFor(() => expect(success).toHaveBeenCalledWith("Added 31, skipped 4 already here"));
  });

  it("says what a glossary is for when it is empty", async () => {
    glossaryApi({ "GET /v1/books/1/glossary": () => json(200, { ...GLOSSARY, terms: [], active: 0, suggested: 0 }) });
    renderPage();
    await openTab();
    const empty = await screen.findByText(/keeps names and terms translated the same way/i);
    expect(empty).toHaveTextContent(/add a term by hand/i);
    expect(empty).toHaveTextContent(/suggest terms with ai/i);
    expect(empty).toHaveTextContent(/copy them from another book/i);
  });

  it("shows the shape of the list while it loads", async () => {
    glossaryApi({ "GET /v1/books/1/glossary": () => new Promise<Response>(() => {}) });
    renderPage();
    await openTab();
    const tab = await screen.findByRole("tabpanel", { name: "Glossary" });
    expect(await within(tab).findByRole("status")).toBeInTheDocument();
  });

  it("notes that a translation service does not get the glossary", async () => {
    glossaryApi();
    const { unmount } = renderPage();
    await openTab();
    await screen.findByText("2 terms");
    expect(screen.queryByText(/translation service/i)).not.toBeInTheDocument();
    unmount();
    glossaryApi({ "GET /v1/books/1/glossary": () => json(200, { ...GLOSSARY, translation_service: true }) });
    renderPage();
    await openTab();
    expect(await screen.findByText(/translation service/i)).toBeInTheDocument();
  });

  it("shows a suggestion's note", async () => {
    const terms = GLOSSARY.terms.map((t) => (t.id === 9 ? { ...t, note: "the port official" } : t));
    glossaryApi({ "GET /v1/books/1/glossary": () => json(200, { ...GLOSSARY, terms }) });
    renderPage();
    await openTab();
    expect(await screen.findByText("the port official")).toBeInTheDocument();
  });

  it("shows a failed accept inside that suggestion", async () => {
    glossaryApi({ "PATCH /v1/glossary-terms/9": () => json(409, { detail: "“Harbour Master” is already here" }) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Accept Harbour Master" }));
    const item = screen.getByLabelText("Translation of Harbour Master").closest("li")!;
    expect(await within(item).findByRole("alert")).toHaveTextContent("“Harbour Master” is already here");
  });

  it("shows a failed reject inside that suggestion", async () => {
    glossaryApi({ "DELETE /v1/glossary-terms/9": () => json(409, { detail: "cannot reject now" }) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Reject Harbour Master" }));
    const item = screen.getByLabelText("Translation of Harbour Master").closest("li")!;
    expect(await within(item).findByRole("alert")).toHaveTextContent("cannot reject now");
  });

  it("shows a failed accept all next to the button", async () => {
    glossaryApi({ "POST /v1/books/1/glossary/accept-all": () => json(409, { detail: "a job is running" }) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Accept all" }));
    const section = screen.getByRole("heading", { name: "Suggestions" }).closest("section")!;
    expect(await within(section).findByRole("alert")).toHaveTextContent("a job is running");
  });

  it("shows a failed delete inside the dialog", async () => {
    glossaryApi({ "DELETE /v1/glossary-terms/7": () => json(409, { detail: "a job is running" }) });
    renderPage();
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Delete lighthouse" }));
    const dialog = await screen.findByRole("alertdialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("a job is running");
  });

  it("reveals the add form from the top row with focus on Source, and Cancel hides it", async () => {
    glossaryApi();
    renderPage();
    await openTab();
    expect(screen.queryByLabelText("Source")).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Add term" }));
    expect(screen.getByLabelText("Source")).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Source")).not.toBeInTheDocument();
  });

  describe("AI proposal", () => {
    const running = () => translateProject({ active_job: activeJob({ type: "glossary", status: "running" }) });
    const glossaryJob = (over: Record<string, unknown> = {}) => job({ type: "glossary", passes: [], chapter_ids: [], ...over });

    it("asks for a cost limit before the AI reads the book", async () => {
      const f = glossaryApi({
        "POST /v1/books/1/estimate": () => json(200, estimate("1.2")),
        "POST /v1/books/1/jobs": () => json(201, glossaryJob({ status: "queued" })),
      });
      renderPage();
      await openTab();
      await userEvent.click(await screen.findByRole("button", { name: "Suggest with AI" }));
      const dialog = await screen.findByRole("dialog");
      expect(await within(dialog).findByText(/Estimated cost: .*1\.00.* to .*1\.20/)).toBeInTheDocument();
      // The Overview asked for the translation estimate too; the dialog asks for its own.
      expect(callsTo(f, "POST", "/v1/books/1/estimate").map(bodyOf)).toContainEqual({ type: "glossary" });
      const limit = within(dialog).getByLabelText("Cost limit (dollars)");
      await waitFor(() => expect(limit).toHaveValue(2));
      await userEvent.click(within(dialog).getByRole("button", { name: "Start" }));
      await waitFor(() => expect(callsTo(f, "POST", "/v1/books/1/jobs")).toHaveLength(1));
      expect(bodyOf(callsTo(f, "POST", "/v1/books/1/jobs")[0])).toEqual({ type: "glossary", max_cost: 2 });
    });

    it("shows the server's refusal to start inside the dialog", async () => {
      glossaryApi({ "POST /v1/books/1/jobs": () => json(409, { detail: "a job is already running" }) });
      renderPage();
      await openTab();
      await userEvent.click(await screen.findByRole("button", { name: "Suggest with AI" }));
      const dialog = await screen.findByRole("dialog");
      await waitFor(() => expect(within(dialog).getByRole("button", { name: "Start" })).toBeEnabled());
      await userEvent.click(within(dialog).getByRole("button", { name: "Start" }));
      expect(await within(dialog).findByRole("alert")).toHaveTextContent("a job is already running");
    });

    it("cannot start before the estimate has loaded", async () => {
      const f = glossaryApi({
        "POST /v1/books/1/estimate": (init) =>
          JSON.parse(init.body as string).type === "glossary" ? new Promise<Response>(() => {}) : json(200, estimate()),
      });
      renderPage();
      await openTab();
      await userEvent.click(await screen.findByRole("button", { name: "Suggest with AI" }));
      const dialog = await screen.findByRole("dialog");
      await userEvent.type(within(dialog).getByLabelText("Cost limit (dollars)"), "5");
      expect(within(dialog).getByRole("button", { name: "Start" })).toBeDisabled();
      await userEvent.type(within(dialog).getByLabelText("Cost limit (dollars)"), "{Enter}");
      expect(callsTo(f, "POST", "/v1/books/1/jobs")).toHaveLength(0);
    });

    it("cannot start after the estimate failed", async () => {
      const f = glossaryApi({
        "POST /v1/books/1/estimate": (init) =>
          JSON.parse(init.body as string).type === "glossary"
            ? json(500, { detail: "no estimate today" }) : json(200, estimate()),
      });
      renderPage();
      await openTab();
      await userEvent.click(await screen.findByRole("button", { name: "Suggest with AI" }));
      const dialog = await screen.findByRole("dialog");
      expect(await within(dialog).findByRole("alert")).toHaveTextContent("no estimate today");
      await userEvent.type(within(dialog).getByLabelText("Cost limit (dollars)"), "5{Enter}");
      expect(within(dialog).getByRole("button", { name: "Start" })).toBeDisabled();
      expect(callsTo(f, "POST", "/v1/books/1/jobs")).toHaveLength(0);
    });

    it("shows the proposal's progress while it runs", async () => {
      glossaryApi({}, running());
      renderPage();
      await openTab();
      const bar = await screen.findByRole("progressbar", { name: "Suggesting glossary terms" });
      expect(bar).toHaveAttribute("data-running", "true");
      expect(screen.getByRole("button", { name: "Suggest with AI" })).toBeDisabled();
    });

    it("keeps fetching the list while the proposal runs", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const f = glossaryApi({}, running());
      renderPage();
      await openTab();
      await screen.findByText("2 terms");
      const before = callsTo(f, "GET", "/v1/books/1/glossary").length;
      await vi.advanceTimersByTimeAsync(POLL_MS + 100);
      await waitFor(() => expect(callsTo(f, "GET", "/v1/books/1/glossary").length).toBeGreaterThan(before));
    });

    it("does not poll the list when no proposal runs", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const f = glossaryApi();
      renderPage();
      await openTab();
      await screen.findByText("2 terms");
      const before = callsTo(f, "GET", "/v1/books/1/glossary").length;
      await vi.advanceTimersByTimeAsync(POLL_MS * 3);
      expect(callsTo(f, "GET", "/v1/books/1/glossary")).toHaveLength(before);
    });

    it("offers to raise the limit when the proposal paused at its cost limit", async () => {
      const paused = translateProject({ active_job: activeJob({ type: "glossary", status: "paused_cost_cap" }) });
      const f = glossaryApi({
        "GET /v1/books/1/jobs": () => json(200, [glossaryJob({ status: "paused_cost_cap", cost_actual: "4.00", tasks: [] })]),
        "POST /v1/jobs/9/resume": () => json(200, glossaryJob({ status: "running" })),
      }, paused);
      renderPage();
      await openTab();
      expect(await screen.findByText(/Glossary proposal paused at its cost limit/)).toBeInTheDocument();
      await userEvent.click(screen.getByRole("button", { name: "Resume" }));
      await waitFor(() => expect(callsTo(f, "POST", "/v1/jobs/9/resume")).toHaveLength(1));
    });

    it("says so when the last proposal failed", async () => {
      glossaryApi({
        "GET /v1/books/1/jobs": () => json(200, [glossaryJob({ id: 8, status: "failed", tasks: [] }), job({ id: 2, type: "translate", status: "completed" })]),
      });
      renderPage();
      await openTab();
      expect(await screen.findByText(/Glossary proposal stopped because something went wrong/)).toBeInTheDocument();
    });

    it("says so when the last proposal was cancelled", async () => {
      glossaryApi({ "GET /v1/books/1/jobs": () => json(200, [glossaryJob({ status: "cancelled", tasks: [] })]) });
      renderPage();
      await openTab();
      expect(await screen.findByText(/Glossary proposal was cancelled/)).toBeInTheDocument();
    });

    it("says nothing about an earlier proposal that finished", async () => {
      const f = glossaryApi({
        "GET /v1/books/1/jobs": () =>
          json(200, [glossaryJob({ status: "completed", stats: { unusable: 0, refusals: 0 }, tasks: [] })]),
      });
      renderPage();
      await openTab();
      await screen.findByText("2 terms");
      await waitFor(() => expect(callsTo(f, "GET", "/v1/books/1/jobs").length).toBeGreaterThan(0));
      expect(screen.queryByText(/Glossary proposal|could not be read/)).not.toBeInTheDocument();
    });

    it.each([
      [{ unusable: 2, refusals: 1 }, "3 passages could not be read by the AI, so their terms are missing."],
      [{ unusable: 0, refusals: 1 }, "1 passage could not be read by the AI, so its terms are missing."],
    ])("says how many passages a finished proposal could not read (%o)", async (stats, line) => {
      glossaryApi({ "GET /v1/books/1/jobs": () => json(200, [glossaryJob({ status: "completed", stats, tasks: [] })]) });
      renderPage();
      await openTab();
      expect(await screen.findByText(line)).toBeInTheDocument();
    });

    it("says nothing of an older proposal's unread passages while a newer one runs", async () => {
      const f = glossaryApi({
        "GET /v1/books/1/jobs": () => json(200, [
          glossaryJob({ id: 10, status: "running", tasks: [] }),
          glossaryJob({ status: "completed", stats: { unusable: 2, refusals: 0 }, tasks: [] }),
        ]),
      }, translateProject({ active_job: activeJob({ id: 10, type: "glossary", status: "running" }) }));
      renderPage();
      await openTab();
      await screen.findByRole("progressbar", { name: "Suggesting glossary terms" });
      await waitFor(() => expect(callsTo(f, "GET", "/v1/books/1/jobs").length).toBeGreaterThan(0));
      expect(screen.queryByText(/could not be read by the AI/)).not.toBeInTheDocument();
    });

    it.each([
      ["queued", "queued"],
      ["running", "running"],
      ["paused", "paused_cost_cap"],
    ])("cancels a %s proposal after asking, then refreshes the project, jobs and glossary", async (_, status) => {
      const f = glossaryApi({
        "GET /v1/books/1/jobs": () => json(200, [glossaryJob({ status, tasks: [] })]),
        "POST /v1/jobs/9/cancel": () => json(200, glossaryJob({ status: "cancelled", tasks: [] })),
      }, translateProject({ active_job: activeJob({ type: "glossary", status }) }));
      renderPage();
      await openTab();
      await screen.findByText("2 terms");
      await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      const dialog = await screen.findByRole("alertdialog");
      expect(dialog).toHaveTextContent("Cancel glossary proposal?");
      expect(callsTo(f, "POST", "/v1/jobs/9/cancel")).toHaveLength(0);
      const reads = () => ["/v1/projects", "/v1/books/1/jobs", "/v1/books/1/glossary"].map((p) => callsTo(f, "GET", p).length);
      const before = reads();
      await userEvent.click(within(dialog).getByRole("button", { name: "Cancel glossary proposal" }));
      await waitFor(() => expect(callsTo(f, "POST", "/v1/jobs/9/cancel")).toHaveLength(1));
      await waitFor(() => reads().forEach((n, i) => expect(n).toBeGreaterThan(before[i])));
    });

    it("shows a refused cancel beside the proposal", async () => {
      glossaryApi({ "POST /v1/jobs/9/cancel": () => json(409, { detail: "job 9 is already completed" }) }, running());
      renderPage();
      await openTab();
      await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      const dialog = await screen.findByRole("alertdialog");
      await userEvent.click(within(dialog).getByRole("button", { name: "Cancel glossary proposal" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("job 9 is already completed");
    });
  });

  describe("check", () => {
    const translated = () => translateProject({ stage: "translated", translation: { done: 37, flagged: 0, kept: 0 } });
    const miss = (blockId: number, chapterId: number, termId: number, source: string, target: string) => ({
      term: { id: termId, source, target }, chapter_id: chapterId, block_id: blockId,
      source_text: `The ${source} stood there.`, text: `Der Turm stand dort (${blockId}).`,
    });
    const CHECK = {
      total: 2,
      misses: [miss(501, 11, 7, "lighthouse", "Leuchtturm"), miss(502, 12, 7, "lighthouse", "Leuchtturm")],
    };
    const checkApi = (over: Parameters<typeof glossaryApi>[0] = {}) =>
      glossaryApi({ "GET /v1/books/1/glossary/check": () => json(200, CHECK), ...over }, translated());

    it("lists the paragraphs that use another wording", async () => {
      checkApi();
      renderPage();
      await openTab();
      expect(await screen.findByText("2 paragraphs use another wording")).toBeInTheDocument();
      const first = screen.getByText("Der Turm stand dort (501).").closest("li")!;
      await waitFor(() => expect(first).toHaveTextContent("1. Arrival"));
      expect(within(first).getByText("The lighthouse stood there.")).toBeInTheDocument();
      expect(within(first).getByRole("link", { name: /Preview/ })).toHaveAttribute("href", "/projects/1/preview/11");
      expect(within(first).getByRole("button", { name: "Translate again" })).toBeEnabled();
      // One group for the term, not one per paragraph.
      expect(screen.getAllByText("lighthouse → Leuchtturm")).toHaveLength(1);
    });

    it("translates a paragraph again from the check", async () => {
      const f = checkApi({ "POST /v1/blocks/501/translate": () => json(200, { id: 501, chapter_id: 11, text: "x", translation_status: "done" }) });
      renderPage();
      await openTab();
      const item = (await screen.findByText("Der Turm stand dort (501).")).closest("li")!;
      const before = callsTo(f, "GET", "/v1/books/1/glossary/check").length;
      await userEvent.click(within(item).getByRole("button", { name: "Translate again" }));
      await waitFor(() => expect(callsTo(f, "POST", "/v1/blocks/501/translate")).toHaveLength(1));
      await waitFor(() => expect(callsTo(f, "GET", "/v1/books/1/glossary/check").length).toBeGreaterThan(before));
    });

    it("keeps a paragraph's Translate again disabled until its own call settles", async () => {
      const underTwoTerms = {
        total: 3,
        misses: [
          miss(501, 11, 7, "lighthouse", "Leuchtturm"),
          { ...miss(501, 11, 8, "Captain Hale", "Kapitän Hale"), source_text: "The lighthouse stood there." },
          miss(502, 12, 7, "lighthouse", "Leuchtturm"),
        ],
      };
      const f = checkApi({
        "GET /v1/books/1/glossary/check": () => json(200, underTwoTerms),
        "POST /v1/blocks/501/translate": () => new Promise<Response>(() => {}),
        "POST /v1/blocks/502/translate": () => json(200, { id: 502, chapter_id: 12, text: "x", translation_status: "done" }),
      });
      renderPage();
      await openTab();
      const same = (await screen.findAllByText("Der Turm stand dort (501).")).map((p) => p.closest("li")!);
      expect(same).toHaveLength(2);
      await userEvent.click(within(same[0]).getByRole("button", { name: "Translate again" }));
      // Listed under two terms, it is still one paragraph: both wait for the one call.
      for (const item of same) expect(within(item).getByRole("button", { name: "Translating…" })).toBeDisabled();
      const other = screen.getByText("Der Turm stand dort (502).").closest("li")!;
      await userEvent.click(within(other).getByRole("button", { name: "Translate again" }));
      await waitFor(() => expect(callsTo(f, "POST", "/v1/blocks/502/translate")).toHaveLength(1));
      await waitFor(() => expect(within(other).getByRole("button", { name: "Translate again" })).toBeEnabled());
      for (const item of same) expect(within(item).getByRole("button", { name: "Translating…" })).toBeDisabled();
      expect(callsTo(f, "POST", "/v1/blocks/501/translate")).toHaveLength(1);
    });

    it("refreshes the translation's state after translating a paragraph again", async () => {
      const f = checkApi({ "POST /v1/blocks/501/translate": () => json(200, { id: 501, chapter_id: 11, text: "x", translation_status: "done" }) });
      const { client } = renderPage();
      const invalidate = vi.spyOn(client, "invalidateQueries");
      await openTab();
      const item = (await screen.findByText("Der Turm stand dort (501).")).closest("li")!;
      await userEvent.click(within(item).getByRole("button", { name: "Translate again" }));
      await waitFor(() => expect(callsTo(f, "POST", "/v1/blocks/501/translate")).toHaveLength(1));
      await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["translation", "1"] }));
    });

    it("offers no Translate again on a book a translation service translates", async () => {
      checkApi({ "GET /v1/books/1/glossary": () => json(200, { ...GLOSSARY, translation_service: true }) });
      renderPage();
      await openTab();
      const heading = await screen.findByRole("heading", { name: "Check against the glossary" });
      const section = heading.closest("section")!;
      expect(within(section).getByText("2 paragraphs use another wording")).toBeInTheDocument();
      expect(within(section).queryByRole("button", { name: "Translate again" })).not.toBeInTheDocument();
      expect(within(section).getAllByText(/translation service cannot be asked to use the glossary/i)).toHaveLength(1);
    });

    it("shows why a paragraph cannot be translated again", async () => {
      checkApi({ "POST /v1/blocks/501/translate": () => json(409, { detail: "a job is running on this book" }) });
      renderPage();
      await openTab();
      const item = (await screen.findByText("Der Turm stand dort (501).")).closest("li")!;
      await userEvent.click(within(item).getByRole("button", { name: "Translate again" }));
      expect(await within(item).findByRole("alert")).toHaveTextContent("a job is running on this book");
      const other = screen.getByText("Der Turm stand dort (502).").closest("li")!;
      expect(within(other).queryByRole("alert")).not.toBeInTheDocument();
    });

    it("says when every translated paragraph uses the glossary", async () => {
      checkApi({ "GET /v1/books/1/glossary/check": () => json(200, { total: 0, misses: [] }) });
      renderPage();
      await openTab();
      expect(await screen.findByText("Every translated paragraph uses the glossary")).toBeInTheDocument();
    });

    it("says how many misses are not shown", async () => {
      const misses = Array.from({ length: 200 }, (_, i) => miss(600 + i, 11, 7, "lighthouse", "Leuchtturm"));
      checkApi({ "GET /v1/books/1/glossary/check": () => json(200, { total: 250, misses }) });
      renderPage();
      await openTab();
      expect(await screen.findByText("250 paragraphs use another wording")).toBeInTheDocument();
      expect(screen.getByText("Showing the first 200 of 250")).toBeInTheDocument();
    });

    it("shows a failed check", async () => {
      checkApi({ "GET /v1/books/1/glossary/check": () => json(500, { detail: "check failed" }) });
      renderPage();
      await openTab();
      expect(await screen.findByText("check failed")).toBeInTheDocument();
    });

    it("has no check before anything is translated", async () => {
      const f = glossaryApi({}, translateProject({ translation: { pending: 40, done: 0, kept: 0 } }));
      renderPage();
      await openTab();
      await screen.findByText("2 terms");
      expect(screen.queryByText(/another wording|uses the glossary/)).not.toBeInTheDocument();
      expect(callsTo(f, "GET", "/v1/books/1/glossary/check")).toHaveLength(0);
    });
  });
});
