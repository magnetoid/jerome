import { afterEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { json } from "@/test-utils";
import { bodyOf, callsTo, glossaryApi, GLOSSARY, project, renderPage, translateProject } from "./fixtures";

afterEach(() => vi.unstubAllGlobals());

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
});
