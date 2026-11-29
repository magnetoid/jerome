import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { detailOf } from "@/lib/jobs";
import { glossaryKey, invalidateGlossary, plural, type Glossary } from "@/lib/glossary";
import { POLL_MS, isProgressing, type Project } from "@/hooks/useProjects";
import Loading from "@/components/Loading";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import Suggestions from "./glossary/Suggestions";
import Terms from "./glossary/Terms";
import CopyDialog from "./glossary/CopyDialog";
import { GlossaryJobStatus, SuggestWithAi } from "./glossary/SuggestWithAi";
import { GlossaryCheck } from "./glossary/Check";

const CARD = "rounded-xl border bg-card p-5 shadow-xs";

/** The terms a translation must keep the same way throughout the book. */
export default function GlossaryTab({ project }: { project: Project }) {
  const bookId = String(project.id);
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  // Suggestions arrive while the proposal runs: fetch the list only for as long as it does.
  const proposing = project.active_job?.type === "glossary" && isProgressing(project);
  const glossary = useQuery({
    queryKey: glossaryKey(bookId),
    queryFn: () => apiFetch<Glossary>(`/v1/books/${bookId}/glossary`),
    refetchInterval: proposing ? POLL_MS : false,
  });
  // The poll often stops just before the last suggestions land: look once more when it ends.
  const wasProposing = useRef(proposing);
  useEffect(() => {
    if (wasProposing.current && !proposing) void invalidateGlossary(client, bookId);
    wasProposing.current = proposing;
  }, [proposing, client, bookId]);

  if (glossary.isPending) {
    return (
      <Loading className={`${CARD} space-y-4`}>
        <Skeleton className="h-6 w-48" />
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-10 w-full" />
      </Loading>
    );
  }
  if (glossary.isError) {
    return <p role="alert" className="text-destructive">{detailOf(glossary.error)}</p>;
  }

  const { terms, active, suggested } = glossary.data;
  const suggestions = terms.filter((t) => t.status === "suggested");
  const inUse = terms.filter((t) => t.status === "active");

  return (
    <div className="space-y-6">
      <div className={`${CARD} space-y-6`}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <h2 className="font-display text-2xl">Glossary</h2>
          <span className="text-sm text-muted-foreground">{plural(active, "term", "terms")}</span>
          {suggested > 0 && <span className="text-sm text-brand">{suggested} suggested</span>}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <SuggestWithAi project={project} />
            <CopyDialog project={project} />
            <Button size="sm" disabled={adding} onClick={() => setAdding(true)}>Add term</Button>
          </div>
        </div>
        <GlossaryJobStatus project={project} />
        {glossary.data.translation_service && (
          <p className="text-sm text-muted-foreground">
            This book is translated by a translation service, which does not receive the glossary. The terms are only
            checked against the finished translation.
          </p>
        )}
        {terms.length === 0 && (
          <p className="text-sm text-muted-foreground">
            A glossary keeps names and terms translated the same way throughout the book. Fill it in three ways: add a
            term by hand, suggest terms with AI from the source book, or copy them from another book.
          </p>
        )}
        <Suggestions bookId={bookId} terms={suggestions} />
        <Terms bookId={bookId} terms={inUse} adding={adding} onCloseAdd={() => setAdding(false)} />
      </div>
      <GlossaryCheck project={project} translationService={glossary.data.translation_service} />
    </div>
  );
}
