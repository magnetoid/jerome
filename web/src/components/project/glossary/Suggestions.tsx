import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { apiFetch } from "@/lib/api";
import { detailOf } from "@/lib/jobs";
import { invalidateGlossary, KIND_LABELS, plural, type GlossaryTerm } from "@/lib/glossary";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";

function Suggestion({ term, bookId }: { term: GlossaryTerm; bookId: string }) {
  const client = useQueryClient();
  const [target, setTarget] = useState(term.target);
  const settle = () => invalidateGlossary(client, bookId);
  const accept = useMutation({
    mutationFn: () =>
      apiFetch(`/v1/glossary-terms/${term.id}`, {
        method: "PATCH",
        json: target.trim() === term.target ? { status: "active" } : { target, status: "active" },
      }),
    onSettled: settle,
  });
  const reject = useMutation({
    mutationFn: () => apiFetch(`/v1/glossary-terms/${term.id}`, { method: "DELETE" }),
    onSettled: settle,
  });
  const busy = accept.isPending || reject.isPending;
  const failure = accept.error ?? reject.error;

  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
      <div className="min-w-40 flex-1">
        <span className="font-display text-base">{term.source}</span>
        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <Badge variant="outline">{KIND_LABELS[term.kind] ?? term.kind}</Badge>
          <span>Used {term.occurrences}×</span>
        </div>
        {term.note && <p className="mt-1 text-sm text-muted-foreground">{term.note}</p>}
      </div>
      <span aria-hidden="true" className="text-muted-foreground">→</span>
      <Input
        className="w-56 max-w-full flex-1 font-display"
        aria-label={`Translation of ${term.source}`}
        value={target}
        onChange={(e) => setTarget(e.target.value)}
      />
      <div className="flex gap-2">
        <Button size="sm" disabled={busy || !target.trim()} aria-label={`Accept ${term.source}`} onClick={() => accept.mutate()}>
          Accept
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} aria-label={`Reject ${term.source}`} onClick={() => reject.mutate()}>
          Reject
        </Button>
      </div>
      {failure && <p role="alert" className="basis-full text-sm text-destructive">{detailOf(failure)}</p>}
    </li>
  );
}

/** Terms the AI proposed, waiting for a decision. A suggestion never reaches the translation until accepted. */
export default function Suggestions({ bookId, terms }: { bookId: string; terms: GlossaryTerm[] }) {
  const client = useQueryClient();
  const acceptAll = useMutation({
    mutationFn: () => apiFetch<{ accepted: number }>(`/v1/books/${bookId}/glossary/accept-all`, { method: "POST" }),
    onSuccess: (r) => toast.success(`Accepted ${plural(r.accepted, "term", "terms")}`),
    onSettled: () => invalidateGlossary(client, bookId),
  });
  if (terms.length === 0) return null;

  return (
    <section className="space-y-2" aria-labelledby="h-suggestions">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="h-suggestions" className="font-display text-xl">Suggestions</h2>
        <Button size="sm" variant="outline" className="ml-auto" disabled={acceptAll.isPending} onClick={() => acceptAll.mutate()}>
          Accept all
        </Button>
      </div>
      <p className="text-sm text-muted-foreground">
        Proposed from the source book. They are not used in the translation until you accept them.
      </p>
      {acceptAll.isError && <p role="alert" className="text-sm text-destructive">{detailOf(acceptAll.error)}</p>}
      <ul className="divide-y">
        {terms.map((t) => <Suggestion key={t.id} term={t} bookId={bookId} />)}
      </ul>
    </section>
  );
}
