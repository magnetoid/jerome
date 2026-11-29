import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import TranslationPanel, { FlaggedParagraphs } from "./TranslationPanel";
import type { Project } from "@/hooks/useProjects";
import { json, renderApp } from "@/test-utils";
import { activeJob, callsTo, GLOSSARY, pageApi, TRANSLATION, translateProject } from "./fixtures";

vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

beforeEach(() => {
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
});
afterEach(() => vi.unstubAllGlobals());

const translated = () =>
  translateProject({ stage: "translated", translation: TRANSLATION.counts }) as unknown as Project;

const block = (over: Record<string, unknown> = {}) => ({
  id: 501, book_id: 1, chapter_id: 11, ordinal: 3, kind: "paragraph",
  text: "Das Schiff kam im Morgengrauen.", marks: [], translation_status: "done", ...over,
});

function setup(over: Parameters<typeof pageApi>[0] = {}, format = "docx") {
  const f = pageApi({ "GET /v1/books/1/translation": () => json(200, TRANSLATION), ...over });
  const view = renderApp(<TranslationPanel project={translated()} format={format} />);
  return { f, ...view };
}

const flaggedItem = (text: string) => screen.getByText(text).closest("li")!;

describe("TranslationPanel, translated", () => {
  it("translated project lists flagged blocks with Translate again and Keep original for DOCX", async () => {
    setup();
    expect(await screen.findByText(/37 paragraphs translated/)).toHaveTextContent(
      "37 paragraphs translated · 2 flagged · 1 kept as the original",
    );
    const list = screen.getByRole("list", { name: "Flagged paragraphs" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    const first = flaggedItem("The ship came in at dawn.");
    // The chapter's name, once the chapters have loaded.
    await waitFor(() => expect(first).toHaveTextContent("1. Arrival"));
    expect(within(first).getByRole("button", { name: "Translate again" })).toBeEnabled();
    expect(within(first).getByRole("button", { name: "Keep original" })).toBeEnabled();
    expect(flaggedItem("Gulls circled the harbour wall.")).toHaveTextContent("2. Harbour");
  });

  it("offers no Keep original on an EPUB book", async () => {
    setup({}, "epub");
    await screen.findByText("The ship came in at dawn.");
    expect(screen.getAllByRole("button", { name: "Translate again" })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Keep original" })).not.toBeInTheDocument();
  });

  it("Translate again posts for that block and refreshes the translation and the projects", async () => {
    const { f, client } = setup({ "POST /v1/blocks/501/translate": () => json(200, block()) });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    await screen.findByText("The ship came in at dawn.");
    await userEvent.click(
      within(flaggedItem("The ship came in at dawn.")).getByRole("button", { name: "Translate again" }),
    );
    await waitFor(() => expect(callsTo(f, "POST", "/v1/blocks/501/translate")).toHaveLength(1));
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["translation", "1"] }));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["projects"] });
    expect(toast.success).toHaveBeenCalledWith("Paragraph translated");
  });

  it("says so when Translate again leaves the block flagged", async () => {
    setup({ "POST /v1/blocks/501/translate": () => json(200, block({ translation_status: "flagged" })) });
    await screen.findByText("The ship came in at dawn.");
    await userEvent.click(
      within(flaggedItem("The ship came in at dawn.")).getByRole("button", { name: "Translate again" }),
    );
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
      "The paragraph still could not be translated. Try again, or keep the original.",
    ));
  });

  it("Keep original posts keep-source; an API refusal shows as an error toast", async () => {
    const { f } = setup({
      "POST /v1/blocks/502/keep-source": () => json(409, { detail: "block 502 is done, not flagged" }),
    });
    await screen.findByText("Gulls circled the harbour wall.");
    await userEvent.click(
      within(flaggedItem("Gulls circled the harbour wall.")).getByRole("button", { name: "Keep original" }),
    );
    await waitFor(() => expect(callsTo(f, "POST", "/v1/blocks/502/keep-source")).toHaveLength(1));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("block 502 is done, not flagged"));
  });

  it("proofreading start shows the flagged-blocks note", async () => {
    setup();
    expect(await screen.findByRole("button", { name: /start proofreading/i })).toBeInTheDocument();
    const note = await screen.findByText(/Proofreading skips the 2 flagged paragraphs/);
    expect(note).toHaveTextContent(
      "Proofreading skips the 2 flagged paragraphs, and export waits until they are resolved.",
    );
    // The spec lets proofreading start while blocks are flagged.
    await waitFor(() => expect(screen.getByRole("button", { name: /start proofreading/i })).toBeEnabled());
  });

  it("no flagged list and no note when nothing is flagged", async () => {
    setup({ "GET /v1/books/1/translation": () => json(200, { counts: { done: 40 }, flagged: [] }) });
    expect(await screen.findByText(/40 paragraphs translated/)).toBeInTheDocument();
    await screen.findByRole("button", { name: /start proofreading/i });
    expect(screen.queryByRole("list", { name: "Flagged paragraphs" })).not.toBeInTheDocument();
    expect(screen.queryByText(/flagged paragraph/)).not.toBeInTheDocument();
  });

  it("still offers the proofreading start when the translation cannot be read", async () => {
    setup({ "GET /v1/books/1/translation": () => json(500, { detail: "database unavailable" }) });
    expect(await screen.findByRole("alert")).toHaveTextContent("database unavailable");
    expect(await screen.findByRole("button", { name: /start proofreading/i })).toBeInTheDocument();
  });

  it("names the chapters whose title could not be translated", async () => {
    setup({
      "GET /v1/books/1/translation": () => json(200, { ...TRANSLATION, untranslated_titles: [12] }),
    }, "epub");
    const note = await screen.findByText(/could not be translated and keeps its source text/);
    await waitFor(() => expect(note).toHaveTextContent(
      "This chapter title could not be translated and keeps its source text, in the table of contents too: 2. Harbour.",
    ));
  });

  it("names several such chapters, and says nothing when every title is translated", async () => {
    setup({
      "GET /v1/books/1/translation": () => json(200, { ...TRANSLATION, untranslated_titles: [11, 12] }),
    }, "epub");
    const note = await screen.findByText(/These chapter titles could not be translated/);
    await waitFor(() => expect(note).toHaveTextContent(
      "These chapter titles could not be translated and keep their source text, in the table of contents too: 1. Arrival, 2. Harbour.",
    ));
  });

  it("shows no title note without untranslated titles", async () => {
    setup();
    await screen.findByText(/37 paragraphs translated/);
    expect(screen.queryByText(/chapter titles? could not be translated/)).not.toBeInTheDocument();
  });
});

describe("FlaggedParagraphs, after proofreading", () => {
  it("Translate again after proofreading asks for proofreading again", async () => {
    pageApi({
      "GET /v1/books/1/translation": () => json(200, TRANSLATION),
      "POST /v1/blocks/501/translate": () => json(200, block()),
    });
    for (const stage of ["done", "to_review"]) {
      vi.mocked(toast.success).mockClear();
      const project = translateProject({ stage, translation: TRANSLATION.counts }) as unknown as Project;
      const view = renderApp(<FlaggedParagraphs project={project} format="docx" />);
      await screen.findByText("The ship came in at dawn.");
      await userEvent.click(
        within(flaggedItem("The ship came in at dawn.")).getByRole("button", { name: "Translate again" }),
      );
      await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
        "Paragraph translated. Run proofreading again to check it.",
      ));
      view.unmount();
    }
  });
});

describe("TranslationPanel, the glossary at the start", () => {
  const setUp = (project: Record<string, unknown> = {}, glossary: Record<string, unknown> = {}, open = vi.fn()) => {
    pageApi({ "GET /v1/books/1/glossary": () => json(200, { ...GLOSSARY, ...glossary }) });
    renderApp(
      <TranslationPanel
        project={translateProject(project) as unknown as Project}
        format="docx"
        onOpenGlossary={open}
      />,
    );
    return open;
  };

  it("warns that there is no glossary yet", async () => {
    const open = setUp({}, { terms: [], active: 0, suggested: 0 });
    expect(await screen.findByText(
      "No glossary yet. Names and terms may be translated differently across chapters.",
    )).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Open the glossary" }));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("says how many terms will be used", async () => {
    setUp({}, { active: 42, suggested: 0 });
    expect(await screen.findByText("Glossary: 42 terms will be used.")).toBeInTheDocument();
    expect(screen.queryByText(/No glossary yet/)).not.toBeInTheDocument();
  });

  it("says that suggestions waiting are not used", async () => {
    setUp({}, { active: 42, suggested: 7 });
    expect(await screen.findByText("7 suggested terms are not accepted and will not be used.")).toBeInTheDocument();
  });

  it("says that a translation service does not receive the glossary", async () => {
    setUp({}, { translation_service: true, active: 3, suggested: 2 });
    expect(await screen.findByText(
      "The translation service does not receive the glossary. The check afterwards still lists any wording that differs.",
    )).toBeInTheDocument();
    expect(screen.queryByText(/No glossary yet|will be used|not accepted/)).not.toBeInTheDocument();
  });

  it("cannot start the translation while the glossary proposal holds the book", async () => {
    const open = setUp({ active_job: activeJob({ type: "glossary" }) });
    const note = (await screen.findByText(
      "The glossary proposal is still running. Translation can start when it is done.",
    )).closest("p")!;
    await waitFor(() => expect(screen.getByRole("button", { name: "Start translation" })).toBeDisabled());
    await userEvent.click(within(note).getByRole("button", { name: "Open the glossary" }));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("says the proposal is paused at its cost limit, and where to deal with it", async () => {
    const open = setUp({ active_job: activeJob({ type: "glossary", status: "paused_cost_cap" }) });
    const note = (await screen.findByText(
      "The glossary proposal is paused at its cost limit. Resume or cancel it on the Glossary tab.",
    )).closest("p")!;
    expect(screen.getByRole("button", { name: "Start translation" })).toBeDisabled();
    await userEvent.click(within(note).getByRole("button", { name: "Open the glossary" }));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("cannot start proofreading while the glossary proposal holds the book", async () => {
    pageApi({ "GET /v1/books/1/translation": () => json(200, TRANSLATION) });
    const open = vi.fn();
    renderApp(
      <TranslationPanel
        onOpenGlossary={open}
        project={translateProject({
          stage: "translated", translation: TRANSLATION.counts, active_job: activeJob({ type: "glossary" }),
        }) as unknown as Project}
        format="docx"
      />,
    );
    const note = (await screen.findByText(
      "The glossary proposal is still running. Proofreading can start when it is done.",
    )).closest("p")!;
    expect(screen.getByRole("button", { name: "Start proofreading" })).toBeDisabled();
    await userEvent.click(within(note).getByRole("button", { name: "Open the glossary" }));
    expect(open).toHaveBeenCalledTimes(1);
  });
});
