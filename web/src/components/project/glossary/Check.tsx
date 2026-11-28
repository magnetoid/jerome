import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { chaptersKey, detailOf, type Chapter } from "@/lib/jobs";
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

/** The translated paragraphs whose wording differs from the glossary, grouped by term. */
export function GlossaryCheck({ project }: { project: Project }) {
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
  const again = useMutation({
    mutationFn: (blockId: number) => apiFetch(`/v1/blocks/${blockId}/translate`, { method: "POST" }),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: glossaryCheckKey(bookId) });
      void client.invalidateQueries({ queryKey: PROJECTS_KEY });
    },
  });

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
          {[...groups.values()].map((g) => (
            <div key={g.term.id} className="space-y-2">
              <h3 className="font-display text-lg">{g.term.source} → {g.term.target}</h3>
              <ul className="space-y-3">
                {g.misses.map((m) => {
                  const busy = again.isPending && again.variables === m.block_id;
                  const failed = again.isError && again.variables === m.block_id;
                  return (
                    <li key={m.block_id} className="space-y-2 rounded-md border p-3">
                      <p className="text-xs text-muted-foreground">{chapterName(m.chapter_id)}</p>
                      <p lang={project.source_variant ?? undefined} className="font-display text-sm whitespace-pre-wrap text-muted-foreground">
                        {m.source_text}
                      </p>
                      <p lang={project.variant} className="font-display text-sm whitespace-pre-wrap">{m.text}</p>
                      <div className="flex flex-wrap items-center gap-3">
                        <Button size="sm" variant="outline" disabled={busy} onClick={() => again.mutate(m.block_id)}>
                          {busy ? "Translating…" : "Translate again"}
                        </Button>
                        <Link
                          to={`/projects/${bookId}/preview/${m.chapter_id}`}
                          className="text-sm text-muted-foreground underline underline-offset-4"
                        >
                          Preview chapter
                        </Link>
                      </div>
                      {failed && <p role="alert" className="text-sm text-destructive">{detailOf(again.error)}</p>}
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
