import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { chaptersKey, detailOf, translationKey, type Chapter } from "@/lib/jobs";
import { glossaryCheckKey, plural } from "@/lib/glossary";
import { PROJECTS_KEY, type Project } from "@/hooks/useProjects";
import Loading from "@/components/Loading";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

interface Miss {
  term: { id: number; source: string; target: string };
  chapter_id: number;
  block_id: number;
  source_text: string;
  text: string;
}

/** GET /v1/books/{id}/glossary/check: `misses` is at most the first 200 of `total`, in book order. */
interface CheckResult {
  total: number;
  misses: Miss[];
}

const CARD = "rounded-xl border bg-card p-5 shadow-xs";

interface Props {
  project: Project;
  /** A translation service translates the book: it cannot be asked to use the glossary. */
  translationService: boolean;
}

/** The translated paragraphs whose wording differs from the glossary, grouped by term. */
export function GlossaryCheck({ project, translationService }: Props) {
  const bookId = String(project.id);
  const client = useQueryClient();
  const translated = (project.translation?.done ?? 0) + (project.translation?.kept ?? 0) > 0;
  const check = useQuery({
    queryKey: glossaryCheckKey(bookId),
    queryFn: () => apiFetch<CheckResult>(`/v1/books/${bookId}/glossary/check`),
    enabled: translated,
  });
  const chapters = useQuery({
    queryKey: chaptersKey(bookId),
    queryFn: () => apiFetch<Chapter[]>(`/v1/books/${bookId}/chapters`),
    enabled: translated,
  });
  // Each Translate again is a paid call: a paragraph stays busy until its own call settles,
  // whatever else is clicked meanwhile. A paragraph listed under two terms is one block.
  const [busy, setBusy] = useState<ReadonlySet<number>>(new Set());
  const [failed, setFailed] = useState<ReadonlyMap<number, string>>(new Map());
  const again = useMutation({
    mutationFn: (blockId: number) => apiFetch(`/v1/blocks/${blockId}/translate`, { method: "POST" }),
    onSuccess: () => void client.invalidateQueries({ queryKey: translationKey(bookId) }),
    onError: (e, blockId) => setFailed((m) => new Map(m).set(blockId, detailOf(e))),
    onSettled: (_data, _error, blockId) => {
      setBusy((b) => {
        const next = new Set(b);
        next.delete(blockId);
        return next;
      });
      void client.invalidateQueries({ queryKey: glossaryCheckKey(bookId) });
      void client.invalidateQueries({ queryKey: PROJECTS_KEY });
    },
  });
  const translateAgain = (blockId: number) => {
    if (busy.has(blockId)) return;
    setBusy((b) => new Set(b).add(blockId));
    setFailed((m) => {
      const next = new Map(m);
      next.delete(blockId);
      return next;
    });
    again.mutate(blockId);
  };

  if (!translated) return null;
  if (check.isPending) {
    return (
      <Loading className={`${CARD} space-y-3`}>
        <Skeleton className="h-6 w-64" />
        <Skeleton className="h-16 w-full" />
      </Loading>
    );
  }
  if (check.isError) {
    return <p role="alert" className="text-destructive">{detailOf(check.error)}</p>;
  }

  const { total, misses } = check.data;
  const chapterName = (id: number) => {
    const c = chapters.data?.find((x) => x.id === id);
    return c ? `${c.ordinal}. ${c.title}` : "";
  };
  const groups = new Map<number, { term: Miss["term"]; misses: Miss[] }>();
  for (const m of misses) {
    const g = groups.get(m.term.id) ?? { term: m.term, misses: [] };
    g.misses.push(m);
    groups.set(m.term.id, g);
  }

  return (
    <section aria-labelledby="glossary-check-heading" className={`${CARD} space-y-4`}>
      <h2 id="glossary-check-heading" className="font-display text-2xl">Check against the glossary</h2>
      {total === 0 ? (
        <p className="text-sm text-muted-foreground">Every translated paragraph uses the glossary</p>
      ) : (
        <>
          <p className="text-sm">
            {plural(total, "paragraph", "paragraphs")} {total === 1 ? "uses" : "use"} another wording
          </p>
          {total > misses.length && (
            <p className="text-sm text-muted-foreground">Showing the first {misses.length} of {total}</p>
          )}
          {translationService && (
            <p className="text-sm text-muted-foreground">
              A translation service cannot be asked to use the glossary, so these paragraphs are not offered to
              translate again.
            </p>
          )}
          {[...groups.values()].map((g) => (
            <div key={g.term.id} className="space-y-2">
              <h3 className="font-display text-lg">{g.term.source} → {g.term.target}</h3>
              <ul className="space-y-3">
                {g.misses.map((m) => {
                  const waiting = busy.has(m.block_id);
                  const failure = failed.get(m.block_id);
                  return (
                    <li key={m.block_id} className="space-y-2 rounded-md border p-3">
                      <p className="text-xs text-muted-foreground">{chapterName(m.chapter_id)}</p>
                      <p lang={project.source_variant ?? undefined} className="font-display text-sm whitespace-pre-wrap text-muted-foreground">
                        {m.source_text}
                      </p>
                      <p lang={project.variant} className="font-display text-sm whitespace-pre-wrap">{m.text}</p>
                      <div className="flex flex-wrap items-center gap-3">
                        {!translationService && (
                          <Button size="sm" variant="outline" disabled={waiting} onClick={() => translateAgain(m.block_id)}>
                            {waiting ? "Translating…" : "Translate again"}
                          </Button>
                        )}
                        <Link
                          to={`/projects/${bookId}/preview/${m.chapter_id}`}
                          className="text-sm text-muted-foreground underline underline-offset-4"
                        >
                          Preview chapter
                        </Link>
                      </div>
                      {failure && <p role="alert" className="text-sm text-destructive">{failure}</p>}
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </>
      )}
    </section>
  );
}
