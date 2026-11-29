import type { QueryClient } from "@tanstack/react-query";

export type TermKind = "person" | "place" | "organisation" | "title" | "term";

/** One entry of a book's translation glossary. */
export interface GlossaryTerm {
  id: number;
  book_id: number;
  source: string;
  target: string;
  note: string | null;
  kind: TermKind;
  status: "suggested" | "active";
  origin: "manual" | "ai" | "copied";
  /** How often the source occurs in the book. */
  occurrences: number;
  created_at: string;
  updated_at: string;
}

/** GET /v1/books/{id}/glossary: suggested terms first, then active ones, each by source. */
export interface Glossary {
  terms: GlossaryTerm[];
  active: number;
  suggested: number;
  limit: number;
  /** True when a translation service (not a language model) translates this book and gets no glossary. */
  translation_service: boolean;
}

export const glossaryKey = (bookId: string) => ["glossary", bookId] as const;
export const glossaryCheckKey = (bookId: string) => ["glossary-check", bookId] as const;

/** After any write to the glossary both the list and the check of the translation are out of date. */
export function invalidateGlossary(client: QueryClient, bookId: string) {
  return Promise.all([
    client.invalidateQueries({ queryKey: glossaryKey(bookId) }),
    client.invalidateQueries({ queryKey: glossaryCheckKey(bookId) }),
  ]);
}

export const KIND_LABELS: Record<string, string> = {
  person: "Person",
  place: "Place",
  organisation: "Organisation",
  title: "Title",
  term: "Term",
};

export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
